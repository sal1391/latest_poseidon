# Output formatting PR 3: Win Rate points and row hints - Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Win Rate reads "+4.0 pts" in compare-table Change columns and as a percent in Metric | Value and
share-of-total tables, matching the monthly report.

**Architecture:** Two additive optional hints on `table` parts: a new column-format value `"points"`, and a
new `row_formats` list (one entry per row). The backend keeps sending numbers; the web formats them.
Absent hints render exactly as today.

**Tech Stack:** Python 3.14 backend (pytest), Next.js web (`web/`, vitest, tsc).

**Spec:** `docs/superpowers/specs/2026-12-09-output-formatting-pr3-design.md`

**Model split:** Sonnet implements Tasks 1 and 2. Fable reviews each diff. Opus does the final whole-PR
review. Fable writes the docs commit (Task 3) and runs the live check. Escalate a worker to Opus only after
2-3 real attempts.

**Branch:** `fix/output-formatting-3` (already created from main 96d469c). Before every commit, run
`git rev-parse --abbrev-ref HEAD` (must print `fix/output-formatting-3`). After committing, run
`git log --oneline main..HEAD` (must show only this PR's commits). If either check fails, stop and report.
Commit via a scratch file and `git commit -F`. Never `--no-verify`.

## Global Constraints

- Table-part contract changes are additive only. With no `row_formats` given and no `"points"` used, a
  payload is byte-identical to today: `{"columns", "rows"}` plus `formats`/`title` only where PR 2 emits them.
- Payload key order: `columns`, `rows`, `formats`, `row_formats`, `title` (each present only when given).
- Format vocabulary (column and row): `"percent"`, `"integer"`, `"points"`, `None`. Anything else raises
  `ValueError`.
- `"points"` cell = a 0-1 fraction difference. Web: `s = (x*100).toFixed(1)`. If `s` is `"0.0"` or `"-0.0"`,
  print `flat`. Otherwise print `+` (only when x > 0), then `s`, then ` pts`. Examples: 0.04 -> `+4.0 pts`,
  -0.02 -> `-2.0 pts`, 0 -> `flat`, 0.0004 -> `flat`, -0.0004 -> `flat`. This mirrors
  `mom.fmt_change(x, "rate")`.
- Precedence in the web: `formats[col]` if non-null, else `row_formats[row]`, else the default. Strings are
  never formatted.
- Row hint per metric: WIN_RATE -> `"percent"`, every other metric -> `None`. MARGIN is not a fraction and
  never gets a hint.
- WIN_RATE stays 1dp ("46.0%"). Header alignment, the legacy Vite `frontend/`, and the "%" relative-change
  column are out of scope.
- Python: always `.venv/Scripts/python.exe`, never bare `python`. Never pipe pytest (redirect to a file and
  read it). Never `ruff format`. Never `-m router_live`.

## Review Focus

- A point change that rounds to zero but isn't zero (0.0004, -0.0004) must print `flat`, never `-0.0 pts`.
  Pinned in Task 2.
- A Metric | Value table mixing WIN_RATE, MARGIN and GP: only the Win Rate row is a percent. MARGIN stays a
  plain 2dp number, and GP keeps its separators. Pinned in Tasks 1 and 2.
- A non-null column hint beats a row hint, and a null column hint falls through to the row hint. Pinned in
  Task 2.
- Share-of-total's Win Rate row: Selection and Total print as percents, and Share % stays the string `n/a`.
  Pinned in Tasks 1 and 2.
- Stored conversations replayed without `row_formats` render exactly as before. Pinned in Task 2 (absent
  case) and by the unchanged `contracts/turns` corpus.

---

### Task 1: Backend hints (`"points"`, `row_formats`) and the report-lookup pin

**Files:**
- Modify: `backend/poseidon/core/skills/result.py` (`_TABLE_FORMATS`, `table_part`, docstring)
- Modify: `backend/poseidon/tasks/data_qa/skills/metric_query/tools/format_parts.py` (new `change_format`,
  `row_format`; `_metric_table_parts`)
- Modify: `backend/poseidon/tasks/data_qa/skills/metric_query/tools/compare_breakdown.py` (Change column only)
- Modify: `backend/poseidon/tasks/data_qa/skills/metric_query/tools/share_of_total.py` (`share_parts`)
- Test: `backend/tests/test_table_part.py`, `backend/poseidon/tasks/data_qa/skills/metric_query/tests/test_tools.py`,
  `backend/poseidon/tasks/reporting/skills/report_lookup/tests/test_lookup.py`
- Update expectations: `backend/tests/test_chat_e2e_scripted.py` (the two exact `Metric | Value` payloads at
  ~lines 332 and 360 gain `"row_formats": [None]`), plus any other pg or offline test the suites show asserting
  an exact Metric | Value or share-of-total payload (grep `"Metric", "Value"` and `Share %`).

**Interfaces:**
- Produces: `table_part(columns, rows, *, formats=None, row_formats: list[str | None] | None = None, title=None)`.
  `row_formats` must have `len(rows)` entries from the vocabulary, else `ValueError`. It is copied, like `formats`.
- Produces: `change_format(metric: str) -> str | None`: `"points"` for WIN_RATE, else `column_format(metric)`.
- Produces: `row_format(metric: str) -> str | None`: `"percent"` for WIN_RATE, else `None`.
- Payload shapes Task 2 renders: compare WIN_RATE table `formats == [None, "percent", "percent", "points", None]`
  (+ `None` for Driver). A Metric | Value table has `row_formats` and no `formats`. A share-of-total table has
  `row_formats` and no `formats`.

- [ ] **Step 1: Write the failing tests**

In `backend/tests/test_table_part.py`:
- `test_table_part_accepts_points_format`: `formats=["points"]` gives `payload["formats"] == ["points"]`.
- `test_table_part_row_formats_order_and_copy`: `table_part(columns=["A","B"], rows=[["x",1],["y",2]], formats=[None,None], row_formats=["percent", None], title="T")`
  gives key order `["columns","rows","formats","row_formats","title"]`. Mutating the passed list afterwards
  does not change the payload.
- `test_table_part_row_formats_length_mismatch_raises` (2 rows, 1 entry -> `ValueError`) and
  `test_table_part_unknown_row_format_raises` (`["currency"]` -> `ValueError`).
- The existing `test_table_part_without_hints_keeps_the_original_payload` stays unchanged and must still pass.

In `test_tools.py`:
- `test_change_format_and_row_format_map_metrics`: `change_format("WIN_RATE") == "points"`,
  `change_format("GP") == "integer"`, `change_format("MARGIN") is None`; `row_format("WIN_RATE") == "percent"`,
  `row_format("GP") is None`, `row_format("MARGIN") is None`.
- `test_compare_breakdown_win_rate_change_is_points`: metrics `("WIN_RATE",)`, prior A=0.46 and current A=0.50
  gives `formats == [None, "percent", "percent", "points", None]` and row `["A", 0.46, 0.5, 0.04, 8.7]`.
- `test_metric_value_table_row_formats_mark_win_rate_only`: metrics `("GP", "WIN_RATE", "MARGIN")` with
  values 204000.4 / 0.4567 / 98.766 gives `rows == [["Gross Profit", 204000], ["Win Rate", 0.46], ["Margin", 98.77]]`,
  `row_formats == [None, "percent", None]`, and `"formats" not in payload`.
- `test_share_of_total_win_rate_row_is_percent_share_na`: `_ShareClient([{"GP": 20.0, "WIN_RATE": 0.5}, {"GP": 100.0, "WIN_RATE": 0.4}])`
  gives rows `[["Gross Profit", 20, 100, 20.0], ["Win Rate", 0.5, 0.4, "n/a"]]` and `row_formats == [None, "percent"]`.
- Update `test_format_parts_metric_without_compare` (~line 293): the expected payload gains
  `"row_formats": [None, None]`. Keep `test_metric_value_table_has_no_formats` as is.

In `test_lookup.py`:
- `test_kpis_win_rate_row_reads_as_percent_and_points`: take `minimal_payload()` and replace `["kpis"]["WIN_RATE"]`
  with `kpi_from_delta(mom.delta(0.46, 0.50), "WIN_RATE")` (from
  `poseidon.tasks.reporting.skills.monthly_performance.tools.payload`). Then
  `by_label["Win Rate"] == ["Win Rate", "46.0%", "50.0%", "+4.0 pts", "+8.7%"]`. This pin passes on first run,
  by design. Prove it guards by temporarily making `sections._kpis` emit `kpi["current"]` instead of
  `d["current"]`, watching it fail, then restoring.

- [ ] **Step 2: Run them and confirm they fail for the right reason**

Run (from `backend/`): `env -u PERPLEXITY_API_KEY .venv/Scripts/python.exe -B -m pytest -p no:cacheprovider tests/test_table_part.py poseidon/tasks/data_qa/skills/metric_query/tests/test_tools.py poseidon/tasks/reporting/skills/report_lookup/tests/test_lookup.py > ../.superpowers/t1-red.txt 2>&1`
Expected: the new tests fail with `ValueError: unknown column format 'points'`, `TypeError` on `row_formats`,
an `ImportError` for `change_format`/`row_format`, or a missing `row_formats` key. The report-lookup pin passes.
Quote the failure lines in your report.

- [ ] **Step 3: Implement**

`result.py`: add `"points"` to `_TABLE_FORMATS`, and add `row_formats` validated like `formats` against
`len(rows)`. Update the docstring to describe `points` and `row_formats`. `format_parts.py`: add the two
helpers next to `column_format`, and pass `row_formats=[row_format(m) for m in spec.metrics]` in
`_metric_table_parts`. `compare_breakdown.py`: Change column uses `change_format(m)`, and prior/current keep
`column_format(m)`. `share_of_total.py`: pass `row_formats=[row_format(m) for m in selection.metrics]`.

- [ ] **Step 4: Run the targeted tests, then every gate**

From `backend/`, each to its own file, never piped:
- Targeted command from Step 2 -> all pass.
- Offline: `env -u PERPLEXITY_API_KEY .venv/Scripts/python.exe -B -m pytest -p no:cacheprovider -m 'not pg and not pdf and not router_live and not research_live'` -> expect about 2507 passed, 14 skipped, 153 deselected, 0 failed (baseline 2499 plus the new tests).
- `.venv/Scripts/python.exe -m ruff check .` -> clean.
- `.venv/Scripts/python.exe -B -m pytest -p no:cacheprovider tests/contracts -q` -> 9 passed, and `git status --short ../contracts/` empty (no regeneration expected; if anything changes, stop and report).
- pg suite, serially: `DATABASE_URL=postgresql+psycopg://poseidon:poseidon@localhost:5434/poseidon .venv/Scripts/python.exe -B -m pytest -p no:cacheprovider -m pg` -> 368 passed, 0 skipped, after updating the Metric | Value expectations. Show the failing run first, then the passing run.

- [ ] **Step 5: Commit**

`git add` only the files listed above. Message (via `git commit -F`): `feat(backend): points format for Win Rate change; row hints on Metric|Value and share tables`,
with a body and the attribution line `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`.
Run the branch checks before and after committing.

---

### Task 2: Web `TablePart` renders `"points"` and `row_formats`

**Files:**
- Modify: `web/src/ui/message-parts/registry.tsx` (`TablePayload`)
- Modify: `web/src/ui/message-parts/TablePart.tsx` (`formatCell`, cell format lookup)
- Test: `web/src/ui/message-parts/TablePart.test.tsx`

**Interfaces:**
- Consumes: the Task 1 payloads (see Task 1 Interfaces).
- Produces: `TablePayload.formats?: ("percent" | "integer" | "points" | null)[]`; `TablePayload.row_formats?: ("percent" | "integer" | "points" | null)[]`.

- [ ] **Step 1: Write the failing tests** (extend the `formatted` helper to take `row_formats` for multi-row tables, or add a sibling helper)

- `renders a points column signed, with flat for zero`: `formats ["points"...]` over `[0.04, -0.02, 0, 0.0004, -0.0004]`
  gives `+4.0 pts`, `-2.0 pts`, and `flat` three times. `+4.0 pts` is right-aligned (`text-right`).
- `applies a row hint when the column has none`: rows `[["Gross Profit", 204000], ["Win Rate", 0.46], ["Margin", 98.77]]`
  with `row_formats [null, "percent", null]` and no `formats` gives `204,000`, `46.0%` and `98.77`.
- `a non-null column hint beats the row hint; a null one falls through`: one row `[0.5, 0.25]` with
  `formats ["integer", null]` and `row_formats ["percent"]` gives `0.5` (column `integer` wins, a non-integer prints as-is) and `25.0%`.
- `share-of-total Win Rate row keeps n/a as text`: row `["Win Rate", 0.5, 0.4, "n/a"]` with `row_formats ["percent"]`
  gives `50.0%`, `40.0%`, and `n/a` without `text-right`.
- `ignores row_formats when absent or short`: two rows `[[0.5],[0.25]]` with `row_formats ["percent"]` gives `50.0%` and `0.25`.

- [ ] **Step 2: Run and confirm the failures**: `cd web && npm test -- src/ui/message-parts/TablePart.test.tsx > ../.superpowers/t2-red.txt 2>&1`. The new tests fail (`0.04` printed raw, row hint ignored). Quote them.

- [ ] **Step 3: Implement**: add the `points` branch to `formatCell` per Global Constraints. The cell format is
`formats?.[cellIndex] ?? row_formats?.[rowIndex]`. Use `??` so that only a null/undefined column entry falls
through. Widen the `TablePayload` types.

- [ ] **Step 4: Gates**: `cd web && npm test` -> about 276 passed, 15 skipped (baseline 271 plus the new tests), 0 failed.
`cd web && npx tsc --noEmit` -> clean (run `npx next typegen` first only if `LayoutProps` is missing). Prove the
precedence guard by temporarily swapping the `??` operands, watching the precedence test fail, then restoring.

- [ ] **Step 5: Commit**: `feat(web): table parts render points and row format hints`, same branch checks and attribution line.

---

### Task 3 (Fable): live check and docs

- [ ] Live check (no Bedrock): the dev router only asks for GP, so build real payloads by calling
  `compare_breakdown_parts` (WIN_RATE compare), `format_parts` (Metric | Value with GP, WIN_RATE, MARGIN) and
  `share_parts` through the backend venv. Render them with the real web `TablePart` in a throwaway harness
  page, and screenshot it. Expect `+4.0 pts` / `flat`, `46.0%` in the Win Rate row, `98.77` for Margin, and
  `n/a` in Share %. Also render one GP Metric | Value turn through the real app (dev router) to confirm it
  looks the same as before.
- [ ] Docs commit: append the 2026-12-09 rulings and the PR 3 outcome to
  `docs/superpowers/plans/2026-12-09-output-formatting-f3-f4.md`, commit the design doc and this plan, and
  refresh the CLAUDE.md verified figures from the Task 1/2 gate runs.
- [ ] Opus final whole-PR review (does not re-run suites). Then hand Carlos the PR description and wait for
  his word before `gh pr create`.
