"""The one place a DataClient is constructed from settings (spec section 9).

`api/dev_runner.py` guarded `data_backend != "synthetic"` with a structured
501; `api/internal.py` and `api/app.py` did not, and once `alembic upgrade
head` (now `drizzle-kit migrate` plus the seed's schema step) has created the
EMPTY `synthetic` schema, a Snowflake-configured deploy dispatching a data
skill answers zero rows confidently. Raising here makes every construction
site inherit the guard.
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING

from poseidon.core.data.snowflake_client import SnowflakeDataClient
from poseidon.core.data.synthetic_client import SyntheticDataClient

if TYPE_CHECKING:
    from poseidon.core.config import Settings
    from poseidon.core.data.client import DataClient


class DataBackendUnavailable(RuntimeError):
    def __init__(self, backend: str) -> None:
        self.backend = backend
        super().__init__(
            f"data_backend={backend!r} has no adapter; supported: synthetic, snowflake"
        )


# One Snowflake client per process and connection identity (spec 6.5): browser
# SSO opens a sign-in tab per connection, so every request must share one.
# api/internal.py builds per request from a thread pool, hence the lock.
_snowflake_clients: dict[tuple, SnowflakeDataClient] = {}
_snowflake_lock = threading.Lock()


def reset_data_client_cache() -> None:
    """Close and forget every cached Snowflake client (tests, shutdown)."""
    with _snowflake_lock:
        clients = list(_snowflake_clients.values())
        _snowflake_clients.clear()
    for client in clients:
        client.close()


def _snowflake_client(settings: Settings) -> SnowflakeDataClient:
    key = (
        settings.snowflake_account,
        settings.snowflake_host,
        settings.snowflake_user,
        settings.snowflake_role,
        settings.snowflake_warehouse,
        settings.snowflake_authenticator,
        settings.snowflake_token_file,
    )
    with _snowflake_lock:
        client = _snowflake_clients.get(key)
        if client is None:
            client = _snowflake_clients[key] = SnowflakeDataClient(settings)
        return client


def build_data_client(settings: Settings) -> DataClient:
    if settings.data_backend == "synthetic":
        return SyntheticDataClient(settings.database_url)
    if settings.data_backend == "snowflake":
        return _snowflake_client(settings)
    raise DataBackendUnavailable(settings.data_backend)
