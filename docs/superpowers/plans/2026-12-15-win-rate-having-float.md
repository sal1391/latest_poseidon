# Win Rate HAVING float fix (PR 3) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the certified Win Rate small-sample guard float-safe so a group of exactly 5 inquiries keeps its Win Rate on Snowflake, and turn the reconciliation's cutoff row into a failing regression guard.

**Architecture:** One certified constant (`_SMALL_SAMPLE_HAVING`) changes text, identical on both dialects; its snapshot tests, a new pg-marked semantics test, the ontology rule line and the docs follow it. The reconciliation harness then treats any cutoff case as FAIL.

**Tech Stack:** Python 3.14 (`backend/.venv`), pytest, psycopg, Postgres 16 (compose `db`), Snowflake (live rerun only).

**Spec:** `docs/superpowers/specs/2026-12-15-win-rate-having-float-design.md`

**Model split (Carlos's cost rule):** Task 1 Sonnet (certified-SQL change; precise but routine). Task 2 Sonnet (harness behaviour + tests). Task 3 Haiku (exact text given here + suite runs). Fable reviews each diff; Opus reviews the whole branch at the end (the frozen surface warrants it). Task 4 is Fable with Carlos (live sign-in).

**Branch:** `fix/win-rate-having-float` (already exists, cut from `main` at `41b306f`; the design doc is commit `c8e88f3`).

## Global Constraints

- New guard text, verbatim, both dialects: `HAVING CAST(SUM("#_INQUIRIES") AS NUMERIC(38,6)) >= 5`
- WIN_RATE formula unchanged: `SUM("#_FIXTURES") / NULLIF(SUM("#_INQUIRIES"), 0)`. No other certified metric or SQL shape changes.
- Before every commit: `git rev-parse --abbrev-ref HEAD` must print `fix/win-rate-having-float`; after it, `git log --oneline main..HEAD` shows only this branch's commits. If either is wrong, stop and report; do not improvise.
- Commit via a message file and `git commit -F <file>` (scratch dir, not the repo); never `--no-verify`. Every message ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Always `backend/.venv/Scripts/python.exe`, never bare `python`. Never pipe pytest: redirect to a file, then read the file. Never `ruff format`. Never a bare `-m router_live` or `-m snowflake_live`.
- Offline suite exactly: `cd backend && env -u PERPLEXITY_API_KEY .venv/Scripts/python.exe -B -m pytest -p no:cacheprovider -m 'not pg and not pdf and not router_live and not research_live and not snowflake_live'`
- pg suite: `DATABASE_URL=postgresql+psycopg://poseidon:poseidon@localhost:5434/poseidon_sdd`, run serially, never parallel.
- Never read `backend/.env`; never print `SNOWFLAKE_*` values. No real metric value, token, email, customer or port name in the repo, logs or test output.
- TDD: show each new or changed test failing first and say why that failure is the right one. Prove guards by breaking them: revert the change, show the named test fail, restore.
- `contracts/turns/` must not change. If `tests/contracts` fails, stop and report.
- Workers share one tree and run one at a time; no worker runs a suite while another is editing.

## Review Focus

1. A group summing to 5 minus float noise (`0.1` added 50 times = 4.999999999999998) keeps its Win Rate. Pinned in Task 1 (`test_win_rate_guard_keeps_five_inquiries_lost_to_float_noise`).
2. A genuinely fractional group below 5 (4.6) still loses its Win Rate. Pinned in Task 1 (`test_win_rate_guard_still_drops_fractional_sums_below_five`).
3. A real near-miss well above noise (4.9999) still loses it: 6-decimal rounding must not round it up. Pinned in Task 1 (same test, second case).
4. An all-NULL or empty inquiry set still returns no row, as before. Pinned in Task 1 (`test_win_rate_guard_drops_null_sum`).
5. Snowflake's `CAST(FLOAT AS NUMBER(38,6))` must round, not truncate. Not testable offline; Task 4's live rerun shows it (a truncating cast leaves the cutoff row above 0, which is now a FAIL).

---

### Task 1: Float-safe certified guard

**Files:**
- Modify: `backend/poseidon/core/data/query_builder.py:80-85` (the constant and its comment)
- Modify: `backend/tests/test_query_builder_snapshots.py:98` and `:233` (pinned HAVING strings)
- Modify: `backend/tests/test_synthetic_client_pg.py` (add the three pg semantics tests at the end)
- Modify: `ontology/ontology.yml:229` (WIN_RATE `rule:` line)
- Modify: `docs/architecture/04-data-ontology.md:25`
- Check: `backend/poseidon/core/data/synthetic_client.py:33`, `_shaping.py:14,70`, `backend/poseidon/tasks/customer_insight/skills/existing_customer_brief/tools/fetch_metrics.py:33` — edit only if they quote the old guard text verbatim (today they do not; leave them).

**Interfaces:**
- Produces: `query_builder._SMALL_SAMPLE_HAVING: str` = `'HAVING CAST(SUM("#_INQUIRIES") AS NUMERIC(38,6)) >= 5'` (name unchanged; Task 2 does not import it).

- [ ] **Step 1: Write the failing pg semantics tests** in `backend/tests/test_synthetic_client_pg.py` (already `pytestmark = pytest.mark.pg`, already has `_DSN` and `normalize_dsn`). Each runs the builder's own constant over an inline FLOAT row set, so the test tracks the constant:

```python
def _guard_keeps(values: list[float | None]) -> bool:
    """True when the certified Win Rate guard keeps a group with these inquiry values."""
    rows = ", ".join(["(%s::double precision)"] * len(values))
    sql = f'SELECT 1 FROM (VALUES {rows}) AS t("#_INQUIRIES") {qb._SMALL_SAMPLE_HAVING}'
    # connect with normalize_dsn(_DSN), execute(sql, values), return fetchone() is not None

def test_win_rate_guard_keeps_five_inquiries_lost_to_float_noise():
    values = [0.1] * 50
    assert sum(values) < 5  # the float noise this guard exists for
    assert _guard_keeps(values)

def test_win_rate_guard_still_drops_fractional_sums_below_five():
    assert not _guard_keeps([0.1] * 46)          # 4.6
    assert not _guard_keeps([4.0, 0.9999])       # 4.9999, a real near-miss

def test_win_rate_guard_drops_null_sum():
    assert not _guard_keeps([None])
```

Import `query_builder` as `qb` in the file's style. If `0.1 x 50` sums to exactly 5 or more on Postgres (it should not; Postgres adds float8 sequentially), stop and report rather than pick other values silently.

- [ ] **Step 2: Run them; expect the first to FAIL, the other two to PASS** on the old constant:
`cd backend && DATABASE_URL=postgresql+psycopg://poseidon:poseidon@localhost:5434/poseidon_sdd .venv/Scripts/python.exe -B -m pytest -p no:cacheprovider -m pg tests/test_synthetic_client_pg.py -k win_rate_guard > <scratch>/t1-red.txt 2>&1`
Expected: `1 failed, 2 passed`; the failure is `assert False` from `_guard_keeps` (4.999999999999998 < 5 under the old text). If the module skips, the compose `db` is down or unseeded: stop and report.

- [ ] **Step 3: Update the two snapshot strings** (`test_win_rate_appends_having_guard_postgres`, `test_breakdown_win_rate_appends_having_guard_postgres`) to the new guard text, and add one snowflake case so the "identical on both dialects" claim is pinned: `test_win_rate_appends_having_guard_snowflake` — same spec as the postgres metric case, dialect `"snowflake"`, asserting the last line of `sql` is exactly the new guard text. Run `tests/test_query_builder_snapshots.py` offline; expect those 3 to fail on the old constant.

- [ ] **Step 4: Change `_SMALL_SAMPLE_HAVING`** to the Global Constraints text. Extend the comment above it, in two or three lines: the inquiry column is FLOAT, so the sum is rounded to 6 decimals before the cutoff (a group of exactly 5 can otherwise sum to 4.9999999999 and be dropped; D89); the WIN_RATE division keeps plain `NULLIF(SUM(...), 0)` because this guard always accompanies it and the frame query refuses WIN_RATE.

- [ ] **Step 5: Rewrite the ontology rule line** (Carlos certifies this text, 2026-12-15) to exactly:

```yaml
        rule: Diagnostic-only ratio; add HAVING CAST(SUM("#_INQUIRIES") AS NUMERIC(38,6)) >= 5 to filter noise (the column is FLOAT, so the sum is rounded to 6 decimals before the cutoff). Defined in the SiS/table-chatbot docs; absent from segments/marine.yml.
```

and in `04-data-ontology.md:25` replace the guard text with `` `HAVING CAST(SUM("#_INQUIRIES") AS NUMERIC(38,6)) >= 5`, float-safe since D89 ``.

- [ ] **Step 6: Run green.** The 3 pg tests (Step 2 command) -> `3 passed`. `tests/test_query_builder_snapshots.py tests/test_ontology_loader.py tests/test_schema_ontology_drift.py` offline -> all pass. Revert proof: restore the old constant only, re-run the pg file `-k win_rate_guard` and the snapshot file, show `test_win_rate_guard_keeps_five_inquiries_lost_to_float_noise` and the 3 snapshot cases fail, restore the new constant.

- [ ] **Step 7: Commit** the five files: `fix(query_builder): float-safe Win Rate small-sample guard (certified by Carlos, D89)`.

---

### Task 2: Reconciliation cutoff row becomes a failing guard

**Files:**
- Modify: `backend/poseidon/scripts/reconcile/run.py:62` (label), `:547-555` (result logic)
- Modify: `backend/poseidon/scripts/reconcile/compare.py:19-20,35-41` (comment/docstring wording only; no rule change)
- Modify: `backend/tests/reconcile/test_run.py:831-900` (the cutoff tests)
- Modify: `docs/snowflake/DATA_HANDOFF.md:13,124-136`

**Interfaces:**
- Consumes: nothing from Task 1 (the harness compares results; it does not import the guard).
- Produces: `run.BOUNDARY_ROW = "WIN_RATE at the 5-inquiry cutoff (regression guard)"`; `run.BOUNDARY_RULE` unchanged (`"win-rate-cutoff-boundary"`).

Behaviour (Carlos, 2026-12-15): any cutoff case makes the run fail. `cli` returns 1 when `report.found` or `report.boundary` is non-empty, writes the detail CSV (it already includes boundary rows), and prints:
- mismatches only (unchanged): `RESULT: FAIL (<n> mismatches, detail in <path>)`
- any cutoff cases: `RESULT: FAIL (<n> mismatches, <b> at the Win Rate cutoff, detail in <path>)`

The PASS path prints `RESULT: PASS` and nothing after it (no `boundary detail in` line can occur any more). The WIN_RATE row's checked/matched arithmetic and the cutoff row's position are unchanged.

- [ ] **Step 1: Rewrite the failing tests.** Replace `test_cli_boundary_only_passes_with_row_and_detail_line` with `test_cli_boundary_only_fails_with_row_and_detail` (same `exactly_five` fixture and `_cutoff_cli`): asserts `code == 1`; the line after `WIN_RATE (derived` starts with the new label and ends `4`; the WIN_RATE row still has `checked == matched + 4` and `mismatched == "0"`; the last line is `RESULT: FAIL (0 mismatches, 4 at the Win Rate cutoff, detail in <path>)` with `<path>` the single `reconcile-*.csv`; the CSV assertions (4 rows, rule `win-rate-cutoff-boundary`, key, `mom_inquiries` 5.0, blank `poseidon`) stay; the no-values fragment check runs over the whole stdout. Update `test_cli_without_boundary_has_zero_row_and_no_detail_line` to the new label and to assert the cutoff row's count is `0` and the last line is `RESULT: PASS`. Update the `_CutoffClient` docstring ("like the pre-D89 certified HAVING on FLOAT noise").
- [ ] **Step 2: Run** `tests/reconcile/test_run.py` offline (needs the `[reconcile]` extra; if the module skips, stop and report); expect the two tests to fail for the right reason (exit 0 / old label).
- [ ] **Step 3: Implement** the label and result logic in `run.py`; reword the `Boundary` docstring and the `COUNT_TOLERANCE` comment in `compare.py` from "known defect" to "regression guard since D89 (any case fails the run)".
- [ ] **Step 4: Run green**: `tests/reconcile` offline, all pass. Revert proof: make `cli` ignore `report.boundary` again (old PASS path), show `test_cli_boundary_only_fails_with_row_and_detail` fail, restore.
- [ ] **Step 5: Update `DATA_HANDOFF.md`**: the sample output's cutoff line becomes the new label with count `0`, the `boundary detail in <path>` sample line goes, the FAIL-line section shows both forms, and the "**The cutoff row.**" paragraph says: it counts groups where Poseidon has no Win Rate but mom-comparison has one at 5 inquiries (within 0.000001); since D89 the certified guard rounds the FLOAT sum to 6 decimals, so the expected count is 0, and any case fails the run. Line 13's cutoff sentence stays accurate; leave it unless it says "defect".
- [ ] **Step 6: Commit**: `fix(reconcile): Win Rate cutoff row is a failing regression guard (Carlos, D89)`.

---

### Task 3: Decision log, full verification, figures

**Files:**
- Modify: `docs/architecture/00-overview.md` (new row after D88)
- Modify: `CLAUDE.md` (the "Commands — verified" heading date/PR and the figures paragraph, only the numbers that changed)

- [ ] **Step 1: Add D89** directly under the D88 row, exactly:

```
| D89 | The certified Win Rate small-sample guard is float-safe: `HAVING CAST(SUM("#_INQUIRIES") AS NUMERIC(38,6)) >= 5`, one text on both dialects (Postgres has no `round(double precision, integer)`). The inquiry column is FLOAT, so a group of exactly 5 could sum to 4.9999999999 and lose its Win Rate (74 groups in the D88 grid). The WIN_RATE division is unchanged. Carlos certified the new `ontology.yml` rule text on 2026-12-15 and mirrors it into the WFS workspace. The reconciliation's cutoff row stays as a regression guard: any case now fails the run. | revises D88 (cutoff row); spec 2026-12-15 win-rate-having-float |
```

- [ ] **Step 2: Run every gate once, each to its own file, never piped**: offline suite (Global Constraints command); pg suite (`-m pg`, serial, `DATABASE_URL` as above); `tests/contracts -q` (expect 9 passed, and `git status --short contracts/` empty); `ruff check .`. Expected: offline = 2619 + 1 new snowflake snapshot = 2620 passed, 14 skipped, 159 + 3 = 162 deselected; pg = 369 + 3 = 372 passed, 0 skipped; ruff clean. Any other figure: stop and report the actual numbers, do not edit them in.
- [ ] **Step 3: Update `CLAUDE.md`** to the figures actually observed, with "verified 2026-12-15 (Win Rate HAVING fix PR 3)". Change only the offline and pg counts, the date and the PR name; leave the rest of the paragraph.
- [ ] **Step 4: Commit**: `docs: D89 Win Rate guard, verified figures (PR 3)`.

---

### Task 4: Live reconciliation rerun (Fable with Carlos)

Not a worker task: it opens a browser sign-in that Carlos completes. It runs after the Opus
whole-branch review and its fixes, so the live run tests the code that ships.

- [ ] **Step 0:** Opus whole-branch review of Tasks 1-3; fix rounds (Sonnet) until clean.
- [ ] **Step 1:** With Carlos at the keyboard, run the reconciliation exactly as `CLAUDE.md` gives it, with `SNOWFLAKE_USER` set for the command to the `WFS` connection's user (never printed). Output to a file.
- [ ] **Step 2:** Expected: the cutoff row reads `0`, WIN_RATE `mismatched 0`, last line `RESULT: PASS`. A non-zero cutoff row means Snowflake truncated the cast (Review Focus 5): stop and bring it to Carlos.
- [ ] **Step 3:** Append a dated "PR 3 rerun" section to `docs/snowflake/DATA_BUILD_SIGNOFF.md` (summary table and RESULT line only, counts only; the 2026-12-14 section stays as history). Tick a step 5 in `docs/superpowers/plans/2026-12-10-snowflake-data.task.md` and replace its handoff prompt with the next one (SPCS deploy). Commit: `docs: PR 3 live reconciliation rerun (PASS)`.
- [ ] **Step 4:** Push and open the PR only on Carlos's word; Carlos merges in the GitHub UI.
