"""Live checks of ``SnowflakeDataClient`` against real Snowflake (spec 6.5).

Opt in with ``POSEIDON_SNOWFLAKE_LIVE=1`` and always file-scope the run:

    POSEIDON_SNOWFLAKE_LIVE=1 ... -m snowflake_live tests/test_snowflake_client_live.py

``Settings()`` is built from the operator's environment (``DATA_BACKEND=snowflake``
and the ``SNOWFLAKE_*`` values), and the default sign-in opens a browser tab.
With no dotenv (``POSEIDON_ENV_FILE=``) ``DATABASE_URL`` must also be set, to any
valid DSN: ``Settings`` requires it, though these tests never touch Postgres.
Assertions check shape and non-None only: no real value is printed or asserted.
"""

import os
from datetime import date, timedelta

import pytest

from poseidon.core.data.specs import FrameQuerySpec, MetricQuerySpec, PeriodWindow

pytestmark = [
    pytest.mark.snowflake_live,
    pytest.mark.skipif(
        os.environ.get("POSEIDON_SNOWFLAKE_LIVE") != "1",
        reason="live Snowflake test: set POSEIDON_SNOWFLAKE_LIVE=1 (signs in)",
    ),
]

ENTITY = "MARINE_SALES_PLANNING_V"


@pytest.fixture(scope="module")
def client():
    # Built directly, not through the factory: the suite-wide autouse fixture
    # empties the factory cache around every test, which would close a cached
    # client between tests and sign in again each time.
    from poseidon.core.config import Settings
    from poseidon.core.data.snowflake_client import SnowflakeDataClient

    settings = Settings()
    assert settings.data_backend == "snowflake", (
        "set DATA_BACKEND=snowflake (e.g. in backend/.env) before running the live tests"
    )
    built = SnowflakeDataClient(settings)
    yield built
    built.close()


def _last_complete_month() -> PeriodWindow:
    # From today, not from the entity's period end: a planning view can run into the future.
    first_of_this_month = date.today().replace(day=1)
    start = (first_of_this_month - timedelta(days=1)).replace(day=1)
    return PeriodWindow(start, first_of_this_month)


def test_available_periods_returns_a_range(client):
    periods = client.available_periods(ENTITY)
    assert isinstance(periods.start, date)
    assert isinstance(periods.end, date)
    assert periods.start <= periods.end


def test_last_complete_month_has_volume_and_gp(client):
    window = _last_complete_month()
    result = client.run_metric_query(
        MetricQuerySpec(entity=ENTITY, metrics=("VOLUME", "GP"), period=window)
    )
    assert result.values["VOLUME"] is not None
    assert result.values["GP"] is not None


def test_dimension_search_finds_a_singapore_port(client):
    values = client.list_dimension_values(ENTITY, "LOC_NM", search="SING")
    assert any("SINGAPORE" in value.upper() for value in values)


def test_month_bucket_frame_returns_iso_keys(client):
    window = _last_complete_month()
    result = client.run_frame_query(
        FrameQuerySpec(
            entity=ENTITY, metrics=("VOLUME",), period=window, group_by=("MONTH",)
        )
    )
    assert result.rows
    for row in result.rows:
        assert date.fromisoformat(row.keys[0]).day == 1


def test_snapshot_round_trip_runs_without_drift(client):
    with client.snapshot() as snap:
        periods = snap.available_periods(ENTITY)
        assert periods.end is not None
        window = _last_complete_month()
        snap.run_metric_query(
            MetricQuerySpec(entity=ENTITY, metrics=("VOLUME",), period=window)
        )
