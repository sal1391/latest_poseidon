# poseidon-backend

FastAPI backend for Poseidon.

## Layout mapping

Architecture docs (`docs/architecture/`) reference backend paths relative to
`backend/` without the package prefix. Map them onto this repo by inserting
the `poseidon` package name, e.g. doc path `backend/api/` = `backend/poseidon/api/`.

## Configuration scope

`Settings` (`poseidon/core/config.py`) implements the Phase-0 subset of the
environment contract in `docs/architecture/07-infrastructure.md` §6 — the
variables Phase 0/1 actually reads, plus `DATA_BACKEND` and the `SNOWFLAKE_*`
values that configure the Snowflake data client (doc 04 §3). The rest arrive with the phases that own
them: `LLM_PROVIDER_<ROLE>`/`LLM_MODEL_<ROLE>` with per-role model routing (Phase 13),
and `MEMORY_IDLE_MINUTES`/`MEMORY_MAX_ATTEMPTS`, `RETENTION_*`, `BACKUP_*` with
the deploy phases. `extra="ignore"` means setting one early is harmless; it just
has no effect until its phase lands.

`Settings` reads `backend/.env` by default. Set `POSEIDON_ENV_FILE` to point at
a different dotenv, or to `""` to read none — Docker Compose does the latter so
a host `.env` cannot shadow the container's environment.

## Install

From `backend/`:

```bash
pip install -e ".[dev]"
```

## Run

```bash
python -m uvicorn poseidon.api.app:create_app --factory --reload --port 8000
```

## Run against Snowflake (host, not compose)

Compose stays synthetic. To run the backend on the host against real Snowflake, set these in
the shell (or `backend/.env`), then start uvicorn as above:

```powershell
$env:DATA_BACKEND = "snowflake"
$env:SNOWFLAKE_ACCOUNT = "wfs.us-east-1"
$env:SNOWFLAKE_WAREHOUSE = "MCA_WH"
$env:SNOWFLAKE_ROLE = "CDP_SF_MCA_SANDBOX"
$env:SNOWFLAKE_USER = "<your Snowflake login>"
```

- `SNOWFLAKE_AUTHENTICATOR`: `externalbrowser` (default; one browser sign-in per process),
  `programmatic_access_token` or `oauth`.
- `SNOWFLAKE_TOKEN` or `SNOWFLAKE_TOKEN_FILE`: the token for the last two. A token file is read on
  every connect; a file that is set but unreadable is an error naming the path. With `oauth` and
  neither set, `/snowflake/session/token` is read (SPCS).
- `SNOWFLAKE_STATEMENT_TIMEOUT_SECONDS`: per-statement limit (default 120).
- `SNOWFLAKE_HOST`: only for SPCS.
- `DATA_BACKEND=snowflake` requires account, warehouse and (unless `oauth`) user.

Only the Next.js product path uses Snowflake; the legacy Vite chat path stays synthetic-only.

The live tests are opt-in and sign in through a browser (the Windows default browser) unless a
token is set. If no dotenv is read (`POSEIDON_ENV_FILE=`), also set `DATABASE_URL` to any valid DSN:
`Settings()` requires it, though these tests never touch Postgres. Never run them bare:

```powershell
$env:POSEIDON_SNOWFLAKE_LIVE = "1"
.venv/Scripts/python.exe -B -m pytest -p no:cacheprovider -m snowflake_live tests/test_snowflake_client_live.py
```

## Test

```bash
python -m pytest
```
