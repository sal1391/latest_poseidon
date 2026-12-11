# Snowflake data client and mom-comparison reconciliation: design

Date: 2026-12-10. Status: draft for Carlos's review. Phase 19's "Snowflake data client" row
(`2026-09-07-nextjs-migration-design.md` §10) and the legacy Phase 16 parity check
(`docs/architecture/08-build-phases.md`). Deployment (SPCS, Snowflake Postgres), sign-in and
row retention are later PRs.

## 1. Intent

Poseidon answers sales questions from a synthetic copy of the certified sales view. This work
puts the real `SANDBOX.MCA.MARINE_SALES_PLANNING_V` behind the same `DataClient` seam, so that
`DATA_BACKEND=snowflake` makes every data skill (metric_query, the monthly report, the brief)
answer from real data with no skill code changed. It also proves the numbers: a repeatable
differential check runs mom-comparison's own maths (the app the sales team trusts today, D51)
next to Poseidon on the same months and filters, and every certified sales metric has to match.

This is the first step of the road to a first deploy on real data (target late Feb 2027).

## 2. Goals, non-goals, anti-goals

Goals

- `SnowflakeDataClient` satisfying `DataClient` (all seven calls), executing exactly the SQL
  `query_builder` renders on the `"snowflake"` dialect, with bound parameters.
- Three ways to sign in, chosen by settings: browser SSO (local, used now), a token read from an
  environment variable or a file (how a Snowflake secret reaches an SPCS container, for the deploy
  PR), and the SPCS OAuth token file.
- `DATA_BACKEND=snowflake` works through the product path (`api/internal.py`, used by Next.js), `api/app.py` and `api/dev_runner.py`; the legacy Vite `live_chat` path stays synthetic-only.
- D54 honoured on Snowflake: a report run detects data that changed under it and retries once.
- A reconciliation script and runbook comparing the seven certified sales metrics with
  mom-comparison, and a signed-off result.
- Carlos can open the chat on his laptop, ask a question, and see real numbers.

Non-goals (this work)

- The GL entity (`W_MARINE_GL_SOURCE_AI`, `MONETARY_TOTAL`) in the reconciliation. The client
  serves it (the builder already handles it), but proving it is a later PR (Carlos, 2026-12-10).
- Creating the Snowflake secret, the SPCS service spec, the compute pool, Snowflake Postgres,
  production identity, retention.
- Report-level parity (top movers, new/lost, drivers) against mom-comparison. The seven metrics
  at total and per-group level are the scope; report-level parity can reuse the harness later.

Anti-goals (a failure even if it "works")

- Any SQL in the app that `query_builder` did not render. The reconciliation baseline's SQL lives
  only in the reconciliation script, is fixed text (never model-written) and is never imported
  by the app.
- Any change to `ontology/ontology.yml`, the metric formulas or `query_builder.py`.
- Credentials or tokens in the repo, in logs, in error text, in span attributes or in test output.
- Real business numbers (customer GP, margins) committed to git. The sign-off records counts and
  pass/fail, not values.
- The offline suite touching Snowflake, or a live Snowflake test running without an explicit
  opt-in.

## 3. Decided with Carlos (2026-12-10)

| Question | Decision |
|---|---|
| Local sign-in | Browser SSO (`externalbrowser`) now. Also build the token-from-env-var-or-file path, tested offline. Creating the Snowflake secret itself waits for the deploy PR. |
| Reconciliation baseline | Full mom-comparison run, approach A: run mom-comparison's own code, exported from Snowsight, beside Poseidon. |
| Metric scope | The seven sales-view metrics: VOLUME, GP, MARGIN, NUM_WON, NUM_INQUIRIES, NUM_LOST, WIN_RATE. |
| Match | Counts (WON, INQUIRIES, LOST) exactly equal; VOLUME and GP within 0.01; MARGIN and WIN_RATE within 0.0001; blank matches blank only (the rule for mom-comparison's zeros is in §6.4). |
| View names | `SANDBOX.MCA.MARINE_SALES_PLANNING_V` and `SANDBOX.MCA.W_MARINE_GL_SOURCE_AI`, matching `ontology.yml` `fqn`; Carlos's role can SELECT from both today. |
| SPCS compute pool, Snowflake Postgres | Neither has been created for Poseidon. |

## 4. What the investigation found

- **The builder is already Snowflake-ready.** `_table_name` returns the ontology `fqn`,
  `_date_expr` wraps VARCHAR dates in `TO_DATE`, and the breakdown drops `NULLS LAST` on
  Snowflake. Placeholders are `%s`, which is the Snowflake Python connector's default `pyformat`
  binding. The new client only connects, executes and shapes rows.
- **The shaping helpers are reusable but pinned to Postgres.** `synthetic_client.py`'s
  `_list_dimension_values` and siblings use a module constant `DIALECT = "postgres"`.
- **mom-comparison lives in Snowflake** as the Streamlit app `SANDBOX.MCA.MOM_COMPARISON`
  (owner `CDP_SF_MCA_SANDBOX`, warehouse `MCA_WH`). Its published version is only Snowflake's
  example template; the real code is in its `live` copy. The 24 code and doc files (no
  `secrets.toml`, no images, no lock file) were exported read-only to
  `C:\Users\CSalgado\github\mom_comparison_export` with the `WFS` SSO connection from
  `~/.snowflake/connections.toml` (`account = wfs.us-east-1`, `externalbrowser`).
- **mom-comparison's SQL is written by an LLM on every run** (`agent.py` `_build_sql_prompt`,
  turn 1). Only what follows is deterministic Python: `_compute_kpis`, `_compute_top_movers` and
  `_compute_new_lost` over the two returned frames. So "running mom-comparison" reproducibly
  means: render the SQL its prompt asks for as fixed text, then run its own `execute_query` guard
  and its own pandas maths. (§6.4)
- **mom-comparison has six metrics, not seven:** `VOLUME, GP, MARGIN, WON, INQUIRIES, LOST`.
  This is where the "six certified metrics" wording came from. It has no Win Rate.
- **mom-comparison says 0.0 where Poseidon says "no value".** `_compute_kpis` returns
  `margin = 0.0` when volume is 0; Poseidon returns `None` (NULLIF).
- **mom-comparison's period filter is `DATE_TRUNC('MONTH', LIFT_ETA_DATE) = 'YYYY-MM-01'`;
  Poseidon's is the half-open window `LIFT_ETA_DATE >= start AND < end`.** These are equal for a
  `DATE` column (`LIFT_ETA_DATE` is `DATE` in the ontology); the reconciliation is what proves it.
- **Snowflake has no REPEATABLE READ.** A multi-statement transaction is READ COMMITTED, so the
  Postgres `snapshot()` guarantee does not exist. D54 already anticipates this: "where supported;
  otherwise drift is detected and the run retries once". Nothing implements the retry today.
- **Three entry points refuse `snowflake` today:** `core/data/factory.py` raises
  `DataBackendUnavailable` (caught by `api/app.py`, `api/internal.py`, `api/dev_runner.py`), and
  `api/live_chat.py` (the legacy Vite path) has its own guard. `test_data_factory.py`,
  `test_dev_runner.py` and `test_live_chat_sse.py` pin those refusals.
- **Browser SSO cannot run inside the compose backend container** (no browser). A live local
  run on Snowflake means a host-run backend.
- **The connector has a Windows Python 3.14 wheel:** `snowflake-connector-python` 5.3.0 ships
  `cp314-win_amd64` (PyPI, checked 2026-12-10). The venv has no pip; it is managed with `uv`.
- For the deploy PR, not this one: the SiS app runs on the shared compute pool
  `CP_SHARED_CPU_X64_S`. That says nothing about a Poseidon pool, which does not exist.

## 5. Approaches

**Reconciliation baseline (Carlos picked A).**

- **A. Run mom-comparison's code in the check.** A script imports mom-comparison's
  deterministic functions from the export folder, feeds them frames fetched with the SQL its
  prompt specifies, and compares with Poseidon. Repeatable with one command. Chosen.
- **B. Carlos reads the numbers off the app.** No code dependency, but manual every time and
  open to copying errors. Fallback only if A's import proved impossible; it did not.
- Not considered further: calling mom-comparison's LLM to write the SQL (not reproducible, and
  it costs a model call per cell).

**Client transport (my call).**

- **Snowflake Python connector** with `pyformat` binding: runs the builder's `%s` SQL unchanged,
  supports `externalbrowser`, `PROGRAMMATIC_ACCESS_TOKEN` and `oauth`. Chosen.
- Snowflake SQL REST API over httpx (the D68 "no new SDK" pattern): needs `?` binds, so either the
  frozen builder changes or the adapter rewrites placeholders in SQL text. Rejected.
- Snowpark: heavier, a DataFrame API we would not use, and pandas in the app's runtime. Rejected.

## 6. Design

### 6.1 `SnowflakeDataClient` (`backend/poseidon/core/data/snowflake_client.py`)

- **Shared shaping.** Move the dialect-free helpers out of `synthetic_client.py` into
  `core/data/_shaping.py` (the `Fetch` type, `_as_float`, `_as_date`, `_metric_result`,
  `_breakdown_result`, `_frame_result`, `_key_text`, `_months`, `_period_range` and the six
  `_run_*` / `_list_*` / `_available_*` functions), with `dialect` as an explicit parameter.
  `SyntheticDataClient` passes `"postgres"`, the new client `"snowflake"`. The Postgres SQL and
  results stay byte-identical. The existing synthetic snapshot and pg tests are the proof, and the
  pg suite must run for this change.
- **Connection.** The connector is imported lazily inside the connect function, so importing the
  module (and the offline suite) never needs it. The client holds one connection, opened on
  first use and guarded by a lock: browser SSO opens a sign-in tab per connection, so
  per-call connections are unusable. The lock is held **per statement** (execute plus fetch),
  never across a snapshot. Statements need no shared transaction on Snowflake (§6.4), so a
  report and a chat turn interleave safely, one statement at a time. Throughput is one statement
  at a time per process, which is fine for local use. Whether production needs a small pool is a
  deploy-PR decision (builder check, my call). On a closed or expired session (the connector's
  session-expired error codes), reconnect once and retry the statement once. Connect kwargs:
  - account, user, role, warehouse, and `host` when `SNOWFLAKE_HOST` is set (SPCS);
  - `client_session_keep_alive=True` and a login timeout;
  - a `QUERY_TAG` of `poseidon` and a statement timeout (settings, default 120 s).
- **Execution.** Every statement passes a SELECT/WITH-only guard first (doc 04 §3; the wfs
  `execute_query` rule, comments stripped, keyword list as in
  `wfs_core/snowflake_client.py`). Builder output always passes. The guard is defence in depth
  and is tested by feeding it non-SELECT text. `cursor.execute(sql, params)` with the builder's
  list; `fetchmany(DIMENSION_VALUE_LIMIT)` for dimension values, `fetchall()` otherwise.
  Each execute is wrapped in `span("db:query")`, as in the synthetic client.
- **Types.** `NUMBER` arrives as `Decimal` and goes through `_as_float`. NULL stays `None`.
  `CAST(DATE_TRUNC(...) AS DATE)` and `MIN/MAX(LIFT_ETA_DATE)` arrive as `datetime.date`.
- **Errors.** Connector errors are re-raised as `SnowflakeDataError` carrying the Snowflake
  error code and message. A test proves the token never appears in that text.

### 6.2 Settings and sign-in (`core/config.py`)

New fields, all optional, all read from environment variables:

| Setting | Use |
|---|---|
| `SNOWFLAKE_ACCOUNT` | e.g. `wfs.us-east-1`. Inside SPCS the platform sets it; `SNOWFLAKE_HOST` is already a setting. |
| `SNOWFLAKE_USER` | required for `externalbrowser` and `programmatic_access_token` |
| `SNOWFLAKE_ROLE`, `SNOWFLAKE_WAREHOUSE` | warehouse required; role optional (user default) |
| `SNOWFLAKE_AUTHENTICATOR` | `externalbrowser` (default) \| `programmatic_access_token` \| `oauth` |
| `SNOWFLAKE_TOKEN` | secret string (pydantic `SecretStr`); the token for `programmatic_access_token` or `oauth` |
| `SNOWFLAKE_TOKEN_FILE` | path; read fresh on every connect. Default for `oauth` is `/snowflake/session/token` |
| `SNOWFLAKE_STATEMENT_TIMEOUT_SECONDS` | default 120 |

- Token resolution: `SNOWFLAKE_TOKEN`, else the contents of `SNOWFLAKE_TOKEN_FILE`, else, for
  `oauth` only, the SPCS default file. It is never cached across connections, because the SPCS
  file rotates. The deploy PR then maps a Snowflake secret to `SNOWFLAKE_TOKEN` or to a file
  mount and changes no code.
- A model validator: `DATA_BACKEND=snowflake` requires `SNOWFLAKE_ACCOUNT` (SPCS injects it)
  and `SNOWFLAKE_WAREHOUSE`, plus `SNOWFLAKE_USER` unless the authenticator is `oauth`. The error
  names what is missing.
- The Cortex settings (`snowflake_cortex_token`, …) are untouched. Sharing one token between
  Cortex and data is a deploy-PR decision.
- The builder must confirm the connector's exact kwargs for PAT and OAuth (`authenticator`,
  `token`) against current connector docs (Context7) and cite them in the module docstring, as
  `cortex.py` does.

### 6.3 Wiring

- `build_data_client` returns a `SnowflakeDataClient` for `snowflake`. Construction never
  connects, so app start-up with `DATA_BACKEND=snowflake` does not open a browser.
  - `api/internal.py:155` calls the factory on **every request**. So the factory keeps one
    `SnowflakeDataClient` per process, keyed by the Snowflake connection fields of the
    settings, and returns it again. A different key builds and caches a new client.
  - `reset_data_client_cache()` exists for tests. Without it, every chat turn would open a new
    connection and, on SSO, a new browser tab.
  - The synthetic client stays one per call (it holds only a DSN).
  `DataBackendUnavailable` stays for an unknown value. Its message, and `dev_runner.py`'s own 501
  text, no longer name a phase.
- `api/live_chat.py`, the legacy Vite path that the Next.js app replaced, **keeps** its own
  `snowflake` guard and its tests. It stays synthetic-only and is documented as such, so no
  legacy SSE contract changes in this work (my call: the product path is `api/internal.py`).
  `api/app.py` and `api/dev_runner.py` inherit the factory.
- The proof line `Backend: snowflake` already exists in `format_parts.py` and the brief, and
  the report records `source`. No change.
- Dependency: `snowflake-connector-python>=5.3,<6` joins the main dependencies (the SPCS image
  needs it). `pandas` goes into a new `[reconcile]` extra only. Install with `uv pip install`
  into `backend/.venv`; record the resolved versions in the PR.

### 6.4 Snapshot on Snowflake (D54)

- `snapshot()` yields a client over the held connection that records which entities its calls
  touched. On exit it recomputes a fingerprint per touched entity and compares it with the one
  taken when that entity was first touched. If one differs, it raises `SnapshotDrift`.
- The fingerprint is built only from builder calls: `available_periods(entity)` plus one
  `run_metric_query` of `VOLUME`, `GP`, `NUM_WON` and `NUM_INQUIRIES` over the entity's full
  available range, no filters. Including `NUM_WON` catches a flipped fixture flag.
- Cost: two aggregate scans of the view per report. The exit run usually comes back free from
  Snowflake's result cache, because the query text is identical and the data unchanged. A
  change that leaves all four totals exactly equal goes undetected; that residual is documented
  (builder check, my call). Fingerprints are defined only for `MARINE_SALES_PLANNING_V`. An entity
  without one is not drift-checked; that is documented, and today no snapshot user touches another
  entity.
- `reporting.monthly_performance` catches `SnapshotDrift` around its step-4 snapshot block and
  reruns that block once. A second drift returns `_fail(503, "data changed during the report",
  ...)`. The user-facing words are fixed in §9.
- `SyntheticDataClient.snapshot()` is unchanged and never raises `SnapshotDrift`.

### 6.5 Tests

Offline (in the normal suite, no connector needed):

- An injected `connect` callable returns a fake connection that records `(sql, params)` and
  returns scripted rows. Tests cover each of the seven calls:
  - The SQL is byte-identical to `qb.build_*(…, "snowflake")` and the params are passed as the
    same list.
  - `Decimal` becomes `float`, `None` is preserved, and the Win Rate HAVING no-row case gives all
    metrics `None`.
  - The `fetchmany` cap holds, and a MONTH bucket key comes back as an ISO string.
- The guard rejects `DELETE`/`DROP`/comment-hidden statements.
- Each authenticator maps to the right connect kwargs:
  - a token file is read on each connect, never cached;
  - a missing token, file or account gives the pinned error message;
  - the token is absent from every error text and from captured log records.
- Reconnect-once on a session-expired error, then success. A second failure raises.
- Snapshot: a changed fingerprint raises `SnapshotDrift`. `monthly_performance` retries once,
  then returns the 503 failure.
- Settings validator cases. The factory builds the client without connecting. The dev_runner and
  internal paths accept `snowflake` and reuse one cached client per process; the legacy `live_chat` guard is unchanged.
- Shaping refactor: the existing synthetic snapshot tests stay green, and so does the pg suite.

Every guard is proved by breaking it: revert the line and show the named test fail, then
restore it.

Live (`snowflake_live` marker, file `backend/tests/test_snowflake_client_live.py`):

- The tests skip unless `POSEIDON_SNOWFLAKE_LIVE=1` is set, so a marker run alone never signs in.
- Always file-scoped. The marker joins the offline exclusion in CLAUDE.md's command.
- Checks against real data, each a single cheap query:
  - `available_periods` returns a range;
  - the last complete month's metric query returns non-None VOLUME and GP;
  - `list_dimension_values(LOC_NM, search="SING")` contains a Singapore port;
  - a MONTH-bucket frame query returns ISO keys;
  - one `snapshot()` round trip runs without drift.

### 6.6 Reconciliation (`backend/poseidon/scripts/reconcile_mom_comparison.py`)

- Run as `python -m poseidon.scripts.reconcile_mom_comparison` with `MOM_COMPARISON_PATH`
  pointing at the export folder and the `[reconcile]` extra installed. It is not in the app's
  import graph.
- **Loading mom-comparison.** Before importing `app.agent` from the export folder, the script
  inserts minimal stub modules into `sys.modules`:
  - `streamlit`: `cache_data` and `cache_resource` as pass-through decorators, everything else
    raising;
  - `snowflake.snowpark`: a `Session` placeholder;
  - `dotenv`: a no-op `load_dotenv`, so mom-comparison's `config.py` (`load_dotenv(override=True)`)
    cannot overwrite Poseidon's `SNOWFLAKE_*` variables;
  - `requests`, if it is not installed: it is imported by `azure_client`, which is never called.

  It also snapshots `os.environ` before the import and asserts it unchanged afterwards. It uses
  only `_compute_kpis` and `execute_query` (mom-comparison's SELECT guard). It never calls
  `run_comparison` or any LLM function.
- **mom-comparison's SQL.** For a month, a group-by list and an optional deal-type list, the
  script renders the query `_build_sql_prompt` instructs, as fixed text:
  - mom-comparison's six formulas copied verbatim (`AS VOLUME, GP, MARGIN, WON, INQUIRIES, LOST`);
  - `DATE_TRUNC('MONTH', LIFT_ETA_DATE) = '<YYYY-MM-01>'` and, when given,
    `AND DEAL_CLASSIFICATION_TRADE_CUT IN (...)`;
  - `GROUP BY` with each dimension as `COALESCE(col, 'Unknown')`.
  It runs through `execute_query` with a small adapter giving `.sql(q).to_pandas()` over the
  connector. The adapter builds the DataFrame from `fetchall()` and `cursor.description` with
  upper-case column names. Decimals are converted to `float`, as Snowpark's `to_pandas` gives
  float64 for scaled NUMBER columns. So there is no `[pandas]` connector extra.
  `[reconcile]` = `pandas` only.
- **What it proves, stated in the sign-off:** mom-comparison's maths on the SQL its prompt asks
  for. It does not prove what any one past LLM-written query returned. mom-comparison's
  regex rewrite layer (`agent.py` `_correct_column_names`) only repairs model mistakes, so the
  fixed SQL does not need it. Literals are internal fixed values (months from `available_periods`, deal types from
  `list_dimension_values`), never user text.
- **Poseidon's side.** The same `SnowflakeDataClient`:
  - `run_metric_query` for the totals (all seven metrics);
  - `run_frame_query` for the groupings, with the six metrics a frame allows (a frame refuses
    WIN_RATE);
  - per-group Win Rate from `run_breakdown_query` with `metrics=("WIN_RATE",)`, ordered by it,
    `top_n` above the group count. Its certified `HAVING SUM("#_INQUIRIES") >= 5` drops small
    groups, and a missing group reads as `None`. Breakdowns take one dimension, so the
    `CUST_NM × LOC_NM` grouping checks the six frame metrics only.
- **Grid.**
  - Months: the three latest complete months plus the same month a year earlier.
  - Groupings: total, `LOC_NM`, `CUST_NM`, `PRIMARY_BRKR_OFFICE`,
    `DEAL_CLASSIFICATION_TRADE_CUT`, and `CUST_NM × LOC_NM`.
  - Filters: none, and one deal-type subset (the first value alphabetically).
- **Comparison per cell.**
  - The group key sets must be equal; both sides use `'Unknown'` for NULL.
  - VOLUME and GP: |a − b| ≤ 0.01. WON, INQUIRIES and LOST must be exactly equal after
    integer conversion. MARGIN: ≤ 0.0001.
  - WIN_RATE has no mom-comparison column. The baseline is recomputed from mom-comparison's WON
    and INQUIRIES with the certified rule (None when INQUIRIES < 5). It must match within 0.0001,
    and the report labels it "derived from mom-comparison counts". mom-comparison's comparison
    report has no Win Rate (`METRICS`, `agent.py:61`). Its follow-up prompt defines it with the
    same `>= 5` rule, so the derivation matches its own definition. This check proves Poseidon's
    ratio and guard against counts that are themselves reconciled. It is not independent of
    those counts.
  - Zero versus blank: Poseidon `None` matches mom-comparison `0.0` only where mom-comparison's
    own guard produced the zero (MARGIN with VOLUME = 0). Any other `None` against a number is a
    mismatch.
  - Totals are also compared with `_compute_kpis(df, df)["…"]["month_a"]` over the grouped frame,
    so mom-comparison's own summing is exercised.
- **Output.**
  - A summary to stdout: cells checked, matched, mismatched per metric. Exit code 1 on any
    mismatch.
  - Mismatch detail, which holds real values, goes to a file outside the repo, under
    `--out-dir`, defaulting to `%LOCALAPPDATA%\poseidon\reconcile\`.
  - `docs/snowflake/DATA_BUILD_SIGNOFF.md` is filled from the summary: counts, pass/fail, months
    and filters, the commit and the date. No metric values.
- **Runbook** `docs/snowflake/DATA_HANDOFF.md`, in the `CORTEX_HANDOFF.md` house style: what it
  proves, prerequisites, setting the environment variables, the live tests, the reconciliation
  command, what to paste into the sign-off. It names the export step for refreshing
  mom-comparison's code (`snow sql -c WFS`, `GET 'snow://streamlit/SANDBOX.MCA.MOM_COMPARISON/versions/live/...'`,
  never `secrets.toml`).
- Tests for the harness's own logic (offline): SQL rendering for each grid shape, the comparison
  rules on hand-made frames (including the zero-versus-blank rule and the WIN_RATE derivation),
  and the stub loader against a tiny fake `app/agent.py` fixture. Deliberately breaking a
  tolerance must turn a matching fixture red.

### 6.7 Seeing it in the app

At the end of PR 1, a live walkthrough. Carlos runs the backend on the host (not in compose)
with `DATA_BACKEND=snowflake` and SSO. He points the web dev server at it (reusing the one on
:3100 if it is running), signs in once in the browser tab, and asks for a Singapore volume
question and a monthly report. The numbers are checked against a one-line Snowsight query.
Compose stays synthetic.

## 7. Delivery

Two PRs, each in a new chat from a handoff prompt, each ending in something Carlos can run:

1. **PR 1, the client.** §6.1–6.5 and §6.7. Ends with real numbers in the chat on his laptop.
2. **PR 2, the reconciliation.** §6.6, the runbook and the sign-off. Ends with the reconciliation
   passing and the sign-off committed.

Model split: Sonnet implements, Fable reviews each diff, Opus does the final review per PR.
Opus implements the client core (§6.1, §6.4), since connection lifecycle, reconnect and drift
need judgment. Haiku handles tasks whose full code the plan carries (settings fields, docs, the
CLAUDE.md command).

## 8. Left to the builder

The names of private helpers; the exact connector error codes treated as "session expired"
(from the connector docs, cited); the stub module shape; the CLI flags of the reconciliation
script beyond `--out-dir`; the log wording.

## 9. Settled by Carlos (2026-12-10)

- The words a user sees when the data changes twice during one report (§6.4):
  "The data changed while the report was being built. Try again in a minute." (accepted as proposed)
- The legacy Vite chat path (`api/live_chat.py`) stays synthetic-only and keeps its guard; only
  the product path (Next.js through `api/internal.py`) gets Snowflake.
  Clarified 2026-12-11: the Vite route and the Next.js internal turns route share `stream_turn`; the guard is a `synthetic_only` flag the Vite route sets, so the Next.js chat reaches Snowflake (Carlos chose this, option A).
- The local live walkthrough runs as role `CDP_SF_MCA_SANDBOX` (the role that owns mom-comparison).
