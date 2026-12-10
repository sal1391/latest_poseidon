# Win Rate precision in chat tables (short design)

**Date:** 2026-12-09. **Status:** approved by Carlos 2026-12-09.

## Intent
Chat prints Win Rate from a 0-1 fraction the backend rounds to 2dp, so every cell reads "46.0%"
and a compare-table change under half a point rounds to 0.00 and prints "flat" (the known
limitation PR #23 shipped with). The report already shows "46.3%" / "+0.3 pts". Make chat agree.

## Goals / non-goals
- Goal: WIN_RATE leaves metric_query at 3dp, so the web's existing 1dp percent shows the real
  tenth of a point, and a change reads "flat" only below 0.05 pt.
- Non-goal: any web change (the web already prints `value * 100` to 1dp, and "points" to 1dp).
- Non-goal: MARGIN (dollars per unit, not a fraction; stays 2dp). Every other metric stays 0dp.
- Non-goal: the brief (its six metrics exclude WIN_RATE; its own `_round` is untouched) and the
  report (prints its own display strings).
- Non-goal: the relative "%" column beside a Win Rate change (Carlos: leave it; revisit in the UI
  polish pass if it confuses anyone).
- Anti-goal: touching the certified metric formulas or the query builder. This is display
  rounding of an already-computed value only.

## Approaches
1. **Round WIN_RATE to 3dp in metric_query's `_round` (picked).** One function feeds the grid,
   breakdown, compare, frame and share tables, so one change covers every chat surface.
2. Send unrounded WIN_RATE and let the web round. Rejected: the payload would carry float noise
   (0.46333333) into the run log, contracts and the LLM synthesis facts.
3. Have the backend send a display string. Rejected: the table contract carries numbers plus
   format hints (D85); strings would bypass that.

## Decided
- `format_parts._round`: WIN_RATE -> `round(value, 3)`; MARGIN -> `round(value, 2)`; others ->
  `round(value)`; `None` passes through. Docstring updated to say so.
- Contracts: `contracts/turns` is expected unchanged (WIN_RATE appears only in
  `report_turn.json`, which does not use this path). Verified by running `tests/contracts`, not
  assumed; any change is regenerated with `POSEIDON_UPDATE_CONTRACTS=1` in the same commit.
- Review: Sonnet implements, Fable reviews, Opus does a final whole-PR review (Carlos's pick).

## Left to the builder
- Which existing test expectations move from 2dp to 3dp, and the new failing-first tests (a
  3dp grid value, and a sub-half-point compare change that is no longer 0).
