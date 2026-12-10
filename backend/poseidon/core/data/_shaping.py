"""Dialect-parametrised row shaping shared by every ``DataClient`` adapter.

Moved out of ``synthetic_client.py`` so the Postgres and Snowflake adapters
build SQL through ``query_builder`` and shape rows through one code path. This
module adds no SQL of its own: each function renders the statement with
``qb.build_*(..., dialect)`` and hands it to the adapter-supplied ``fetch``.

Result shaping notes:

- SQL ``SUM()`` over zero rows is ``NULL``, and every ratio metric is guarded
  by ``NULLIF``. Those arrive as ``None`` and stay ``None`` -- never coerced
  to ``0.0``, which would claim "the total is zero" when the truth is "there
  is nothing to total".
- ``WIN_RATE``'s ``HAVING`` guard can eliminate the single aggregate row
  entirely; that is treated the same way (every metric ``None``).
- ``list_dimension_values`` caps at :data:`DIMENSION_VALUE_LIMIT` rows. The
  cap is applied at fetch time rather than by slicing a fully materialized
  list, so a pathologically wide dimension can never balloon memory.
"""

from collections.abc import Callable, Mapping, Sequence
from datetime import date

from . import query_builder as qb
from .client import (
    BreakdownResult,
    BreakdownRow,
    FrameResult,
    FrameRow,
    MetricResult,
    PeriodRange,
)
from .specs import BreakdownQuerySpec, FrameQuerySpec, MetricQuerySpec

# Dimension-value lists feed pickers and LLM disambiguation prompts, both of
# which are useless past a couple of hundred entries; callers that need to
# narrow further pass ``search``.
DIMENSION_VALUE_LIMIT = 200

# fetch(sql, params, limit) -> rows; ``limit=None`` means fetch all. Each
# adapter supplies one; everything below builds SQL and shapes rows through it,
# so the adapters cannot drift apart.
Fetch = Callable[[str, Sequence, "int | None"], list[tuple]]


def _as_float(value: object) -> float | None:
    """Coerce one aggregate cell to ``float``, preserving SQL ``NULL``.

    Postgres returns ``double precision`` as a Python ``float`` already; the
    conversion exists so a future ``numeric``-typed metric (which psycopg
    hands back as ``Decimal``) still satisfies the ``dict[str, float | None]``
    contract instead of quietly leaking a different numeric type to callers.
    """
    if value is None:
        return None
    return float(value)  # type: ignore[arg-type]


def _as_date(value: object) -> date | None:
    """MIN/MAX of a ``date`` column comes back as ``datetime.date`` already;
    this only guards the NULL case (an empty table) explicitly."""
    if value is None:
        return None
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def _metric_result(spec: MetricQuerySpec, rows: list[tuple]) -> MetricResult:
    # No row at all == the HAVING guard rejected the group; same meaning
    # as an all-NULL aggregate row, so report every metric as unknown.
    cells: Sequence = rows[0] if rows else (None,) * len(spec.metrics)
    return MetricResult(
        entity=spec.entity,
        period=spec.period,
        values={name: _as_float(cell) for name, cell in zip(spec.metrics, cells, strict=True)},
    )


def _breakdown_result(spec: BreakdownQuerySpec, rows: list[tuple]) -> BreakdownResult:
    return BreakdownResult(
        entity=spec.entity,
        group_by=spec.group_by,
        rows=[
            BreakdownRow(
                key=row[0],
                values={
                    name: _as_float(cell) for name, cell in zip(spec.metrics, row[1:], strict=True)
                },
            )
            for row in rows
        ],
    )


def _frame_result(spec: FrameQuerySpec, rows: list[tuple]) -> FrameResult:
    n = len(spec.group_by)
    return FrameResult(
        entity=spec.entity,
        group_by=tuple(spec.group_by),
        rows=[
            FrameRow(
                keys=tuple(_key_text(cell) for cell in row[:n]),
                values={
                    name: _as_float(cell) for name, cell in zip(spec.metrics, row[n:], strict=True)
                },
            )
            for row in rows
        ],
    )


def _key_text(cell: object) -> str:
    """A bucket column comes back as a ``date``; every other key is text.
    ISO form keeps the FrameRow.keys contract (strings) and sorts chronologically."""
    return cell.isoformat() if isinstance(cell, date) else cell


def _months(rows: list[tuple]) -> list[date]:
    return [row[0] for row in rows]


def _period_range(rows: list[tuple]) -> PeriodRange:
    # MIN/MAX over an empty table still returns exactly one row, of NULLs.
    start, end = rows[0] if rows else (None, None)
    return PeriodRange(start=_as_date(start), end=_as_date(end))


def list_dimension_values(
    fetch: Fetch,
    dialect: str,
    entity: str,
    column: str,
    search: str | None,
    scope_value: str | None,
) -> list[str]:
    sql, params = qb.build_dimension_values_query(
        entity, column, search, dialect, scope_value=scope_value
    )
    return [row[0] for row in fetch(sql, params, DIMENSION_VALUE_LIMIT)]


def available_periods(
    fetch: Fetch, dialect: str, entity: str, scope_value: str | None
) -> PeriodRange:
    sql, params = qb.build_period_range_query(entity, dialect, scope_value=scope_value)
    return _period_range(fetch(sql, params, None))


def list_months(
    fetch: Fetch,
    dialect: str,
    entity: str,
    filters: Mapping[str, tuple[str, ...]],
    scope_value: str | None,
) -> list[date]:
    sql, params = qb.build_months_query(entity, filters, dialect, scope_value=scope_value)
    return _months(fetch(sql, params, None))


def run_metric_query(fetch: Fetch, dialect: str, spec: MetricQuerySpec) -> MetricResult:
    sql, params = qb.build_metric_query(spec, dialect)
    return _metric_result(spec, fetch(sql, params, None))


def run_breakdown_query(fetch: Fetch, dialect: str, spec: BreakdownQuerySpec) -> BreakdownResult:
    sql, params = qb.build_breakdown_query(spec, dialect)
    return _breakdown_result(spec, fetch(sql, params, None))


def run_frame_query(fetch: Fetch, dialect: str, spec: FrameQuerySpec) -> FrameResult:
    sql, params = qb.build_frame_query(spec, dialect)
    return _frame_result(spec, fetch(sql, params, None))
