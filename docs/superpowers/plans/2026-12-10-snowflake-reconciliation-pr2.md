# mom-comparison reconciliation (PR 2) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One command proves that Poseidon's `SnowflakeDataClient` and mom-comparison's own
maths agree on the seven certified sales metrics over a fixed grid of months, groupings and
filters, and a sign-off records the result without any business numbers.

**Architecture:** A script outside the app's import graph loads mom-comparison's
deterministic functions from the export folder behind stub modules. It renders the fixed SQL
mom-comparison's prompt specifies, runs it through mom-comparison's `execute_query`, and
compares the result with Poseidon's client cell by cell under the agreed tolerances.

**Tech Stack:** Python 3.14, pandas (new `[reconcile]` extra only), the PR 1 client.

**Spec:** `docs/superpowers/specs/2026-12-10-snowflake-data-client-design.md` §6.6. It starts
after PR 1 is merged, on a new branch
`git checkout -b feature/snowflake-reconciliation main`.

**Model split:**

| Tasks | Implementer |
|---|---|
| 1, 2 | Sonnet |
| 3 | Haiku (docs carried here) |
| 4 | Fable with Carlos |

Review: Fable per diff; Opus final review.

## Global Constraints

- Every Global Constraint of the PR 1 plan applies (branch checks, `git commit -F`, the venv
  python, no piping, no `ruff format`, no bare live markers, no secrets, frozen surfaces, TDD
  with revert proofs).
- Real metric values never enter the repo, stdout or test fixtures.
  - The mismatch detail file goes to `--out-dir`, default
    `%LOCALAPPDATA%\poseidon\reconcile\`.
  - stdout and the sign-off carry counts only.
- The script never calls mom-comparison's `run_comparison`, `_call_llm` or any network function
  other than Snowflake, and never imports from `app.main`.
- Tolerances (Carlos, 2026-12-10):
  - WON, INQUIRIES and LOST must be equal after integer conversion;
  - VOLUME and GP: `abs(a-b) <= 0.01`;
  - MARGIN and WIN_RATE: `abs(a-b) <= 0.0001`;
  - Poseidon `None` matches mom-comparison `0.0` only for MARGIN where VOLUME is 0, and for
    WIN_RATE where INQUIRIES < 5. Any other `None` against a number is a mismatch.
- `MOM_COMPARISON_PATH` points at the export folder (`C:\Users\CSalgado\github\mom_comparison_export`);
  the script refuses to run without it.

## Review Focus

1. An export folder with a `.env` in it: importing mom-comparison must not change
   `os.environ`. Pinned in Task 1, `test_loader_leaves_environ_unchanged`.
2. A group that exists only on one side (for example a blank customer): it is reported as a
   key-set mismatch, not silently skipped. Pinned in Task 1, `test_key_only_on_one_side_is_a_mismatch`.
3. A deal-type value containing a quote: the rendered baseline SQL stays valid. Pinned in
   Task 1, `test_mom_sql_escapes_quotes`, which doubles quotes the way mom-comparison's
   `sql_escape` pattern does.
4. A month with no rows: both sides empty, and the cells count as matched, not crashed. Pinned in
   Task 2, `test_empty_month_matches`.
5. Running without the extra installed: the script exits with
   `install the reconcile extra: uv pip install -e "backend[reconcile]"`. Pinned in Task 2,
   `test_missing_pandas_message`.

---

### Task 1: Loader, baseline SQL, comparison rules (offline)

**Files:**
- Create: `backend/poseidon/scripts/reconcile/__init__.py`, `loader.py`, `baseline.py`,
  `compare.py`
- Modify: `backend/pyproject.toml` (`reconcile = ["pandas>=2.2"]` under optional-dependencies)
- Test: `backend/tests/reconcile/test_loader.py`, `test_baseline.py`, `test_compare.py`, and the
  fixture `backend/tests/reconcile/fake_mom/app/{__init__,agent,config,snowflake_client}.py`.
  The fixture's `config.py` calls `load_dotenv(override=True)`, and its `agent.py` imports
  `streamlit` and `snowflake.snowpark` and defines `_compute_kpis` and `execute_query`
  stand-ins.

**Interfaces:**
- `loader.load_mom(path: Path) -> MomFunctions`. `MomFunctions` is a frozen dataclass with two
  fields:
  - `compute_kpis: Callable[[DataFrame, DataFrame], dict]`;
  - `execute_query: Callable[[Any, str], DataFrame]`.

  Before importing `app.agent`, the loader installs the stubs from spec §6.6 (`streamlit`,
  `snowflake.snowpark`, `dotenv`, and `requests` if missing). It snapshots `os.environ` and
  raises `RuntimeError("mom-comparison import changed the environment")` if the environment
  differs afterwards. It removes the stubs and the export path from `sys.path` when done.
- `baseline.render_mom_sql(month: date, group_by: tuple[str, ...], deal_types: tuple[str, ...] | None) -> str`:
  - the six formulas copied verbatim from mom-comparison's `_build_sql_prompt` (`AS VOLUME, GP,
    MARGIN, WON, INQUIRIES, LOST`);
  - `FROM SANDBOX.MCA.MARINE_SALES_PLANNING_V`;
  - `WHERE DATE_TRUNC('MONTH', LIFT_ETA_DATE) = '<YYYY-MM-01>'`, plus
    `AND DEAL_CLASSIFICATION_TRADE_CUT IN (...)` with quotes doubled;
  - with `group_by` non-empty, each column as `COALESCE(col, 'Unknown') AS col` and a matching
    `GROUP BY`.
- `compare.compare_cells(poseidon: dict[tuple, dict[str, float | None]], mom: dict[tuple, dict[str, float]]) -> list[Mismatch]`:
  - `Mismatch(key: tuple, metric: str, poseidon: float | None, mom: float | None, rule: str)`;
  - mom-comparison's names `WON`, `INQUIRIES` and `LOST` are mapped to `NUM_*`;
  - WIN_RATE is derived from mom-comparison's counts (`None` when INQUIRIES < 5).
- `compare.tolerance_ok(metric, a, b) -> bool` implements the Global Constraints table exactly.

- [ ] **Step 1: Write the failing tests:**
  - `test_loader_leaves_environ_unchanged`;
  - `test_loader_returns_functions_from_fixture`;
  - `test_loader_does_not_leak_stubs` (`"streamlit"` is not in `sys.modules` after loading);
  - `test_mom_sql_total_shape` and `test_mom_sql_grouped_shape`, each an exact string;
  - `test_mom_sql_escapes_quotes`;
  - `test_tolerances`: `GP 100.00` vs `100.01` passes and `100.02` fails; `NUM_WON 3` vs `3.0`
    passes; `MARGIN 1.23456` vs `1.23466` fails;
  - `test_none_vs_zero_rules`;
  - `test_key_only_on_one_side_is_a_mismatch`;
  - `test_win_rate_derived_with_guard`.
- [ ] **Step 2: Run.** Expected: an ImportError.
- [ ] **Step 3: Implement.** Install with
  `uv pip install --python backend/.venv/Scripts/python.exe -e "backend[dev,reconcile]"`.
- [ ] **Step 4: Run.** Expected: pass.
- [ ] **Step 5: Revert proofs:**
  - remove the dotenv stub: the environ test fails;
  - widen GP to 0.02: `test_tolerances` fails.
- [ ] **Step 6: Commit** `feat(reconcile): mom-comparison loader, baseline SQL, comparison rules`.

### Task 2: Grid runner and CLI

**Files:**
- Create: `backend/poseidon/scripts/reconcile/run.py`, and
  `backend/poseidon/scripts/reconcile_mom_comparison.py` (a thin `main()` entry)
- Test: `backend/tests/reconcile/test_run.py`

**Interfaces:**
- Consumes: Task 1's functions; PR 1's `connect_kwargs`, `_default_connect`, `assert_read_only` and `SnowflakeDataClient` (`available_periods`,
  `list_dimension_values`, `run_metric_query`, `run_frame_query`, `run_breakdown_query`).
- `run.build_grid(periods: PeriodRange, deal_types: list[str]) -> list[Cell]`:
  - months: the three latest complete months before `periods.end`'s month, plus the same
    month a year before the latest of them;
  - groupings `(), ("LOC_NM",), ("CUST_NM",), ("PRIMARY_BRKR_OFFICE",), ("DEAL_CLASSIFICATION_TRADE_CUT",), ("CUST_NM","LOC_NM")`;
  - filters `None` and `(sorted(deal_types)[0],)`;
  - 48 cells.
- `run.reconcile(client, mom: MomFunctions, session_adapter, cells) -> Report`. `Report` has
  per-metric checked, matched and mismatched counts, and the mismatch list. On Poseidon's side:
  - totals come from `run_metric_query` with all seven metrics;
  - groupings come from `run_frame_query` with the six non-WIN_RATE metrics;
  - per-group WIN_RATE comes from `run_breakdown_query(metrics=("WIN_RATE",), order_by_metric="WIN_RATE", top_n=100000)`,
    for single-column groupings only.

  On mom-comparison's side, frames come from `mom.execute_query(adapter, render_mom_sql(...))`.
  Totals are checked again through `mom.compute_kpis(df, df)[k]["month_a"]`.
- `SessionAdapter(settings, connect=_default_connect)` provides `.sql(q).to_pandas()`.
  - It opens its **own** connection from PR 1's `connect_kwargs(settings)`. The app client
    deliberately has no raw-SQL method, so the baseline SQL never gets a path through the app.
  - It calls `assert_read_only`, executes, and builds the DataFrame from `fetchall()` and
    `cursor.description`, with Decimals as floats and column names upper-cased.
  - On SSO this may mean a second sign-in tab; the connector's token cache usually prevents it.
- CLI: `python -m poseidon.scripts.reconcile_mom_comparison [--out-dir DIR]`.
  - It prints a summary table (metric, checked, matched, mismatched) and
    `RESULT: PASS` or `RESULT: FAIL (<n> mismatches, detail in <path>)`.
  - Exit code 0 or 1.

- [ ] **Step 1: Write the failing tests**, with a fake client and a fake adapter returning
  scripted frames:
  - `test_grid_has_48_cells_and_expected_months`, for `PeriodRange(date(2025,1,1), date(2026,12,9))`:
    the months are 2026-11, 2026-10, 2026-09 and 2025-11;
  - `test_matching_data_passes`;
  - `test_one_gp_off_by_0_02_fails_with_detail_file_outside_repo`;
  - `test_empty_month_matches`;
  - `test_missing_pandas_message`;
  - `test_stdout_has_no_metric_values` (the scripted values do not appear in captured stdout).
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run, then the offline suite.** Expected: pass.
- [ ] **Step 5: Commit** `feat(reconcile): grid runner and CLI`.

### Task 3: Runbook and sign-off template

**Files:**
- Create: `docs/snowflake/DATA_HANDOFF.md`, `docs/snowflake/DATA_BUILD_SIGNOFF.md`

Content, in the `CORTEX_HANDOFF.md` house style:
- what it proves, as worded in spec §6.6, including "mom-comparison's maths on the SQL its prompt
  asks for";
- prerequisites (the PR 1 env vars, the `[reconcile]` extra, `MOM_COMPARISON_PATH`);
- refreshing the export (`snow sql -c WFS`, `GET` per file from
  `snow://streamlit/SANDBOX.MCA.MOM_COMPARISON/versions/live/`, never `secrets.toml`);
- step A: the live tests; step B: the reconciliation command; what to paste.

The sign-off template has the commit, date, months, filters, the per-metric count table,
RESULT, the operator, and a "no values recorded here" line.

- [ ] **Step 1: Write both files.**
- [ ] **Step 2: Commit** `docs(snowflake): data reconciliation runbook and sign-off template`.

### Task 4: Live run with Carlos (Fable runs it)

- [ ] **Step 1:** Run the reconciliation with the PR 1 environment; Carlos signs in once.
  Expected: `RESULT: PASS`.
- [ ] **Step 2:** On FAIL, open the detail file locally, with Carlos only. Diagnose with
  superpowers:systematic-debugging. A real data-semantics difference, such as the date filter,
  goes to Carlos as a finding. Never loosen a tolerance to pass.
- [ ] **Step 3:** Fill and commit `DATA_BUILD_SIGNOFF.md`. Add the "Phase 19 data parity" line
  to the decision log, and update the CLAUDE.md figures after the full gate (as PR 1 Task 6
  Step 5).
- [ ] **Step 4:** Write the PR description and the next-phase handoff. `gh pr create` only on
  Carlos's word.
