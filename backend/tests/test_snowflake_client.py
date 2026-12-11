"""``SnowflakeDataClient`` over the certified builder SQL (spec 6.1-6.2).

No test here opens a real connection or socket: every client gets a fake
``connect`` that records its kwargs and hands back a fake connection whose
cursor records ``(sql, params)`` and returns scripted rows. Settings are built
hermetically (every Settings env var cleared, no dotenv), because this shell
carries real ``SNOWFLAKE_*`` values that must never reach a test.
"""

import logging
import math
import os
import re
import subprocess
import sys
import traceback
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from poseidon.core.data import query_builder as qb
from poseidon.core.data.specs import (
    BreakdownQuerySpec,
    FrameQuerySpec,
    MetricQuerySpec,
    PeriodWindow,
)

ENTITY = "MARINE_SALES_PLANNING_V"
PERIOD = PeriodWindow(date(2026, 4, 1), date(2026, 5, 1))
FILTERS = {"LOC_NM": ("SINGAPORE",)}
TOKEN = "test-token-not-real"
MISSING_TOKEN = (
    "snowflake data client has no token: set SNOWFLAKE_TOKEN or SNOWFLAKE_TOKEN_FILE, "
    "or run inside SPCS"
)
SESSION_PARAMS = {"QUERY_TAG": "poseidon", "STATEMENT_TIMEOUT_IN_SECONDS": 120}

REQUIRED = {"DATABASE_URL": "postgresql+psycopg://x:x@localhost:5432/poseidon"}
BASE = {
    "DATA_BACKEND": "snowflake",
    "SNOWFLAKE_ACCOUNT": "wfs.us-east-1",
    "SNOWFLAKE_USER": "someone@example.com",
    "SNOWFLAKE_WAREHOUSE": "MCA_WH",
    "SNOWFLAKE_ROLE": "CDP_SF_MCA_SANDBOX",
}


def make_settings(monkeypatch, **overrides):
    """Hermetic Settings (the test_config.py pattern); an override of None drops a key."""
    from poseidon.core.config import Settings

    for key in (name.upper() for name in Settings.model_fields):
        monkeypatch.delenv(key, raising=False)
    env = {**REQUIRED, **BASE, **overrides}
    for key, value in env.items():
        if value is not None:
            monkeypatch.setenv(key, str(value))
    return Settings(_env_file=None)


# -- fakes ----------------------------------------------------------------


class FakeCursor:
    def __init__(self, owner: "FakeConnect") -> None:
        self._owner = owner

    def execute(self, sql, params=None):
        self._owner.executed.append((sql, params))
        if self._owner.failures:
            raise self._owner.failures.pop(0)
        return self

    def fetchall(self):
        return list(self._owner.rows)

    def fetchmany(self, size):
        self._owner.fetchmany_sizes.append(size)
        return list(self._owner.rows)[:size]

    def close(self):
        pass


class FakeConnection:
    def __init__(self, owner: "FakeConnect") -> None:
        self._owner = owner
        self.closed = False

    def cursor(self):
        return FakeCursor(self._owner)

    def close(self):
        self.closed = True


class FakeConnect:
    """Stands in for ``snowflake.connector.connect``; records every call's kwargs."""

    def __init__(self, rows=None, failures=None) -> None:
        self.rows = list(rows or [])
        self.failures = list(failures or [])
        self.calls: list[dict] = []
        self.connections: list[FakeConnection] = []
        self.executed: list[tuple] = []
        self.fetchmany_sizes: list[int] = []

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        conn = FakeConnection(self)
        self.connections.append(conn)
        return conn


def connector_error(errno: int, msg: str):
    """A real connector exception instance (the class the client must recognise)."""
    from snowflake.connector.errors import OperationalError

    return OperationalError(msg=msg, errno=errno)


def make_client(settings, fake):
    from poseidon.core.data.snowflake_client import SnowflakeDataClient

    return SnowflakeDataClient(settings, connect=fake)


def _metric_spec():
    return MetricQuerySpec(entity=ENTITY, metrics=("VOLUME", "GP"), period=PERIOD, filters=FILTERS)


def _breakdown_spec():
    return BreakdownQuerySpec(
        entity=ENTITY,
        metrics=("GP",),
        period=PERIOD,
        group_by="LOC_NM",
        order_by_metric="GP",
        top_n=5,
        filters=FILTERS,
    )


def _frame_spec():
    return FrameQuerySpec(
        entity=ENTITY,
        metrics=("VOLUME", "GP"),
        period=PERIOD,
        group_by=("MONTH", "LOC_NM"),
        filters=FILTERS,
    )


# -- SQL ------------------------------------------------------------------


def test_runs_builder_sql_verbatim_for_each_call(monkeypatch):
    d = "snowflake"
    cases = [
        (
            lambda c: c.list_dimension_values(ENTITY, "LOC_NM", "SING"),
            qb.build_dimension_values_query(ENTITY, "LOC_NM", "SING", d, scope_value=None),
        ),
        (
            lambda c: c.available_periods(ENTITY),
            qb.build_period_range_query(ENTITY, d, scope_value=None),
        ),
        (
            lambda c: c.list_months(ENTITY, FILTERS),
            qb.build_months_query(ENTITY, FILTERS, d, scope_value=None),
        ),
        (lambda c: c.run_metric_query(_metric_spec()), qb.build_metric_query(_metric_spec(), d)),
        (
            lambda c: c.run_breakdown_query(_breakdown_spec()),
            qb.build_breakdown_query(_breakdown_spec(), d),
        ),
        (lambda c: c.run_frame_query(_frame_spec()), qb.build_frame_query(_frame_spec(), d)),
    ]
    settings = make_settings(monkeypatch)
    for call, (sql, params) in cases:
        fake = FakeConnect()
        call(make_client(settings, fake))
        assert fake.executed == [(sql, params or None)]

    # list_dimension_values caps at fetch time; nothing else uses fetchmany.
    fake = FakeConnect()
    make_client(settings, fake).list_dimension_values(ENTITY, "LOC_NM")
    assert fake.fetchmany_sizes == [200]

    # snapshot() runs the same builder SQL; on this empty entity the drift
    # fingerprint is the period-range statement alone, taken before and after.
    fake = FakeConnect()
    client = make_client(settings, fake)
    with client.snapshot() as snap:
        snap.available_periods(ENTITY)
    sql, params = qb.build_period_range_query(ENTITY, d, scope_value=None)
    assert fake.executed == [(sql, params or None)] * 3


def test_connects_once_across_calls(monkeypatch):
    fake = FakeConnect()
    client = make_client(make_settings(monkeypatch), fake)
    client.available_periods(ENTITY)
    client.list_months(ENTITY, FILTERS)
    client.run_metric_query(_metric_spec())
    assert len(fake.calls) == 1
    assert len(fake.executed) == 3


def test_close_closes_the_connection(monkeypatch):
    fake = FakeConnect()
    client = make_client(make_settings(monkeypatch), fake)
    client.available_periods(ENTITY)
    client.close()
    assert fake.connections[0].closed
    client.close()  # idempotent


# -- connect kwargs -------------------------------------------------------


def test_connect_kwargs_externalbrowser(monkeypatch):
    from poseidon.core.data.snowflake_client import connect_kwargs

    assert connect_kwargs(make_settings(monkeypatch)) == {
        "account": "wfs.us-east-1",
        "user": "someone@example.com",
        "warehouse": "MCA_WH",
        "role": "CDP_SF_MCA_SANDBOX",
        "authenticator": "externalbrowser",
        "login_timeout": 120,
        "client_session_keep_alive": True,
        "session_parameters": SESSION_PARAMS,
    }


def test_connect_kwargs_pat_and_oauth(monkeypatch, tmp_path):
    from poseidon.core.data import snowflake_client as sc

    host = "example.snowflakecomputing.com"
    pat = make_settings(
        monkeypatch,
        SNOWFLAKE_AUTHENTICATOR="programmatic_access_token",
        SNOWFLAKE_TOKEN=TOKEN,
        SNOWFLAKE_HOST=host,
        SNOWFLAKE_STATEMENT_TIMEOUT_SECONDS=45,
    )
    assert sc.connect_kwargs(pat) == {
        "account": "wfs.us-east-1",
        "user": "someone@example.com",
        "warehouse": "MCA_WH",
        "role": "CDP_SF_MCA_SANDBOX",
        "host": host,
        "authenticator": "PROGRAMMATIC_ACCESS_TOKEN",
        "token": TOKEN,
        "login_timeout": 120,
        "client_session_keep_alive": True,
        "session_parameters": {"QUERY_TAG": "poseidon", "STATEMENT_TIMEOUT_IN_SECONDS": 45},
    }

    # oauth never sends user or role, even when configured (doc 07: the role must
    # not be set on an OAuth connection or the token breaks).
    oauth = make_settings(
        monkeypatch, SNOWFLAKE_AUTHENTICATOR="oauth", SNOWFLAKE_TOKEN=TOKEN, SNOWFLAKE_HOST=host
    )
    assert sc.connect_kwargs(oauth) == {
        "account": "wfs.us-east-1",
        "warehouse": "MCA_WH",
        "host": host,
        "authenticator": "OAUTH",
        "token": TOKEN,
        "login_timeout": 120,
        "client_session_keep_alive": True,
        "session_parameters": SESSION_PARAMS,
    }

    # oauth with no token configured falls back to the SPCS session-token file.
    spcs = tmp_path / "spcs-token"
    spcs.write_text(TOKEN + "-spcs\n")
    monkeypatch.setattr(sc, "_SPCS_TOKEN_PATH", spcs)
    oauth_spcs = make_settings(monkeypatch, SNOWFLAKE_AUTHENTICATOR="oauth", SNOWFLAKE_USER=None)
    kwargs = sc.connect_kwargs(oauth_spcs)
    assert kwargs["token"] == TOKEN + "-spcs"
    assert "user" not in kwargs
    assert "role" not in kwargs


def test_token_file_read_fresh_on_each_connect(monkeypatch, tmp_path):
    token_file = tmp_path / "t"
    token_file.write_text(TOKEN + "-1\n")
    settings = make_settings(
        monkeypatch,
        SNOWFLAKE_AUTHENTICATOR="programmatic_access_token",
        SNOWFLAKE_TOKEN_FILE=str(token_file),
    )
    fake = FakeConnect()
    client = make_client(settings, fake)
    client.available_periods(ENTITY)
    token_file.write_text(TOKEN + "-2\n")
    client.close()  # force a reconnect
    client.available_periods(ENTITY)
    assert [call["token"] for call in fake.calls] == [TOKEN + "-1", TOKEN + "-2"]


def test_token_takes_precedence_over_token_file(monkeypatch, tmp_path):
    token_file = tmp_path / "t"
    token_file.write_text("file-token-not-real\
")
    settings = make_settings(
        monkeypatch,
        SNOWFLAKE_AUTHENTICATOR="programmatic_access_token",
        SNOWFLAKE_TOKEN=TOKEN,
        SNOWFLAKE_TOKEN_FILE=str(token_file),
    )
    from poseidon.core.data.snowflake_client import connect_kwargs

    assert connect_kwargs(settings)["token"] == TOKEN


def test_missing_token_message(monkeypatch, tmp_path):
    from poseidon.core.data import snowflake_client as sc
    from poseidon.core.data.client import SnowflakeDataError

    monkeypatch.setattr(sc, "_SPCS_TOKEN_PATH", tmp_path / "absent")
    for authenticator in ("programmatic_access_token", "oauth"):
        settings = make_settings(monkeypatch, SNOWFLAKE_AUTHENTICATOR=authenticator)
        with pytest.raises(SnowflakeDataError, match=f"^{re.escape(MISSING_TOKEN)}$"):
            sc.connect_kwargs(settings)
        fake = FakeConnect()
        with pytest.raises(SnowflakeDataError, match=f"^{re.escape(MISSING_TOKEN)}$"):
            make_client(settings, fake).available_periods(ENTITY)
        assert fake.calls == []


def test_unreadable_token_file_names_the_path(monkeypatch, tmp_path):
    """A SNOWFLAKE_TOKEN_FILE that is set but missing raises, naming the path; it
    never falls through to the generic message or to the SPCS file."""
    from poseidon.core.data import snowflake_client as sc
    from poseidon.core.data.client import SnowflakeDataError

    spcs = tmp_path / "spcs-token"
    spcs.write_text(TOKEN + "-spcs\n")
    monkeypatch.setattr(sc, "_SPCS_TOKEN_PATH", spcs)
    missing = tmp_path / "no-such-token-file"
    for authenticator in ("programmatic_access_token", "oauth"):
        settings = make_settings(
            monkeypatch, SNOWFLAKE_AUTHENTICATOR=authenticator, SNOWFLAKE_TOKEN_FILE=str(missing)
        )
        with pytest.raises(SnowflakeDataError) as excinfo:
            sc.connect_kwargs(settings)
        message = str(excinfo.value)
        assert "SNOWFLAKE_TOKEN_FILE" in message
        assert str(missing) in message
        assert message != MISSING_TOKEN
        assert TOKEN not in message


# -- read-only guard ------------------------------------------------------

REJECTED = ("DELETE FROM x", "SELECT 1; DROP TABLE x", "/* hi */ UPDATE x SET a=1")
ACCEPTED = ("SELECT 1", "WITH a AS (SELECT 1) SELECT * FROM a")


def test_read_only_guard(monkeypatch):
    from poseidon.core.data.client import SnowflakeDataError
    from poseidon.core.data.snowflake_client import assert_read_only

    for statement in ACCEPTED:
        assert_read_only(statement)
    for statement in REJECTED:
        with pytest.raises(SnowflakeDataError):
            assert_read_only(statement)

    # The client runs the guard on every statement it is handed, before it
    # connects: a builder that ever emitted DML would be stopped here.
    settings = make_settings(monkeypatch)
    for statement in REJECTED:
        monkeypatch.setattr(qb, "build_period_range_query", lambda *a, s=statement, **k: (s, []))
        fake = FakeConnect()
        with pytest.raises(SnowflakeDataError):
            make_client(settings, fake).available_periods(ENTITY)
        assert fake.calls == [] and fake.executed == []
    for statement in ACCEPTED:
        monkeypatch.setattr(qb, "build_period_range_query", lambda *a, s=statement, **k: (s, []))
        fake = FakeConnect()
        make_client(settings, fake).available_periods(ENTITY)
        assert fake.executed == [(statement, None)]


# -- errors ---------------------------------------------------------------


def test_reconnects_once_on_expired_session(monkeypatch):
    fake = FakeConnect(
        rows=[(Decimal("12.5"), Decimal("3"))],
        failures=[connector_error(390112, "Session token expired")],
    )
    client = make_client(make_settings(monkeypatch), fake)
    result = client.run_metric_query(_metric_spec())
    assert result.values == {"VOLUME": 12.5, "GP": 3.0}
    assert len(fake.calls) == 2
    assert fake.connections[0].closed
    assert len(fake.executed) == 2 and fake.executed[0] == fake.executed[1]


def test_second_failure_raises_snowflake_data_error(monkeypatch):
    from poseidon.core.data.client import SnowflakeDataError

    fake = FakeConnect(
        failures=[
            connector_error(390112, "Session token expired"),
            connector_error(390112, "Session token expired"),
        ]
    )
    client = make_client(make_settings(monkeypatch), fake)
    with pytest.raises(SnowflakeDataError) as excinfo:
        client.available_periods(ENTITY)
    assert excinfo.value.errno == 390112
    # Built from the bare connector text: the code appears once, not twice.
    assert str(excinfo.value) == "snowflake error 390112: Session token expired"
    assert len(fake.calls) == 2  # reconnected once, never twice
    assert len(fake.executed) == 2


def test_error_text_omits_a_missing_errno(monkeypatch):
    from poseidon.core.data.client import SnowflakeDataError

    fake = FakeConnect(failures=[connector_error(-1, "Driver communication error")])
    client = make_client(make_settings(monkeypatch), fake)
    with pytest.raises(SnowflakeDataError) as excinfo:
        client.available_periods(ENTITY)
    assert str(excinfo.value) == "snowflake error: Driver communication error"
    assert excinfo.value.errno is None


def test_reconnects_once_on_reauthentication_request(monkeypatch):
    """5.3.0 marks a dead session by CLASS (ReauthenticationRequest "wins
    unconditionally", client_api._resolve_exception_class), whatever errno the
    server code gives it, so an errno outside _SESSION_EXPIRED must still reconnect."""
    import warnings

    from snowflake.connector.errors import ReauthenticationRequest

    from poseidon.core.data import snowflake_client as sc

    errno = 390199
    assert errno not in sc._SESSION_EXPIRED
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # the connector warns about this class's future base
        reauth = ReauthenticationRequest(msg="Session cannot be renewed", errno=errno)
    fake = FakeConnect(rows=[(Decimal("12.5"), Decimal("3"))], failures=[reauth])
    client = make_client(make_settings(monkeypatch), fake)
    result = client.run_metric_query(_metric_spec())
    assert result.values == {"VOLUME": 12.5, "GP": 3.0}
    assert len(fake.calls) == 2
    assert fake.connections[0].closed


def test_other_connector_error_is_not_retried(monkeypatch):
    from poseidon.core.data.client import SnowflakeDataError

    fake = FakeConnect(failures=[connector_error(2003, "Object does not exist")])
    client = make_client(make_settings(monkeypatch), fake)
    with pytest.raises(SnowflakeDataError) as excinfo:
        client.available_periods(ENTITY)
    assert excinfo.value.errno == 2003
    assert "Object does not exist" in str(excinfo.value)
    assert len(fake.calls) == 1 and len(fake.executed) == 1


def test_non_connector_error_propagates_untouched(monkeypatch):
    boom = ValueError("not a connector error")
    fake = FakeConnect(failures=[boom])
    client = make_client(make_settings(monkeypatch), fake)
    with pytest.raises(ValueError) as excinfo:
        client.available_periods(ENTITY)
    assert excinfo.value is boom


def test_token_never_in_error_text_or_logs(monkeypatch, caplog):
    from poseidon.core.data.client import SnowflakeDataError

    settings = make_settings(
        monkeypatch, SNOWFLAKE_AUTHENTICATOR="programmatic_access_token", SNOWFLAKE_TOKEN=TOKEN
    )
    fake = FakeConnect(
        failures=[
            connector_error(390112, f"Session token expired for {TOKEN}"),
            connector_error(390112, f"Session token expired for {TOKEN}"),
        ]
    )
    client = make_client(settings, fake)
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(SnowflakeDataError) as excinfo:
            client.available_periods(ENTITY)
    err = excinfo.value
    text = "".join(traceback.format_exception(err))
    assert TOKEN not in str(err)
    assert TOKEN not in text
    assert "***" in str(err)
    # The unscrubbed original must not stay reachable from the raised error.
    assert not hasattr(err, "cause")
    seen, stack = [], [err]
    while stack:
        current = stack.pop()
        seen.append(current)
        for linked in (current.__cause__, current.__context__):
            if linked is not None and linked not in seen:
                stack.append(linked)
    for linked in seen:
        assert TOKEN not in str(linked)
        assert TOKEN not in repr(getattr(linked, "__dict__", {}))
    assert err.__cause__ is None and err.__context__ is None
    for record in caplog.records:
        assert TOKEN not in record.getMessage()
        assert TOKEN not in repr(record.__dict__)


# -- import hygiene -------------------------------------------------------


def test_module_import_does_not_import_connector():
    env = {k: v for k, v in os.environ.items() if not k.startswith("SNOWFLAKE_")}
    code = (
        "import sys\n"
        "import poseidon.core.data.snowflake_client\n"
        "assert 'snowflake.connector' not in sys.modules, 'connector imported eagerly'\n"
    )
    backend = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, "-B", "-c", code], cwd=backend, env=env, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr


# -- snapshot drift (spec 6.3-6.4) -------------------------------------------

_FP_RANGE = (date(2026, 1, 1), date(2026, 4, 30))


class FingerprintConnect(FakeConnect):
    """Answers period-range SQL with a fixed range and metric SQL from a script
    (one ``(VOLUME, GP, NUM_WON, NUM_INQUIRIES)`` tuple per metric statement)."""

    def __init__(self, metric_rows) -> None:
        super().__init__()
        self._script = list(metric_rows)

    @property
    def rows(self):
        sql = self.executed[-1][0]
        if "MIN(" in sql:
            return [_FP_RANGE]
        if "SUM(" in sql:
            return [self._script.pop(0)]
        return [(date(2026, 4, 1),)]  # a months query

    @rows.setter
    def rows(self, _value):
        pass


def test_snapshot_no_drift_when_unchanged(monkeypatch):
    fake = FingerprintConnect([(1.0, 2.0, 3.0, 4.0), (1.0, 2.0, 3.0, 4.0)])
    client = make_client(make_settings(monkeypatch), fake)
    with client.snapshot() as snap:
        snap.list_months(ENTITY, {})
    # fingerprint before (range + metrics) and again after: four statements
    # beyond the block's own list_months
    assert len(fake.executed) == 5


def test_snapshot_raises_drift_when_fingerprint_changes(monkeypatch):
    from poseidon.core.data.client import SnapshotDrift

    fake = FingerprintConnect([(1.0, 2.0, 3.0, 4.0), (9.0, 2.0, 3.0, 4.0)])
    client = make_client(make_settings(monkeypatch), fake)
    with pytest.raises(SnapshotDrift, match=f"{ENTITY} changed during the snapshot"):
        with client.snapshot() as snap:
            snap.list_months(ENTITY, {})


def test_snapshot_ignores_one_ulp_float_difference(monkeypatch):
    # FLOAT SUMs are not bit-stable across re-aggregation; one ulp is not drift.
    bumped = math.nextafter(2.0, 3.0)
    assert bumped != 2.0
    fake = FingerprintConnect([(1.0, 2.0, 3.0, 4.0), (1.0, bumped, 3.0, 4.0)])
    client = make_client(make_settings(monkeypatch), fake)
    with client.snapshot() as snap:
        snap.list_months(ENTITY, {})


@pytest.mark.parametrize("after", [(1.000001, 2.0, 3.0, 4.0), (1.0, 2.0, 4.0, 4.0)])
def test_snapshot_still_detects_a_real_change(monkeypatch, after):
    from poseidon.core.data.client import SnapshotDrift

    fake = FingerprintConnect([(1.0, 2.0, 3.0, 4.0), after])
    client = make_client(make_settings(monkeypatch), fake)
    with pytest.raises(SnapshotDrift):
        with client.snapshot() as snap:
            snap.list_months(ENTITY, {})


def test_snapshot_fingerprint_window_is_inclusive_end_plus_one_day(monkeypatch):
    fake = FingerprintConnect([(1.0, 2.0, 3.0, 4.0), (1.0, 2.0, 3.0, 4.0)])
    client = make_client(make_settings(monkeypatch), fake)
    with client.snapshot() as snap:
        snap.list_months(ENTITY, {})
    spec = MetricQuerySpec(
        entity=ENTITY,
        metrics=("VOLUME", "GP", "NUM_WON", "NUM_INQUIRIES"),
        period=PeriodWindow(date(2026, 1, 1), date(2026, 5, 1)),
    )
    sql, params = qb.build_metric_query(spec, "snowflake")
    assert (sql, params or None) in fake.executed


def test_snapshot_fingerprints_only_touched_entities(monkeypatch):
    fake = FakeConnect()
    client = make_client(make_settings(monkeypatch), fake)
    with client.snapshot():
        pass
    assert fake.executed == []
    assert fake.calls == []  # never even connected


def test_snapshot_does_not_fingerprint_after_a_failing_block(monkeypatch):
    fake = FingerprintConnect([(1.0, 2.0, 3.0, 4.0)])
    client = make_client(make_settings(monkeypatch), fake)
    with pytest.raises(ValueError, match="boom"):
        with client.snapshot() as snap:
            snap.list_months(ENTITY, {})
            raise ValueError("boom")
    assert len(fake.executed) == 3  # fingerprint (2) + list_months, no second fingerprint
