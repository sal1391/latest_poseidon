"""``DataClient`` over the local ``synthetic`` Postgres schema.

This is the first concrete implementation of the adapter seam described in
``client.py`` and ``docs/architecture/04-data-ontology.md`` §3. It owns no
SQL of its own: every statement it executes comes from
``poseidon.core.data.query_builder`` rendered on the ``"postgres"`` dialect,
so the certified metric formulas, the half-open period window, the
``COALESCE(...)`` filter semantics and the GL dual-purpose exclusion guard
are all exercised exactly as the snapshot tests pin them. What this module
adds is the three things a builder cannot do: connect, execute with bound
parameters, and shape rows into the typed results callers see
(``MetricResult`` / ``BreakdownResult`` / ``PeriodRange``).

Connection policy: one short-lived ``psycopg`` connection per call, opened
and closed inside the method (the ``with`` block also commits/rolls back the
implicit read transaction, so no idle-in-transaction sessions pile up). A
pool arrives with the phase that needs concurrency; until then a per-call
connection keeps failures isolated and the object trivially thread-safe —
``SyntheticDataClient`` holds nothing but a DSN string.

DSN handling: the environment contract's ``DATABASE_URL`` is a SQLAlchemy URL
(``postgresql+psycopg://…``) because Alembic and SQLAlchemy read the same
variable. libpq does not understand the ``+driver`` suffix, so
:func:`normalize_dsn` strips it — callers can pass the raw ``DATABASE_URL``
value straight through.

Result shaping notes:

- SQL ``SUM()`` over zero rows is ``NULL``, and every ratio metric is guarded
  by ``NULLIF``. Those arrive as ``None`` and stay ``None`` — never coerced
  to ``0.0``, which would claim "the total is zero" when the truth is "there
  is nothing to total".
- ``WIN_RATE``'s ``HAVING`` guard can eliminate the single aggregate row
  entirely; that is treated the same way (every metric ``None``).
- ``list_dimension_values`` caps at :data:`DIMENSION_VALUE_LIMIT` rows. The
  cap is applied at fetch time rather than by slicing a fully materialized
  list, so a pathologically wide dimension can never balloon memory.

This module owns no row-scope logic either (D16): ``scope_value`` is passed
straight through to the builder on all four calls -- the two spec-taking
methods carry it on the spec itself -- so the fail-closed rules live in
``query_builder`` alone and every adapter that ever implements
``DataClient`` inherits them by construction rather than by remembering to.
"""

from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import date

import psycopg

from poseidon.core.obs import span

from . import _shaping
from ._shaping import DIMENSION_VALUE_LIMIT  # noqa: F401  (re-exported; importers rely on it)
from .client import (
    BreakdownResult,
    DataClient,
    FrameResult,
    MetricResult,
    PeriodRange,
)
from .specs import BreakdownQuerySpec, FrameQuerySpec, MetricQuerySpec

DIALECT = "postgres"

DEFAULT_CONNECT_TIMEOUT_SECONDS = 10


def normalize_dsn(url: str) -> str:
    """Turn a SQLAlchemy URL into a libpq-compatible one.

    ``postgresql+psycopg://u:p@h/db`` -> ``postgresql://u:p@h/db``. A URL that
    already has no ``+driver`` suffix (or an entirely different scheme, e.g. a
    libpq key/value DSN) is returned unchanged.
    """
    scheme, separator, rest = url.partition("://")
    if not separator or "+" not in scheme:
        return url
    return f"{scheme.split('+', 1)[0]}{separator}{rest}"


def _run(cur: psycopg.Cursor, sql: str, params: Sequence, limit: int | None) -> list[tuple]:
    # ``params or None``: psycopg treats an empty sequence as "parameterized"
    # and would try to read any literal ``%`` in the SQL as a placeholder.
    cur.execute(sql, params or None)
    return cur.fetchall() if limit is None else cur.fetchmany(limit)


class SyntheticDataClient:
    """``DataClient`` (structurally — see ``client.DataClient``) for Postgres."""

    def __init__(
        self, dsn: str, connect_timeout: int = DEFAULT_CONNECT_TIMEOUT_SECONDS
    ) -> None:
        self._dsn = normalize_dsn(dsn)
        self._connect_timeout = connect_timeout

    def _connect(self) -> psycopg.Connection:
        return psycopg.connect(self._dsn, connect_timeout=self._connect_timeout)

    def _fetch(self, sql: str, params: Sequence, limit: int | None = None) -> list[tuple]:
        """Execute one builder-rendered statement and return its rows.

        ``params or None`` matters: psycopg treats an empty sequence as "this
        query is parameterized" and would then try to interpret any literal
        ``%`` in the SQL as a placeholder. The builder's parameterless
        statements (period range) have no ``%`` today, but passing ``None``
        keeps that from becoming a latent trap.

        Phase 11 Task 2 (doc 06 section 3): wrapped in a single ``db:query``
        span -- a pure wrapper around this method's EXISTING body (connect,
        execute, fetch), zero logic change. This is the one place every
        public method on this class funnels its actual query through, so
        wrapping here (once) covers all four -- ``list_dimension_values``,
        ``available_periods``, ``run_metric_query``, ``run_breakdown_query``
        -- rather than four separate, identically-named spans at each call
        site.
        """
        with span("db:query"):
            with self._connect() as conn:
                with conn.cursor() as cur:
                    return _run(cur, sql, params, limit)

    # -- DataClient -------------------------------------------------------

    def list_dimension_values(
        self,
        entity: str,
        column: str,
        search: str | None = None,
        scope_value: str | None = None,
    ) -> list[str]:
        return _shaping.list_dimension_values(
            self._fetch, DIALECT, entity, column, search, scope_value
        )

    def available_periods(self, entity: str, scope_value: str | None = None) -> PeriodRange:
        return _shaping.available_periods(self._fetch, DIALECT, entity, scope_value)

    def run_metric_query(self, spec: MetricQuerySpec) -> MetricResult:
        return _shaping.run_metric_query(self._fetch, DIALECT, spec)

    def run_breakdown_query(self, spec: BreakdownQuerySpec) -> BreakdownResult:
        return _shaping.run_breakdown_query(self._fetch, DIALECT, spec)

    def list_months(
        self,
        entity: str,
        filters: Mapping[str, tuple[str, ...]],
        scope_value: str | None = None,
    ) -> list[date]:
        return _shaping.list_months(self._fetch, DIALECT, entity, filters, scope_value)

    def run_frame_query(self, spec: FrameQuerySpec) -> FrameResult:
        return _shaping.run_frame_query(self._fetch, DIALECT, spec)

    @contextmanager
    def snapshot(self) -> Iterator[DataClient]:
        """One read-only REPEATABLE READ connection for a run of queries (D54).

        Isolation and read-only are set BEFORE the first statement (psycopg
        applies them to the next transaction). Exit rolls back (nothing to
        commit) and closes.
        """
        conn = self._connect()
        conn.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        conn.read_only = True
        try:
            yield _SnapshotClient(conn)
        finally:
            conn.rollback()
            conn.close()


class _SnapshotClient:
    """The seven ``DataClient`` calls over one already-open connection."""

    def __init__(self, conn: psycopg.Connection) -> None:
        self._conn = conn

    def _fetch(self, sql: str, params: Sequence, limit: int | None = None) -> list[tuple]:
        with span("db:query"):
            with self._conn.cursor() as cur:
                return _run(cur, sql, params, limit)

    def list_dimension_values(
        self,
        entity: str,
        column: str,
        search: str | None = None,
        scope_value: str | None = None,
    ) -> list[str]:
        return _shaping.list_dimension_values(
            self._fetch, DIALECT, entity, column, search, scope_value
        )

    def available_periods(self, entity: str, scope_value: str | None = None) -> PeriodRange:
        return _shaping.available_periods(self._fetch, DIALECT, entity, scope_value)

    def run_metric_query(self, spec: MetricQuerySpec) -> MetricResult:
        return _shaping.run_metric_query(self._fetch, DIALECT, spec)

    def run_breakdown_query(self, spec: BreakdownQuerySpec) -> BreakdownResult:
        return _shaping.run_breakdown_query(self._fetch, DIALECT, spec)

    def list_months(
        self,
        entity: str,
        filters: Mapping[str, tuple[str, ...]],
        scope_value: str | None = None,
    ) -> list[date]:
        return _shaping.list_months(self._fetch, DIALECT, entity, filters, scope_value)

    def run_frame_query(self, spec: FrameQuerySpec) -> FrameResult:
        return _shaping.run_frame_query(self._fetch, DIALECT, spec)

    @contextmanager
    def snapshot(self) -> Iterator[DataClient]:
        yield self
