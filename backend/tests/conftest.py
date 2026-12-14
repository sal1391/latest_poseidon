"""Suite-wide fixtures."""

import pytest


@pytest.fixture(autouse=True)
def _fresh_data_client_cache():
    """Empty the per-process Snowflake client cache around every test.

    The factory caches one SnowflakeDataClient per connection identity. A client
    cached by one test still holds the real ``_default_connect``; a later test
    that reached the same identity would reuse it and could open a real browser
    sign-in. Resetting before and after makes every test start from an empty cache.
    """
    from poseidon.core.data.factory import reset_data_client_cache

    reset_data_client_cache()
    yield
    reset_data_client_cache()
