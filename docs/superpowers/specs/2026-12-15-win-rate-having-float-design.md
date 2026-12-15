# Win Rate small-sample guard on a FLOAT column — short design (PR 3)

Date: 2026-12-15. Status: approved decisions from brainstorming; awaiting Carlos's approval of this doc.
Size: a small change (one certified constant, its tests, its rule text, the reconciliation row).

## Intent

The certified Win Rate guard `HAVING SUM("#_INQUIRIES") >= 5` runs on a FLOAT column. On real
Snowflake data a group of exactly 5 inquiries can sum to 4.9999999999 and lose its Win Rate: 74 such
groups in the 2026-12-14 reconciliation grid (D88). The fix makes the guard mean what it says, "at
least 5 inquiries", so the sales team never loses a real Win Rate to float noise. Success: the
reconciliation rerun shows the cutoff row at 0 and `RESULT: PASS`.

## Goals / non-goals / anti-goals

- Goal: groups whose inquiry sum is 5 within float noise keep their Win Rate, on both dialects.
- Goal: the reconciliation keeps a guard so the defect cannot return silently.
- Non-goal: changing the WIN_RATE formula, any other certified metric, or the frame query's refusal
  of WIN_RATE. Non-goal: the pre-existing behaviour that the guard drops a single-aggregate row.
- Anti-goal: letting genuinely-below-5 groups through. Some real counts are fractional (PR 2 data
  note), so rounding to a whole number is out: 4.6 must still fail the guard.

## Approaches considered (Carlos picked A, 2026-12-15)

- **A. Round, then compare: `HAVING CAST(SUM("#_INQUIRIES") AS NUMERIC(38,6)) >= 5`.** Chosen. One
  text for both dialects, still reads as "5", rounds away noise below 6 decimals, keeps fractional
  counts honest.
- B. Tolerance literal: `SUM("#_INQUIRIES") >= 4.999999`. Matches the reconciliation's 1e-6 exactly,
  but puts an odd-looking number in a certified rule.
- C. `ROUND(SUM(...)) >= 5`. Rejected: lets a 4.6-inquiry group through.
- Rejected form from the handoff: `ROUND(SUM(...), 6)`. Postgres has no `round(double precision,
  integer)`, so it would need a dialect split; the CAST form avoids one.

## Decisions (Carlos, 2026-12-15)

1. **Guard text** becomes `HAVING CAST(SUM("#_INQUIRIES") AS NUMERIC(38,6)) >= 5`, identical on
   `postgres` and `snowflake`. It stays one constant, `_SMALL_SAMPLE_HAVING` in
   `backend/poseidon/core/data/query_builder.py`.
2. **WIN_RATE's division is unchanged**: `SUM("#_FIXTURES") / NULLIF(SUM("#_INQUIRIES"), 0)`. The
   guard always accompanies it (metric and breakdown queries; the frame query refuses WIN_RATE), so
   a near-zero denominator never reaches a user. The builder comment says so.
3. **Ontology rule text** for WIN_RATE in `ontology/ontology.yml` is rewritten to the float-safe
   form, certified by Carlos in this PR (commit message and decision log say so). Carlos mirrors
   the same line into the WFS workspace himself so the vendored file does not fork.
4. **Reconciliation cutoff row** stays as a regression guard. Its label drops "known
   certified-HAVING defect"; any count above 0 now makes the run `RESULT: FAIL`.

## Constraints

- Frozen surface: the change to certified SQL lands with its snapshot-test diff reviewed in the same
  commit. No `contracts/turns` change is expected (nothing there carries the guard text); if the
  contracts suite says otherwise, stop and report.
- Prove it by breaking it: a test that runs the guard expression on Postgres over FLOAT values whose
  plain sum is below 5 but within noise of it must fail with the old text and pass with the new one
  (pg-marked). The Snowflake side is proven by the live reconciliation rerun with Carlos.
- Synthetic data is unaffected (its inquiries are exactly 1.0); the offline and pg suites should
  otherwise move only by the new and changed tests.

## Calls made in writing this up (Fable)

- The reconciliation's mom-side cutoff stays `5 - 0.000001`. The new guard's effective cutoff is
  4.9999995 (6-decimal rounding), so a sum between 4.999999 and 4.9999995 would show as a cutoff
  case and fail. Observed noise is about 1e-9, so this gap is theoretical; aligning them is not
  worth a second tolerance constant.
- That Snowflake's `CAST(FLOAT AS NUMBER(38,6))` rounds, rather than truncates, is checked by the
  live rerun, not asserted here. If it truncated, 4.9999999999 would become 4.999999 and the cutoff
  row would stay above 0, so the rerun catches it.

## Touch list

- `backend/poseidon/core/data/query_builder.py`: the constant and its comment.
- `backend/tests/test_query_builder_snapshots.py`: the two pinned HAVING strings (postgres and
  snowflake metric/breakdown cases), plus the new pg-marked semantics test (file placement is the
  builder's call).
- `ontology/ontology.yml`: the WIN_RATE `rule:` line.
- `docs/architecture/04-data-ontology.md`: the guard text.
- `docs/architecture/00-overview.md`: a new decision D89 (revises D88's cutoff-row handling).
- `backend/poseidon/scripts/reconcile/run.py` (+ its tests): row label, boundary count > 0 is FAIL.
- `docs/snowflake/DATA_HANDOFF.md`: the cutoff-row paragraph and sample output.
- Docstring mentions of the guard (`synthetic_client.py`, `_shaping.py`, `fetch_metrics.py`) only
  where they quote the old text.

## Left to the builder

- Exact wording of the comments and the new row label.
- Where the pg semantics test lives and which FLOAT values it uses (they must demonstrably sum
  below 5 under plain `SUM ... >= 5` on Postgres).
- How the FAIL line reports boundary cases (it must hold counts only, no values).
