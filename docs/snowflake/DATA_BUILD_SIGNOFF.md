# Data reconciliation: build signoff

Return this file, filled in. The steps are in `docs/snowflake/DATA_HANDOFF.md` (same folder; section numbers below refer to it). Record counts and result lines only.

## Environment

- Date:
- Commit (`git rev-parse --short HEAD`):
- Operator:
- Months (the four months printed on the `months:` line):
- Filters (`all`, and the deal-type label printed on the `filters:` line):

## Steps

- [ ] **Step A: live client tests** (section 4; expected last line `5 passed`)
  - Last line of output:
  - Pass / fail:

- [ ] **Step B: reconciliation** (section 5; RESULT must be `PASS`)
  - Per-metric counts (copy from the stdout summary table):

    | metric | checked | matched | mismatched |
    |---|---|---|---|
    | VOLUME | | | |
    | GP | | | |
    | MARGIN | | | |
    | NUM_WON | | | |
    | NUM_INQUIRIES | | | |
    | NUM_LOST | | | |
    | WIN_RATE (derived from mom-comparison counts) | | | |
    | WIN_RATE at the 5-inquiry cutoff (known certified-HAVING defect) | (count) | | |
    | compute_kpis re-check | | | |
    | duplicate keys | | | |

  - RESULT line (exactly as printed):
  - Pass / fail:
  - Known finding: certified HAVING >= 5 on FLOAT inquiries (boundary count above); fix queued for a certification PR
  - Notes:

No metric values, customer names or credentials are recorded in this file.

## Sign-off

- [ ] Steps A and B passed (Step B RESULT: PASS).

Signed: ____________________   Role: ____________________   Date: ____________
