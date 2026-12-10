"""``DataClient`` over the certified Snowflake tables (spec 6.1-6.2, D87).

Like ``SyntheticDataClient`` this module owns no SQL: every statement comes
from ``query_builder`` rendered on the ``"snowflake"`` dialect and is executed
verbatim with the builder's bound parameters (the connector's default
``pyformat`` paramstyle reads the builder's ``%s`` placeholders). Row shaping
is ``_shaping``'s, shared with the Postgres adapter.

Connection policy: ONE connection, opened on the first statement and reused,
because browser SSO opens a sign-in tab per connection. A ``threading.Lock``
is held per statement (execute plus fetch, plus the one reconnect-and-retry),
never across a ``snapshot()``. A closed or expired session (``_SESSION_EXPIRED``)
is closed, reopened once and the statement retried once; anything else, or a
second failure, raises ``SnowflakeDataError``.

The connector is imported lazily, inside :func:`_default_connect` and on the
error path only, so importing this module (and the offline suite) never loads
``snowflake.connector``.

Connector facts, checked against the INSTALLED snowflake-connector-python 5.3.0
(the "Universal Driver"; its ``auth/`` package holds only
``workload_identity.py``, the authenticator list lives elsewhere):

- Authenticator strings: ``snowflake/connector/_internal/authenticator_type.py``
  ``AuthenticatorType.PROGRAMMATIC_ACCESS_TOKEN = "PROGRAMMATIC_ACCESS_TOKEN"``
  and ``AuthenticatorType.OAUTH = "OAUTH"`` (re-exported as
  ``network.PROGRAMMATIC_ACCESS_TOKEN`` / ``network.OAUTH_AUTHENTICATOR``),
  ``AuthenticatorType.EXTERNAL_BROWSER = "EXTERNALBROWSER"``. The Rust core's
  parser (``_core/sf_core_python*.pyd``) lists the allowed values as
  "snowflake, ..., programmatic_access_token, ..., externalbrowser, oauth, ...
  (case-insensitive)", so lower-case ``externalbrowser`` is accepted too.
- ``token``: ``connection_config.py`` ``token`` -- "Pre-acquired bearer token
  (PAT, legacy OAUTH, or OIDC WIF) ... Required when
  authenticator=PROGRAMMATIC_ACCESS_TOKEN".
- ``login_timeout``, ``client_session_keep_alive``, ``host``, ``role``,
  ``warehouse`` are ``connection_config.py`` fields; ``session_parameters`` is
  ``_internal/connection_config_mixin.py``'s.
- Errors: ``errors.Error`` carries ``errno`` (the Snowflake GS code when the
  core reports one: ``_internal/api_client/client_api.py``
  ``_convert_application_error``) and ``msg``.
"""

import logging
import re
import threading
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Any

from poseidon.core.config import Settings
from poseidon.core.obs import span

from . import _shaping
from .client import (
    BreakdownResult,
    DataClient,
    FrameResult,
    MetricResult,
    PeriodRange,
    SnowflakeDataError,
)
from .specs import BreakdownQuerySpec, FrameQuerySpec, MetricQuerySpec

logger = logging.getLogger(__name__)

DIALECT = "snowflake"
LOGIN_TIMEOUT_SECONDS = 30
QUERY_TAG = "poseidon"

# SPCS mounts a fresh OAuth token here and rotates it; read on every connect.
# A module constant so tests can point it at a tmp file.
_SPCS_TOKEN_PATH = Path("/snowflake/session/token")

_MISSING_TOKEN = (
    "snowflake data client has no token: set SNOWFLAKE_TOKEN or SNOWFLAKE_TOKEN_FILE, "
    "or run inside SPCS"
)

# Setting value -> the authenticator string the installed connector accepts
# (see the module docstring for the source of each).
_AUTHENTICATORS = {
    "externalbrowser": "externalbrowser",
    "programmatic_access_token": "PROGRAMMATIC_ACCESS_TOKEN",
    "oauth": "OAUTH",
}

# Connector errnos meaning "this session is gone; a new connection will work".
# From the installed 5.3.0 source:
# - 390112 "Session token expired" and 390111 "Session already gone": the Rust
#   core's own messages (strings in ``_core/sf_core_python*.pyd``); the GS code
#   becomes ``errno`` via ``client_api._convert_application_error``.
# - 250002 ``ER_CONNECTION_IS_CLOSED`` (``_internal/errorcode.py``), raised by
#   ``_internal/connection/decorators._raise_if_connection_closed``.
# - 390114, the server's "authentication token has expired": absent from the
#   installed source, but the core passes the server's code through as errno
#   (``client_api.py`` ``errno = vendor_code ...``). PENDING live verification.
# A ``ReauthenticationRequest`` (``errors.py``: "the session cannot be renewed;
# open a new connection") also reconnects, whatever its errno: see
# ``_is_session_expired``.
_SESSION_EXPIRED = frozenset({390111, 390112, 390114, 250002})

# Copied from wfs_core/snowflake_client.py (the wfs execute_query guard).
_FORBIDDEN_KEYWORDS = (
    "INSERT",
    "UPDATE",
    "DELETE",
    "DROP",
    "ALTER",
    "CREATE",
    "TRUNCATE",
    "MERGE",
    "GRANT",
    "REVOKE",
    "CALL",
    "EXECUTE",
)
_LINE_COMMENT_RE = re.compile(r"--[^\n]*")
_BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
_KEYWORD_RES = {kw: re.compile(rf"\b{kw}\b") for kw in _FORBIDDEN_KEYWORDS}


def assert_read_only(sql: str) -> None:
    """Reject anything but one SELECT/WITH statement (defence in depth, doc 04 3).

    Comments are stripped first so DML cannot hide behind a leading comment;
    forbidden keywords are matched as whole words anywhere, which also stops a
    stacked ``SELECT 1; DROP TABLE x``. Builder output always passes.
    """
    cleaned = _LINE_COMMENT_RE.sub(" ", _BLOCK_COMMENT_RE.sub(" ", sql)).strip().upper()
    if not (cleaned.startswith("SELECT") or cleaned.startswith("WITH")):
        raise SnowflakeDataError("read-only guard: only SELECT/WITH statements are allowed")
    for keyword, pattern in _KEYWORD_RES.items():
        if pattern.search(cleaned):
            raise SnowflakeDataError(f"read-only guard: forbidden SQL keyword {keyword}")


def _resolve_token(settings: Settings) -> str:
    """The bearer token, resolved afresh on every call (never cached: the SPCS
    file rotates). SNOWFLAKE_TOKEN, else SNOWFLAKE_TOKEN_FILE, else (oauth
    only) the SPCS session-token file. A SNOWFLAKE_TOKEN_FILE that is set but
    unreadable raises, naming the path (never its contents), instead of
    falling through to another source."""
    if settings.snowflake_token is not None:
        token = settings.snowflake_token.get_secret_value().strip()
        if token:
            return token
    if settings.snowflake_token_file:
        path = Path(settings.snowflake_token_file)
        try:
            token = path.read_text().strip()
        except OSError as exc:
            raise SnowflakeDataError(
                f"cannot read SNOWFLAKE_TOKEN_FILE {path}: {exc.strerror or type(exc).__name__}"
            ) from None
        if token:
            return token
    if settings.snowflake_authenticator == "oauth":
        try:
            token = _SPCS_TOKEN_PATH.read_text().strip()
        except OSError:
            token = ""
        if token:
            return token
    raise SnowflakeDataError(_MISSING_TOKEN)


def connect_kwargs(settings: Settings) -> dict[str, Any]:
    """The ``snowflake.connector.connect`` kwargs for ``settings`` (token resolved now)."""
    authenticator = settings.snowflake_authenticator
    kwargs: dict[str, Any] = {
        "account": settings.snowflake_account,
        "warehouse": settings.snowflake_warehouse,
    }
    if authenticator != "oauth" and settings.snowflake_user:
        kwargs["user"] = settings.snowflake_user
    if settings.snowflake_role:
        kwargs["role"] = settings.snowflake_role
    if settings.snowflake_host:
        kwargs["host"] = settings.snowflake_host
    kwargs["authenticator"] = _AUTHENTICATORS[authenticator]
    if authenticator != "externalbrowser":
        kwargs["token"] = _resolve_token(settings)
    kwargs["login_timeout"] = LOGIN_TIMEOUT_SECONDS
    kwargs["client_session_keep_alive"] = True
    kwargs["session_parameters"] = {
        "QUERY_TAG": QUERY_TAG,
        "STATEMENT_TIMEOUT_IN_SECONDS": settings.snowflake_statement_timeout_seconds,
    }
    return kwargs


def _default_connect(**kwargs: Any) -> Any:
    import snowflake.connector  # lazy: module import must not load the connector

    return snowflake.connector.connect(**kwargs)


def _is_connector_error(exc: BaseException) -> bool:
    try:
        from snowflake.connector.errors import Error  # lazy, error path only
    except ImportError:
        return False
    return isinstance(exc, Error)


def _is_session_expired(exc: BaseException) -> bool:
    """A connector error meaning "open a new connection": a known errno, or a
    ``ReauthenticationRequest``, which 5.3.0 raises whenever the core flags
    ``reauthentication_required`` regardless of errno
    (``client_api._resolve_exception_class``: it "wins unconditionally")."""
    if getattr(exc, "errno", None) in _SESSION_EXPIRED:
        return True
    from snowflake.connector.errors import ReauthenticationRequest  # lazy, error path only

    return isinstance(exc, ReauthenticationRequest)


class SnowflakeDataClient:
    """``DataClient`` (structurally) over Snowflake via the official connector."""

    def __init__(self, settings: Settings, connect: Callable[..., Any] | None = None) -> None:
        self._settings = settings
        # Resolved here, not as a default argument, so a monkeypatched
        # module-level _default_connect applies to clients built afterwards.
        self._connect = connect or _default_connect
        self._conn: Any = None
        self._token: str | None = None  # last resolved token, kept only to scrub errors
        self._lock = threading.Lock()

    # -- connection -------------------------------------------------------

    def _open(self) -> Any:
        if self._conn is None:
            kwargs = connect_kwargs(self._settings)
            self._token = kwargs.get("token")
            self._conn = self._connect(**kwargs)
        return self._conn

    def _close_locked(self) -> None:
        conn, self._conn = self._conn, None
        if conn is not None:
            try:
                conn.close()
            except Exception:  # a dead session may fail to close; it is dropped either way
                logger.debug("snowflake connection close failed; dropping it")

    def close(self) -> None:
        with self._lock:
            self._close_locked()

    def _execute(self, sql: str, params: Sequence, limit: int | None) -> list[tuple]:
        cur = self._open().cursor()
        try:
            # ``params or None``: an empty list would still switch on pyformat
            # interpolation of any literal ``%`` in the SQL.
            cur.execute(sql, params or None)
            return cur.fetchall() if limit is None else cur.fetchmany(limit)
        finally:
            cur.close()

    def _attempt(self, sql: str, params: Sequence, limit: int | None) -> tuple[Any, Any]:
        """``(rows, None)``, or ``(None, exc)`` for a connector error; anything
        else propagates untouched."""
        try:
            return self._execute(sql, params, limit), None
        except Exception as exc:
            if not _is_connector_error(exc):
                raise
            return None, exc

    def _error(self, exc: Any) -> SnowflakeDataError:
        """Scrubbed, unchained ``SnowflakeDataError`` from the connector's errno and
        bare message (``raw_msg``; ``msg`` already embeds the code). A missing or
        ``-1`` errno is left out rather than printed."""
        errno = getattr(exc, "errno", None)
        if not isinstance(errno, int) or errno < 0:
            errno = None
        text = getattr(exc, "raw_msg", None) or getattr(exc, "msg", "") or ""
        prefix = "snowflake error" if errno is None else f"snowflake error {errno}"
        message = f"{prefix}: {text}"
        if self._token:
            message = message.replace(self._token, "***")
        err = SnowflakeDataError(message, errno=errno)
        err.__cause__ = None
        err.__context__ = None
        err.__suppress_context__ = True
        return err

    def _fetch(self, sql: str, params: Sequence, limit: int | None = None) -> list[tuple]:
        """Run one builder statement; the single funnel for all seven calls.

        The ``SnowflakeDataError`` is raised OUTSIDE any ``except`` block, so
        Python never links the unscrubbed connector error as its ``__context__``.
        """
        assert_read_only(sql)
        with span("db:query"):
            with self._lock:
                rows, exc = self._attempt(sql, params, limit)
                if exc is None:
                    return rows
                if _is_session_expired(exc):
                    logger.warning(
                        "snowflake session expired (errno %s); reconnecting once",
                        getattr(exc, "errno", None),
                    )
                    self._close_locked()
                    rows, exc = self._attempt(sql, params, limit)
                    if exc is None:
                        return rows
                err = self._error(exc)
                del exc
            raise err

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
        """Yields this client. Snowflake statements need no shared transaction
        (spec 6.4); the drift check around a snapshot arrives separately."""
        yield self
