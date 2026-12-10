# Snowflake data client (PR 1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `DATA_BACKEND=snowflake` answers every data skill from the real
`SANDBOX.MCA.MARINE_SALES_PLANNING_V` through a new `SnowflakeDataClient`, running exactly the
SQL `query_builder` renders on the `"snowflake"` dialect.

**Architecture:** The dialect-free row shaping moves out of `synthetic_client.py` into
`core/data/_shaping.py`, so both adapters share it. `SnowflakeDataClient` holds one lazily opened
connector connection, with a lock per statement, a SELECT/WITH guard, and reconnect-once. On
Snowflake, `snapshot()` detects drift with a builder-only fingerprint, and the monthly report
retries once. The factory caches one Snowflake client per process.

**Tech Stack:** Python 3.14, `snowflake-connector-python>=5.3,<6` (new), pydantic-settings, pytest.

**Spec:** `docs/superpowers/specs/2026-12-10-snowflake-data-client-design.md` (§6.1–6.5, §6.7).

**Model split:**

| Tasks | Implementer | Why |
|---|---|---|
| 1, 4, 5 | Sonnet | routine |
| 2 | Haiku | the plan carries the code |
| 3 | Opus | connection lifecycle and reconnect need judgment |

- Review: Fable reviews each diff; Opus does the final whole-branch review.
- Task 6 is run by Fable with Carlos at the keyboard, because browser SSO needs him to sign in.

## Global Constraints

- Branch `feature/snowflake-data-client`, created with `git checkout -b feature/snowflake-data-client main`.
  - Before every commit, run `git rev-parse --abbrev-ref HEAD` and confirm it prints that name.
  - After every commit, run `git log --oneline main..HEAD` and confirm it shows only this plan's commits.
  - On any surprise, stop and report. Do not improvise.
- Commit by writing the message to a scratch file and running `git commit -F <file>`. End every
  message with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Never `--no-verify`.
- Always `backend/.venv/Scripts/python.exe`, never a bare `python`.
  - Never pipe pytest: redirect to a file, then read the file.
  - Never `ruff format`.
  - Never a bare `-m router_live`, and never a bare `-m snowflake_live`.
- Offline suite command (from CLAUDE.md, and from Task 5 on with `and not snowflake_live` added):
  `cd backend && env -u PERPLEXITY_API_KEY .venv/Scripts/python.exe -B -m pytest -p no:cacheprovider -m 'not pg and not pdf and not router_live and not research_live' > <file> 2>&1`.
- No Snowflake credential, token, account secret or real metric value goes in the repo, a log
  line, an error text, a span attribute or test output. Test tokens are the literal
  `"test-token-not-real"`.
- Frozen: `ontology/ontology.yml`, `core/data/query_builder.py`, `core/data/specs.py`,
  `contracts/turns/`, the SSE envelope, the part contract, Alembic 0001–0010. If a task seems to
  need one changed, stop and report.
- TDD: show each new test failing first, and say why that failure is the right one. For every
  guard, prove it by reverting the guarding line, showing the named test fail, then restoring it.
- When parallel agents share the tree, do not run builds or suites; run only your own test file.
- Install with `uv pip install --python backend/.venv/Scripts/python.exe -e "backend[dev]"`.
  The venv has no pip.

## Review Focus

1. A chat turn after a long idle (the session expired): it should reconnect once and answer,
   not fail. Pinned in Task 3, `test_reconnects_once_on_expired_session`.
2. Many chat turns in one process on SSO: one connection and one browser sign-in, not one per
   turn. Pinned in Task 4, `test_factory_returns_the_same_snowflake_client`.
3. An SPCS token file rewritten between two connects: the second connect uses the new token.
   Pinned in Task 3, `test_token_file_read_fresh_on_each_connect`.
4. A Snowflake error whose text echoes connection parameters: the raised error must not
   contain the token. Pinned in Task 3, `test_token_never_in_error_text_or_logs`.
5. A Win Rate group under 5 inquiries on real data: the HAVING drops it, and the result must be
   `None`, not `0.0` and not a crash. Pinned in Task 1, `test_snowflake_dialect_metric_no_row_is_all_none`.

---

### Task 1: Shared row shaping with an explicit dialect

**Files:**
- Create: `backend/poseidon/core/data/_shaping.py`
- Modify: `backend/poseidon/core/data/synthetic_client.py` (remove the moved helpers; keep
  `normalize_dsn`, `DEFAULT_CONNECT_TIMEOUT_SECONDS` and the re-exported `DIMENSION_VALUE_LIMIT`)
- Test: `backend/tests/test_shaping.py`

**Interfaces:**
- Produces, in `_shaping.py`:
  - `DIMENSION_VALUE_LIMIT = 200`;
  - `Fetch = Callable[[str, Sequence, int | None], list[tuple]]`;
  - `list_dimension_values(fetch, dialect, entity, column, search, scope_value) -> list[str]`;
  - `available_periods(fetch, dialect, entity, scope_value) -> PeriodRange`;
  - `list_months(fetch, dialect, entity, filters, scope_value) -> list[date]`;
  - `run_metric_query(fetch, dialect, spec) -> MetricResult`;
  - `run_breakdown_query(fetch, dialect, spec) -> BreakdownResult`;
  - `run_frame_query(fetch, dialect, spec) -> FrameResult`.

  The bodies are today's `_list_dimension_values` and siblings, with the `DIALECT` constant
  replaced by the `dialect` parameter, plus the private result builders (`_as_float`,
  `_as_date`, `_metric_result`, …) moved unchanged.
- `SyntheticDataClient` and `_SnapshotClient` call them with `"postgres"`. Their public
  behaviour is unchanged.

- [ ] **Step 1: Write the failing tests** in `test_shaping.py`, with a recording `fetch` that
  stores `(sql, params, limit)` and returns scripted rows.
  - `test_snowflake_dialect_sql_is_the_builders`: for each of the six functions, the recorded
    `(sql, params)` equals `qb.build_*(…, "snowflake")` for the same inputs. Inputs:
    - entity `MARINE_SALES_PLANNING_V`, period `PeriodWindow(date(2026,4,1), date(2026,5,1))`,
      filters `{"LOC_NM": ("SINGAPORE",)}`;
    - breakdown on `LOC_NM` by `GP`, top 5;
    - a frame on `("MONTH", "LOC_NM")` with `("VOLUME", "GP")`.
  - `test_snowflake_dialect_decimal_becomes_float`: scripted
    `[(Decimal("12.50"), Decimal("3"))]` for metrics `("VOLUME", "NUM_WON")` gives
    `{"VOLUME": 12.5, "NUM_WON": 3.0}`, both of type `float`.
  - `test_snowflake_dialect_metric_no_row_is_all_none`: scripted `[]` for
    `("WIN_RATE", "GP")` gives both values `None`.
  - `test_dimension_values_fetch_uses_limit`: the recorded `limit == 200`.

- [ ] **Step 2: Run**
  `backend/.venv/Scripts/python.exe -B -m pytest -p no:cacheprovider backend/tests/test_shaping.py > <file> 2>&1`.
  Expected: an ImportError on `poseidon.core.data._shaping`.
- [ ] **Step 3: Create `_shaping.py`** and repoint both synthetic classes.
- [ ] **Step 4: Run `test_shaping.py`, `test_synthetic_client_snapshot.py` and
  `test_query_builder*.py`.** Expected: all pass.
- [ ] **Step 5: Run the pg suite** (CLAUDE.md command; serial; database prepared per CLAUDE.md
  with the 5434 override, `npx drizzle-kit migrate`, `seed_synthetic`). Expected: `368 passed`.
- [ ] **Step 6: Commit** `refactor(data): share row shaping across adapters with an explicit dialect`.

### Task 2: Settings, dependency, marker

**Files:**
- Modify: `backend/poseidon/core/config.py`, `backend/pyproject.toml`
- Test: `backend/tests/test_config.py`

**Interfaces:**
- Produces new `Settings` fields:

  ```python
  snowflake_account: str | None = None
  snowflake_user: str | None = None
  snowflake_role: str | None = None
  snowflake_warehouse: str | None = None
  snowflake_authenticator: Literal["externalbrowser", "programmatic_access_token", "oauth"] = "externalbrowser"
  snowflake_token: SecretStr | None = None
  snowflake_token_file: Path | None = None
  snowflake_statement_timeout_seconds: int = 120
  ```

  `snowflake_host` already exists. Comment block style matches the neighbouring Phase 17 PR C
  block.
- Validator `snowflake_data_backend_requires_connection` (a `model_validator(mode="after")`):

  ```python
  if self.data_backend == "snowflake":
      missing = [n for n, v in (("SNOWFLAKE_ACCOUNT", self.snowflake_account),
                                ("SNOWFLAKE_WAREHOUSE", self.snowflake_warehouse)) if not v]
      if self.snowflake_authenticator != "oauth" and not self.snowflake_user:
          missing.append("SNOWFLAKE_USER")
      if missing:
          raise ValueError("data_backend=snowflake requires " + ", ".join(missing))
  ```

- `pyproject.toml`:
  - add `"snowflake-connector-python>=5.3,<6"` to `dependencies`, with a one-line comment
    `# Phase 19 data client (D87): DATA_BACKEND=snowflake`;
  - add the marker `"snowflake_live: live Snowflake data tests; need POSEIDON_SNOWFLAKE_LIVE=1 and a sign-in"`.

- [ ] **Step 1: Write the failing tests:**
  - `test_snowflake_backend_requires_account_warehouse_user` asserts the exact message
    `data_backend=snowflake requires SNOWFLAKE_ACCOUNT, SNOWFLAKE_WAREHOUSE, SNOWFLAKE_USER`;
  - `test_snowflake_oauth_does_not_require_user`;
  - `test_snowflake_token_is_secret`: `"test-token-not-real" not in repr(settings)`;
  - `test_synthetic_backend_ignores_snowflake_fields`.
- [ ] **Step 2: Run `test_config.py`.** Expected: FAIL. The fields don't exist yet, so `Settings`
  rejects them or no ValueError is raised.
- [ ] **Step 3: Implement** the code above.
- [ ] **Step 4: Install and import-check.** Run
  `uv pip install --python backend/.venv/Scripts/python.exe -e "backend[dev]"`, then
  `backend/.venv/Scripts/python.exe -c "import snowflake.connector as c; print(c.__version__)"`.
  Expected: a 5.x version. Record the resolved connector version in the commit message.
- [ ] **Step 5: Run `test_config.py`, then the offline suite.** Expected: pass. The figure is
  2511 plus the new tests.
- [ ] **Step 6: Revert proof.** Delete the `SNOWFLAKE_USER` append, show
  `test_snowflake_backend_requires_account_warehouse_user` fail, then restore it.
- [ ] **Step 7: Commit** `feat(config): Snowflake data connection settings and connector dependency`.

### Task 3: `SnowflakeDataClient`

**Files:**
- Create: `backend/poseidon/core/data/snowflake_client.py`
- Modify: `backend/poseidon/core/data/client.py` (add `SnowflakeDataError` and `SnapshotDrift`
  next to the dataclasses; the Protocol is unchanged)
- Test: `backend/tests/test_snowflake_client.py`

**Interfaces:**
- Consumes: Task 1's `_shaping` functions, Task 2's settings fields.
- Produces:
  - `class SnowflakeDataError(RuntimeError)` with `errno: int | None`.
  - `class SnapshotDrift(RuntimeError)`, defined here and raised in Task 4.
  - `class SnowflakeDataClient`:
    - `__init__(self, settings: Settings, connect: Callable[..., Any] | None = None)`.
      `connect` defaults to the module function `_default_connect(**kwargs)`, which lazily
      imports `snowflake.connector` and calls `connect`. Task 4's tests monkeypatch that name.
    - The seven `DataClient` methods.
    - `close(self) -> None`.
  - `def connect_kwargs(settings: Settings) -> dict[str, Any]`, a module function so it can be
    tested on its own.
  - `def assert_read_only(sql: str) -> None`, which raises `SnowflakeDataError`.
- Behaviour (spec §6.1, §6.2):
  - One connection, opened on the first statement, under a `threading.Lock` held per statement.
  - `cursor.execute(sql, params or None)`, then `fetchmany(limit)` or `fetchall()`.
  - Every statement is wrapped in `span("db:query")` and passes `assert_read_only` first. The
    forbidden keyword list is copied from `wfs_core/snowflake_client.py`, comments are
    stripped, and the statement must start with SELECT or WITH.
  - On a connector error whose `errno` is in `_SESSION_EXPIRED` (a frozenset taken from the
    installed connector's source and docs, cited in the docstring), close, reconnect once and
    retry the statement once. Any other error, or a second failure, raises `SnowflakeDataError`
    with the Snowflake errno and message. The message is built from `exc.errno` and `exc.msg`
    only, and any occurrence of the resolved token is replaced by `***`.
  - `connect_kwargs`:
    - always `account`, `warehouse`, `role` (if set), `login_timeout=30`,
      `client_session_keep_alive=True`, and
      `session_parameters={"QUERY_TAG": "poseidon", "STATEMENT_TIMEOUT_IN_SECONDS": <setting>}`;
    - `host` when `snowflake_host` is set;
    - for `externalbrowser`: `user` and `authenticator="externalbrowser"`;
    - for `programmatic_access_token` and `oauth`: `token=<resolved>` and the authenticator
      string that the installed connector source accepts for each. Confirm it in
      `snowflake/connector/auth/` of the installed package, cite the file in the docstring,
      and stop and report if PAT is not supported.
  - Token resolution happens on **every connect** and is never cached:
    1. `snowflake_token.get_secret_value()`;
    2. else the stripped contents of `snowflake_token_file`;
    3. else, for `oauth`, `/snowflake/session/token`;
    4. else raise `SnowflakeDataError("snowflake data client has no token: set SNOWFLAKE_TOKEN or SNOWFLAKE_TOKEN_FILE, or run inside SPCS")`.
  - `snapshot()` in this task yields `self`. Task 4 replaces it.

- [ ] **Step 1: Write the failing tests** with a fake `connect` that records kwargs and returns a
  fake connection, whose cursor records `(sql, params)` and returns scripted rows:
  - `test_runs_builder_sql_verbatim_for_each_call`: the seven methods. The recorded SQL and
    params equal `qb.build_*(…, "snowflake")`.
  - `test_connects_once_across_calls`: three calls, one `connect` invocation.
  - `test_connect_kwargs_externalbrowser`: exact dict equality for account `"wfs.us-east-1"`,
    user `"someone@example.com"`, warehouse `"MCA_WH"`, role `"CDP_SF_MCA_SANDBOX"`.
  - `test_connect_kwargs_pat_and_oauth`: the token is present, `host` is passed through, and
    `user` is absent for oauth.
  - `test_token_file_read_fresh_on_each_connect`: write `tmp_path/"t"`, connect, rewrite the
    file, force a reconnect; the second kwargs carry the new token.
  - `test_missing_token_message`: the exact text above.
  - `test_read_only_guard`: three statements rejected (`DELETE FROM x`,
    `SELECT 1; DROP TABLE x`, `/* hi */ UPDATE x SET a=1`) and two accepted (`SELECT 1`,
    `WITH a AS (SELECT 1) SELECT * FROM a`).
  - `test_reconnects_once_on_expired_session`: the first execute raises a fake connector error
    with an expired errno; the result is still returned, and `connect` was called twice.
  - `test_second_failure_raises_snowflake_data_error`.
  - `test_token_never_in_error_text_or_logs`: the fake error message embeds
    `"test-token-not-real"`. The raised text and every `caplog` record lack it.
  - `test_module_import_does_not_import_connector`: in a subprocess,
    `import poseidon.core.data.snowflake_client` leaves `"snowflake.connector"` out of
    `sys.modules`.
- [ ] **Step 2: Run `test_snowflake_client.py`.** Expected: an ImportError on the module.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** Expected: all pass.
- [ ] **Step 5: Revert proofs, one at a time, restoring after each:**
  - remove the guard call: `test_read_only_guard` fails;
  - cache the token: `test_token_file_read_fresh_on_each_connect` fails;
  - drop the `***` scrub: `test_token_never_in_error_text_or_logs` fails;
  - remove the retry: `test_reconnects_once_on_expired_session` fails.
- [ ] **Step 6: Commit** `feat(data): SnowflakeDataClient over the certified builder SQL`.

### Task 4: Snapshot drift, report retry, factory wiring

**Files:**
- Modify:
  - `backend/poseidon/core/data/snowflake_client.py` (`snapshot`);
  - `backend/poseidon/core/data/factory.py`;
  - `backend/poseidon/api/dev_runner.py` (501 text only: drop the phase name);
  - `backend/poseidon/tasks/reporting/skills/monthly_performance/skill.py`.
- Test:
  - `backend/tests/test_snowflake_client.py` (append);
  - `backend/tests/test_data_factory.py`;
  - `backend/tests/test_dev_runner.py`;
  - `backend/poseidon/tasks/reporting/skills/monthly_performance/tests/test_skill.py`.

**Interfaces:**
- Consumes: Task 3's `SnapshotDrift` and `SnowflakeDataClient`.
- Produces:
  - `SnowflakeDataClient.snapshot()`. It yields a recording wrapper over the same client. The
    first call naming an entity in `FINGERPRINTS = {"MARINE_SALES_PLANNING_V": ("VOLUME", "GP", "NUM_WON", "NUM_INQUIRIES")}`
    takes `fingerprint(entity) = (available_periods(entity), run_metric_query over
    [start, end + 1 day) of those metrics, no filters)`. After the block, it recomputes each
    one; a difference raises `SnapshotDrift(f"{entity} changed during the snapshot")`. An empty
    entity (start `None`) fingerprints as the `PeriodRange` alone.
  - `factory.build_data_client(settings)`:
    - `"snowflake"`: returns the cached client for
      `(account, host, user, role, warehouse, authenticator, token_file)`, building it on a miss;
    - `"synthetic"`: unchanged.
  - `factory.reset_data_client_cache() -> None`.
  - `DataBackendUnavailable`'s message:
    `f"data_backend={backend!r} has no adapter; supported: synthetic, snowflake"`.
  - In `monthly_performance/skill.py`, step 4 (the `with ctx.data.snapshot()` block through
    the end of the queries it holds) moves into `_gather_in_snapshot(...)`, which returns the
    gathered values or a `SkillResult` failure. The caller:

    ```python
    for attempt in (1, 2):
        try:
            gathered = _gather_in_snapshot(...)
            break
        except SnapshotDrift:
            if attempt == 2:
                return _fail(503, "data changed during the report", DRIFT_DETAIL)
    ```

    `DRIFT_DETAIL = "The data changed while the report was being built. Try again in a minute."`
    is Carlos's call (spec §9); use this text unless the review changes it.

- [ ] **Step 1: Write the failing tests:**
  - `test_snapshot_raises_drift_when_fingerprint_changes`: the fake returns different VOLUME
    on the second fingerprint.
  - `test_snapshot_no_drift_when_unchanged`.
  - `test_snapshot_fingerprints_only_touched_entities`: no fingerprint SQL when the block makes
    no call.
  - In `test_skill.py`, `test_report_retries_once_on_snapshot_drift`: a `FakeDataClient`
    subclass whose `snapshot()` raises `SnapshotDrift` on exit the first time. The result is
    ok, and `snapshot` was entered twice.
  - `test_report_fails_503_after_second_drift`: the status, the title and `DRIFT_DETAIL`.
  - `test_factory_returns_the_same_snowflake_client`: two `build_data_client` calls with equal
    settings return the same object, and `connect` is never called.
  - `test_factory_new_client_when_connection_fields_change`.
  - Replace `test_snowflake_backend_raises_before_any_client_exists` with
    `test_snowflake_backend_builds_the_snowflake_client`.
  - In `test_dev_runner.py`, rewrite
    `test_non_synthetic_data_backend_returns_200_with_a_structured_501` to assert that
    `data_backend="snowflake"` now dispatches to the injected client. Use
    `reset_data_client_cache` and a fake connect via monkeypatch of
    `poseidon.core.data.snowflake_client._default_connect`.
- [ ] **Step 2: Run the four test files.** Expected: FAIL for the reasons named.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the four files, then the offline suite.** Expected: pass.
- [ ] **Step 5: Revert proofs:**
  - drop the exit comparison: the drift test fails;
  - drop the retry loop: `test_report_retries_once_on_snapshot_drift` fails;
  - drop the cache: `test_factory_returns_the_same_snowflake_client` fails.
- [ ] **Step 6: Run the pg suite.** The report's pg test, `test_skill_pg.py`, must stay green.
  Expected: `368 passed`.
- [ ] **Step 7: Commit** `feat(data): D54 drift check on Snowflake, report retry, cached client`.

### Task 5: Live tests, docs, decision D87

**Files:**
- Create: `backend/tests/test_snowflake_client_live.py`
- Modify:
  - `CLAUDE.md` (the offline command gains `and not snowflake_live`; add a gotcha; Stack line);
  - `docs/architecture/04-data-ontology.md` §3 (the adapter table and the session paragraph:
    the connector, three authenticators, the per-statement lock, the drift fingerprint);
  - `docs/architecture/00-overview.md` (decision log row D87);
  - `backend/README.md` (the env vars and the host-run recipe from §6.7).

**Interfaces:** none new.

- Live file:
  - `pytestmark = [pytest.mark.snowflake_live, pytest.mark.skipif(os.environ.get("POSEIDON_SNOWFLAKE_LIVE") != "1", reason=...)]`.
  - It builds `Settings()` from the environment.
  - Five tests, as spec §6.5. The Singapore check asserts any value containing `"SINGAPORE"`.
  - Assertions are on shape and non-None only. Never print or assert real values.
- D87 row text: "`SnowflakeDataClient` (connector, `pyformat`, builder SQL verbatim):
  - sign-in is `externalbrowser` locally, or a token from `SNOWFLAKE_TOKEN`/`SNOWFLAKE_TOKEN_FILE`
    (a Snowflake secret's delivery shape), or the SPCS OAuth file;
  - one cached client per process, one connection, with a lock per statement;
  - D54 on Snowflake is a builder-only fingerprint plus one report retry;
  - the legacy `live_chat` path stays synthetic-only.

  Revises: D4 (adapter online)."
- CLAUDE.md gotcha: "`-m snowflake_live` is never bare and never runs unattended. It signs in
  through a browser unless a token is set. File-scope it:
  `POSEIDON_SNOWFLAKE_LIVE=1 ... -m snowflake_live tests/test_snowflake_client_live.py`."

- [ ] **Step 1: Write the live file.**
- [ ] **Step 2: Run the offline suite without the env var.** Expected: the live file shows 5
  skipped, under the old command too, and nothing signs in.
- [ ] **Step 3: Edit the four docs.**
- [ ] **Step 4: Run `ruff check .`.** Expected: clean.
- [ ] **Step 5: Commit** `docs+test: Snowflake live tests, D87, CLAUDE.md commands`.

### Task 6: Live walkthrough with Carlos (Fable runs it, Carlos signs in)

- [ ] **Step 1:** Set the session environment, values in the shell only:
  - `DATA_BACKEND=snowflake`;
  - `SNOWFLAKE_ACCOUNT=wfs.us-east-1`;
  - `SNOWFLAKE_USER=<Carlos's login, from connections.toml>`;
  - `SNOWFLAKE_WAREHOUSE=MCA_WH`;
  - `SNOWFLAKE_ROLE=CDP_SF_MCA_SANDBOX` (confirm with Carlos);
  - `POSEIDON_SNOWFLAKE_LIVE=1`.
- [ ] **Step 2:** Run
  `-m snowflake_live tests/test_snowflake_client_live.py`, output to a file. Carlos completes one
  browser sign-in. Expected: `5 passed`.
- [ ] **Step 3:** Start the backend on the host with the same environment. Run uvicorn on :8000
  with `CHAT_MODE=live` and `POSEIDON_INTERNAL_TOKEN=dev-internal-token`, and check that nothing
  else holds :8000 first. Reuse the web dev server on :3100 if it is running, otherwise start
  one per `web/README.md`.
- [ ] **Step 4:** In the browser, ask "What was our volume in Singapore last month?" Then ask for
  a monthly report for the last complete month. Expected:
  - the proof block reads `Backend: snowflake`;
  - one Snowsight query
    (`SELECT SUM(FIXED_TONS) FROM SANDBOX.MCA.MARINE_SALES_PLANNING_V WHERE LOC_NM ILIKE '%SINGAPORE%' AND LIFT_ETA_DATE >= '<m>' AND LIFT_ETA_DATE < '<m+1>'`)
    agrees with the chat number;
  - the report renders without a drift failure.
- [ ] **Step 5:** Full gate:
  - offline suite (new figure);
  - `ruff check`;
  - pg suite `368 passed` or more;
  - `tests/contracts` 9 passed and `git status --short contracts/` empty;
  - web `npm test` and `npx tsc --noEmit` unchanged, since no web code changes.

  Update the CLAUDE.md figures.
- [ ] **Step 6:** Write the PR description and the PR 2 handoff prompt. `gh pr create` only on
  Carlos's word.
