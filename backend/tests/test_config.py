import pytest
from pydantic import ValidationError

REQUIRED = {
    "DATABASE_URL": "postgresql+psycopg://x:x@localhost:5432/poseidon",
}


def make_settings(monkeypatch, **overrides):
    from poseidon.core.config import Settings

    # Hermetic: clear EVERY Settings env var (derived, so the list can't drift)
    for key in (name.upper() for name in Settings.model_fields):
        monkeypatch.delenv(key, raising=False)
    env = {**REQUIRED, **overrides}
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    return Settings(_env_file=None)


def test_defaults_are_local_and_stub(monkeypatch):
    s = make_settings(monkeypatch)
    assert s.deploy_mode == "local"
    assert s.identity_mode == "disabled"
    assert s.llm_mode == "stub"
    assert s.data_backend == "synthetic"
    assert s.memory_max_chars == 8000
    assert s.chat_mode == "mock"
    assert s.database_app_role == "poseidon_app"


def test_database_app_role_accepts_none(monkeypatch):
    """A deploy whose DSN already authenticates as a non-privileged role
    (doc 05 section 4's expected shape) opts out of the SET LOCAL ROLE
    rls_transaction would otherwise issue -- see core/db.py and
    Settings.database_app_role's own comment."""
    s = make_settings(monkeypatch, DATABASE_APP_ROLE="")
    assert s.database_app_role is None


def test_chat_mode_live_is_accepted(monkeypatch):
    s = make_settings(monkeypatch, CHAT_MODE="live")
    assert s.chat_mode == "live"


def test_chat_mode_malformed_crashes(monkeypatch):
    with pytest.raises(ValidationError):
        make_settings(monkeypatch, CHAT_MODE="turbo")


def test_missing_database_url_crashes(monkeypatch):
    with pytest.raises(ValidationError):
        make_settings(monkeypatch, DATABASE_URL="")  # empty string is malformed


def test_malformed_enum_crashes(monkeypatch):
    with pytest.raises(ValidationError):
        make_settings(monkeypatch, DEPLOY_MODE="cloud")


def test_auth0_mode_requires_auth0_fields(monkeypatch):
    with pytest.raises(ValidationError) as err:
        make_settings(monkeypatch, IDENTITY_MODE="auth0")
    assert "auth0_domain" in str(err.value)


def test_auth0_mode_valid_when_fields_present(monkeypatch):
    s = make_settings(
        monkeypatch,
        IDENTITY_MODE="auth0",
        AUTH0_DOMAIN="dev.us.auth0.com",
        AUTH0_AUDIENCE="https://poseidon/api",
        AUTH0_CLIENT_ID="abc123",
    )
    assert s.identity_mode == "auth0"


def test_anthropic_live_requires_a_key(monkeypatch):
    with pytest.raises(ValueError, match="requires anthropic_api_key"):
        make_settings(monkeypatch, LLM_PROFILE="anthropic", LLM_MODE="live")


def test_anthropic_stub_mode_needs_no_key(monkeypatch):
    s = make_settings(monkeypatch, LLM_PROFILE="anthropic", LLM_MODE="stub")
    assert s.llm_profile == "anthropic"


def test_cortex_account_url_prefers_the_explicit_url_then_the_spcs_host(monkeypatch):
    assert make_settings(monkeypatch).cortex_account_url is None
    host = make_settings(monkeypatch, SNOWFLAKE_HOST="x.snowflakecomputing.com")
    assert host.cortex_account_url == "https://x.snowflakecomputing.com"
    both = make_settings(monkeypatch, SNOWFLAKE_HOST="x", SNOWFLAKE_ACCOUNT_URL="https://y")
    assert both.cortex_account_url == "https://y"


def test_a_leftover_s3_bucket_variable_is_ignored(monkeypatch):
    """A stale ``S3_BUCKET`` in a dotenv or shell is tolerated (``extra="ignore"``)
    and surfaces nowhere on ``Settings``."""
    s = make_settings(monkeypatch, S3_BUCKET="poseidon-artifacts")
    assert not hasattr(s, "s3_bucket")


def test_database_url_is_the_only_required_setting(monkeypatch):
    from poseidon.core.config import Settings

    for key in (name.upper() for name in Settings.model_fields):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://x:x@localhost:5432/poseidon")
    Settings(_env_file=None)


def test_snowflake_backend_requires_account_warehouse_user(monkeypatch):
    with pytest.raises(
        ValueError,
        match=(
            r"data_backend=snowflake requires "
            r"SNOWFLAKE_ACCOUNT, SNOWFLAKE_WAREHOUSE, SNOWFLAKE_USER"
        ),
    ):
        make_settings(monkeypatch, DATA_BACKEND="snowflake")


def test_snowflake_oauth_does_not_require_user(monkeypatch):
    s = make_settings(
        monkeypatch,
        DATA_BACKEND="snowflake",
        SNOWFLAKE_ACCOUNT="xy12345",
        SNOWFLAKE_WAREHOUSE="WH",
        SNOWFLAKE_AUTHENTICATOR="oauth",
    )
    assert s.data_backend == "snowflake"
    assert s.snowflake_user is None


def test_snowflake_token_is_secret(monkeypatch):
    s = make_settings(
        monkeypatch,
        SNOWFLAKE_TOKEN="test-token-not-real",
    )
    assert s.snowflake_token is not None
    assert s.snowflake_token.get_secret_value() == "test-token-not-real"
    assert "test-token-not-real" not in repr(s)


def test_synthetic_backend_ignores_snowflake_fields(monkeypatch):
    s = make_settings(monkeypatch, DATA_BACKEND="synthetic")
    assert s.data_backend == "synthetic"
    assert s.snowflake_account is None
