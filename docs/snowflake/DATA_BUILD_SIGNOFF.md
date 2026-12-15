# Data reconciliation: build signoff

Return this file, filled in. The steps are in `docs/snowflake/DATA_HANDOFF.md` (same folder; section numbers below refer to it). Record counts and result lines only.

## Environment

- Date: 2026-12-14
- Commit (`git rev-parse --short HEAD`): `4012126` (the commit both steps ran on)
- Operator: Carlos Salgado (sign-in), with Claude running the commands
- Months (the four months printed on the `months:` line): 2026-11, 2026-10, 2026-09, 2025-11
- Filters (`all`, and the deal-type label printed on the `filters:` line): all, deal-type

## Steps

- [x] **Step A: live client tests** (section 4; expected last line `5 passed`)
  - Last line of output: `5 passed, 1 warning in 5.68s` (the warning is the connector's own `enable_server_session_keep_alive_auto_detection` FutureWarning)
  - Pass / fail: pass

- [x] **Step B: reconciliation** (section 5; RESULT must be `PASS`)
  - Per-metric counts (copy from the stdout summary table):

    | metric | checked | matched | mismatched |
    |---|---|---|---|
    | VOLUME | 16354 | 16354 | 0 |
    | GP | 16354 | 16354 | 0 |
    | MARGIN | 16354 | 16354 | 0 |
    | NUM_WON | 16354 | 16354 | 0 |
    | NUM_INQUIRIES | 16354 | 16354 | 0 |
    | NUM_LOST | 16354 | 16354 | 0 |
    | WIN_RATE (derived from mom-comparison counts) | 6179 | 6105 | 0 |
    | WIN_RATE at the 5-inquiry cutoff (known certified-HAVING defect) | 74 | | |
    | compute_kpis re-check | 240 | 240 | 0 |
    | duplicate keys | 96 | 96 | 0 |

  - RESULT line (exactly as printed): `RESULT: PASS`
  - Pass / fail: pass
  - Known finding: certified HAVING >= 5 on FLOAT inquiries (boundary count above); fix queued for a certification PR
  - Notes:
    - Four runs on 2026-12-14. Run 1 stopped at sign-in (Snowflake 390191): the shell's
      `SNOWFLAKE_USER` is a different identity from the one signed in to the identity provider
      in the browser; runs 2-4 set `SNOWFLAKE_USER` to the operator's own SSO user for the
      command only.
    - Run 2 failed only on the counts, every difference below 1e-9: the count columns are FLOAT
      and Snowflake's summing order differs between queries. Carlos changed the count rule from
      exact equality to `|a - b| <= 0.000001`, and gave the Win Rate derivation the same
      tolerance at the 5-inquiry cutoff.
    - Run 3 then showed 74 Win Rate blanks on Poseidon's side, every one a group with exactly 5
      inquiries: the certified `HAVING SUM("#_INQUIRIES") >= 5` drops a group whose five
      inquiries sum to 4.9999999999. Carlos chose to report these on their own row (above),
      not as mismatches; the certified fix is queued for its own PR.
    - Data note: some count values are fractional on both sides (the two apps agree on them),
      although the ontology describes inquiries as one per row.

No metric values, customer names or credentials are recorded in this file.

## Sign-off

- [x] Steps A and B passed (Step B RESULT: PASS).

Signed: ____________________   Role: ____________________   Date: ____________
