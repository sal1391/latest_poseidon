"""Phase 16 Task 3: every data client is built through one factory, so a
backend with no adapter raises loudly at construction instead of querying an
empty `synthetic` schema and answering zero rows with confidence (Phase 15
final review, R24 follow-up). Snowflake PR 1: the factory now also builds and
caches the one Snowflake client per process (spec 6.5)."""

import pytest

from poseidon.core.config import Settings
from poseidon.core.data.factory import (
    DataBackendUnavailable,
    build_data_client,
    reset_data_client_cache,
)
from poseidon.core.data.snowflake_client import SnowflakeDataClient
from poseidon.core.data.synthetic_client import SyntheticDataClient

_DSN = "postgresql+psycopg://nobody:nope@127.0.0.1:1/void"


def _settings(**overrides) -> Settings:
    base = dict(_env_file=None, database_url=_DSN)
    base.update(overrides)
    return Settings(**base)


def _sf(**overrides) -> Settings:
    base = dict(
        data_backend="snowflake",
        snowflake_account="test-account",
        snowflake_warehouse="TEST_WH",
        snowflake_user="test-user",
        snowflake_role=None,
        snowflake_host=None,
        snowflake_authenticator="externalbrowser",
        snowflake_token_file=None,
    )
    base.update(overrides)
    return _settings(**base)


@pytest.fixture(autouse=True)
def _fresh_cache():
    reset_data_client_cache()
    yield
    reset_data_client_cache()


@pytest.fixture()
def connect_calls(monkeypatch):
    calls: list[dict] = []

    def fake_connect(**kwargs):
        calls.append(kwargs)
        raise AssertionError("building a client must never connect")

    monkeypatch.setattr("poseidon.core.data.snowflake_client._default_connect", fake_connect)
    return calls


def test_synthetic_backend_builds_the_synthetic_client():
    client = build_data_client(_settings(data_backend="synthetic"))
    assert isinstance(client, SyntheticDataClient)


def test_snowflake_backend_builds_the_snowflake_client(connect_calls):
    client = build_data_client(_sf())
    assert isinstance(client, SnowflakeDataClient)
    assert connect_calls == []


def test_factory_returns_the_same_snowflake_client(connect_calls):
    first = build_data_client(_sf())
    second = build_data_client(_sf())
    assert first is second
    assert connect_calls == []


@pytest.mark.parametrize(
    "change",
    [
        {"snowflake_account": "other-account"},
        {"snowflake_user": "other-user"},
        {"snowflake_role": "OTHER_ROLE"},
        {"snowflake_warehouse": "OTHER_WH"},
        {"snowflake_host": "example.invalid"},
        {"snowflake_token_file": "/tmp/other-token"},
        {"snowflake_authenticator": "programmatic_access_token"},
    ],
)
def test_factory_new_client_when_connection_fields_change(connect_calls, change):
    assert build_data_client(_sf()) is not build_data_client(_sf(**change))


def test_reset_drops_the_cached_client(connect_calls):
    first = build_data_client(_sf())
    reset_data_client_cache()
    assert build_data_client(_sf()) is not first


def test_unknown_backend_raises_with_the_supported_list():
    settings = Settings.model_construct(data_backend="other")
    with pytest.raises(DataBackendUnavailable) as excinfo:
        build_data_client(settings)
    assert excinfo.value.backend == "other"
    assert str(excinfo.value) == (
        "data_backend='other' has no adapter; supported: synthetic, snowflake"
    )
