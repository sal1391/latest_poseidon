# Win Rate precision in chat tables - Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Chat shows Win Rate as "46.3%" and a sub-half-point change as "+0.3 pts", matching the monthly
report, by sending WIN_RATE out of metric_query at 3dp instead of 2dp.

**Architecture:** One rounding helper, `_round` in `metric_query/tools/format_parts.py`, feeds every chat
surface that carries WIN_RATE (grid, breakdown, compare, Metric | Value, share-of-total). WIN_RATE moves to
3dp there; MARGIN stays 2dp; everything else stays 0dp. The web is unchanged: it already prints
`value * 100` to 1dp for `"percent"` and `"points"`.

**Tech Stack:** Python 3.14 backend (pytest, ruff). No web code changes.

**Spec:** `docs/superpowers/specs/2026-12-09-win-rate-precision-design.md`

**Model split:** Sonnet implements Task 1. Fable reviews the diff. Opus does the final whole-PR review
(Carlos's pick). Fable does Task 0 (environment) and Task 2 (live check and docs). Escalate the worker to
Opus only after 2-3 real attempts. No Haiku task: the test edits need reading, not transcription.

**Branch:** `fix/win-rate-precision` (already created from main d501f34). Before every commit run
`git rev-parse --abbrev-ref HEAD` (must print `fix/win-rate-precision`). After committing run
`git log --oneline main..HEAD` (must show only this PR's commits). If either check fails, stop and report.
Commit via a scratch file and `git commit -F`. Never `--no-verify`.

## Global Constraints

- WIN_RATE leaves metric_query at 3dp: `round(value, 3)`. MARGIN stays `round(value, 2)`. Every other metric
  stays `round(value)` (an int). `None` passes through unchanged.
- No other file's rounding changes: the brief's own `_round` (`existing_customer_brief/skill.py`), the report,
  and `core/analytics/mom.py` are untouched.
- The table-part contract does not change: same keys, same format hints; only WIN_RATE numbers gain a digit.
- `contracts/turns` is expected unchanged. If `tests/contracts` changes anything, stop and report (do not
  regenerate on your own).
- Out of scope: web code, the relative "%" column, header alignment, the legacy Vite `frontend/`.
- Rules: never a bare `python` (always `.venv/Scripts/python.exe`); never pipe pytest (redirect to a file,
  then read it); never `ruff format`; never `-m router_live`; full marker exclusion and
  `env -u PERPLEXITY_API_KEY` on the offline run; the pg suite runs serially. Use the Bash tool.

## Review Focus

- A Win Rate change below 0.05 pt (for example 0.0004) still rounds to 0.0 and the web prints "flat". That
  is intended; the new compare test pins a 0.34-point change, which must survive as 0.003.
- MARGIN must not pick up the third digit: the existing expectations `50.04` and `98.77` stay as they are.
- A WIN_RATE of `None` (no rows) must stay `None`, never `0`. Pinned in the new `_round` test.
- The relative "%" cell (`_pct`) is computed from unrounded values, so it must not move: `8.7` in
  `test_compare_breakdown_win_rate_change_is_points` stays `8.7`.
- The LLM synthesis facts and run log now carry `0.463` instead of `0.46`. That is acceptable and needs
  no test. The reviewer should confirm nothing parses these values back as 2dp.

---

### Task 0 (Fable): recreate the pg database

- [ ] Port-override file in the scratchpad containing exactly
  `services:\n  db:\n    ports: !override ["5434:5432"]`, then
  `docker compose -p poseidon-wr -f infra/docker-compose.yml -f <override> up -d db`.
- [ ] Migrate from the host: `cd web && DRIZZLE_DATABASE_URL=postgresql://poseidon:poseidon@localhost:5434/poseidon npx drizzle-kit migrate`
  (five migrations, 0000-0004).
- [ ] Seed: `cd backend && DATABASE_URL=postgresql+psycopg://poseidon:poseidon@localhost:5434/poseidon .venv/Scripts/python.exe -B -m poseidon.scripts.seed_synthetic`.
- [ ] Baseline pg run on main's code (this branch has no code changes yet) -> 368 passed, 0 skipped.

---

### Task 1: WIN_RATE at 3dp in metric_query's `_round`

**Files:**
- Modify: `backend/poseidon/tasks/data_qa/skills/metric_query/tools/format_parts.py:119-126` (`_round` and its docstring)
- Test: `backend/poseidon/tasks/data_qa/skills/metric_query/tests/test_tools.py`

**Interfaces:**
- Consumes: nothing new.
- Produces: `_round(metric: str, value: float | None) -> float | int | None`. The signature is unchanged and
  it still returns `None` for `None`. Only WIN_RATE's precision changes.

- [ ] **Step 1: Write the failing tests** (add `_round` to the existing `format_parts` import)

```python
def test_round_keeps_win_rate_at_three_places():
    assert _round("WIN_RATE", 0.4567) == 0.457
    assert _round("WIN_RATE", None) is None
    assert _round("MARGIN", 98.766) == 98.77
    assert _round("GP", 204000.4) == 204000


def test_compare_breakdown_win_rate_sub_half_point_change_survives():
    # 0.46 -> 0.4634 is +0.34 pt: at 2dp the Change cell was 0.0 ("flat").
    spec_c = replace(_breakdown_spec(APRIL), metrics=("WIN_RATE",))
    spec_p = replace(_breakdown_spec(PRIOR_APRIL), metrics=("WIN_RATE",))
    prior = _result([BreakdownRow(key="A", values={"WIN_RATE": 0.46})])
    current = _result([BreakdownRow(key="A", values={"WIN_RATE": 0.4634})])
    parts, _ = compare_breakdown_parts(spec_c, current, spec_p, prior, SETTINGS, 5)
    assert parts[0]["payload"]["rows"] == [["A", 0.46, 0.463, 0.003, 0.7]]


def test_metric_grid_win_rate_keeps_three_places():
    spec = replace(_METRIC_SPEC, metrics=("WIN_RATE",))
    result = MetricResult(entity=SALES, period=APRIL, values={"WIN_RATE": 0.4634})
    compare_result = MetricResult(entity=SALES, period=PRIOR_APRIL, values={"WIN_RATE": 0.4567})
    parts, _ = format_parts(
        spec, result, SETTINGS, compare_period=PRIOR_APRIL, compare_result=compare_result
    )
    (metric,) = parts[0]["payload"]["metrics"]
    assert (metric["a"], metric["b"]) == (0.463, 0.457)
```

Update these existing expectations to 3dp:
- `test_format_parts_margin_and_win_rate_use_the_display_override`: rows become
  `[["Margin", 50.04], ["Win Rate", 0.612]]`. The docstring's last sentence becomes "Values round to 2dp
  (MARGIN) and 3dp (WIN_RATE)."
- `test_breakdown_table_win_rate_column_is_percent`: row becomes `["Northstar Lines", 0.457, 10]`.
- `test_metric_value_table_row_formats_mark_win_rate_only`: rows become
  `[["Gross Profit", 204000], ["Win Rate", 0.457], ["Margin", 98.77]]`.
- Leave `test_compare_breakdown_win_rate_change_is_points` and `test_share_of_total_win_rate_row_is_percent_share_na`
  as they are. Their values (0.46, 0.5, 0.04, 0.4) are the same at 3dp. If either fails, stop and report.

- [ ] **Step 2: Run and confirm the failures**

From `backend/`:
`.venv/Scripts/python.exe -B -m pytest -p no:cacheprovider poseidon/tasks/data_qa/skills/metric_query/tests/test_tools.py > ../.superpowers/wr-red.txt 2>&1`
Expected: the three new tests and the three updated tests fail, each on a 2dp value
(`0.46 != 0.457`, `0.0 != 0.003`, `0.61 != 0.612`). Quote the assertion lines in the report and explain
why each failure is the right one.

- [ ] **Step 3: Implement** in `_round`: WIN_RATE gets 3 places, MARGIN 2, the rest 0. Rewrite the docstring
  to say exactly that, plus one clause on why: the web prints WIN_RATE times 100 to 1dp, so it needs 3dp to
  show the tenth of a point. Leave `_RATIO_METRICS` and its other uses alone, unless `_round` was its only
  reader. If so, say so in the report and keep it anyway.

- [ ] **Step 4: Targeted run, revert proof, then every gate** (each to its own file, never piped)

- Targeted command from Step 2 -> all pass.
- Revert proof: temporarily make WIN_RATE round to 2 again, re-run the targeted file, and confirm the three
  new tests fail. Then restore and re-run green. Quote both runs.
- Offline: `env -u PERPLEXITY_API_KEY .venv/Scripts/python.exe -B -m pytest -p no:cacheprovider -m 'not pg and not pdf and not router_live and not research_live'`
  -> expect 2511 passed, 14 skipped, 153 deselected, 0 failed (baseline 2508 plus 3).
- `.venv/Scripts/python.exe -m ruff check .` -> clean.
- `.venv/Scripts/python.exe -B -m pytest -p no:cacheprovider tests/contracts -q` -> 9 passed, and
  `git status --short ../contracts/` empty.
- pg suite, serially: `DATABASE_URL=postgresql+psycopg://poseidon:poseidon@localhost:5434/poseidon .venv/Scripts/python.exe -B -m pytest -p no:cacheprovider -m pg`
  -> 368 passed, 0 skipped. If anything fails, stop and report (none is expected: the dev router asks only for GP).

- [ ] **Step 5: Commit**

`git add` only the two files above. Message via `git commit -F`:
`fix(backend): send Win Rate at 3dp so chat shows tenths of a point`, with a short body and the attribution
line `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`. Run the branch checks before and after.

---

### Task 2 (Fable): live check and docs

- [ ] Live check (no Bedrock): build real payloads through the backend venv. Use `compare_breakdown_parts`
  with WIN_RATE 0.46 -> 0.4634 and 0.46 -> 0.50, `format_parts` for a Metric | Value table with GP, WIN_RATE
  and MARGIN, and `format_parts` for a grid with WIN_RATE. Render them with the real web `TablePart` and
  `MetricGridPart` in a throwaway page under `web/src/app/`, run with
  `DRIZZLE_DATABASE_URL=postgresql://poseidon:poseidon@localhost:5434/poseidon POSEIDON_INTERNAL_TOKEN=dev-internal-token npx next dev -p 3100`,
  and screenshot it. Expect "46.3%", "+0.3 pts", "+4.0 pts" and "98.77". Delete the page afterwards and
  confirm `git status` is clean of it.
- [ ] Docs commit: this plan and the design doc; a D86 row in `docs/architecture/00-overview.md`'s decision
  log ("metric_query sends WIN_RATE at 3dp; resolves the sub-half-point 'flat' limitation noted under D85");
  a closing note under "PR 3 outcome" in `docs/superpowers/plans/2026-12-09-output-formatting-f3-f4.md`; and
  the CLAUDE.md verified figures from Task 1's gate runs.
- [ ] Opus final whole-PR review (does not re-run suites). Then hand Carlos the PR description and wait for
  his word before `gh pr create`.
