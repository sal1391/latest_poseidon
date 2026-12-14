# Snowflake data client + mom-comparison reconciliation: console walkthrough progress

Durable progress file for the Snowsight steps Carlos runs, one action at a time.
Never paste a token, password or key into this file.

## Decisions so far (2026-12-10 brainstorm)

- Local auth: browser SSO (externalbrowser). Also build a token path that reads the token from an
  env var or file (how a Snowflake secret is delivered into SPCS), tested offline. Creating the
  Snowflake secret itself is deferred to the deploy PR (Carlos, 2026-12-10).
- Reconciliation baseline: full mom-comparison run (approach A): run mom-comparison's own query and
  pandas maths from its exported source (kept read-only outside the repo) beside Poseidon's
  SnowflakeDataClient, same months and filters.
- Scope: the 7 sales-view metrics (VOLUME, GP, MARGIN, NUM_WON, NUM_INQUIRIES, NUM_LOST, WIN_RATE).
  GL (MONETARY_TOTAL) is a later PR.
- Match: counts exact; tons/GP within 0.01; MARGIN and WIN_RATE within 0.0001; NULL only matches NULL.
- Certified views confirmed by Carlos: SANDBOX.MCA.MARINE_SALES_PLANNING_V and
  SANDBOX.MCA.W_MARINE_GL_SOURCE_AI, SELECT works today.
- SPCS compute pool and Snowflake Postgres: neither exists yet (deploy PR, not this one).

## Steps

- [x] 1. Find the mom-comparison Streamlit app (done by Claude via `snow sql -c WFS`, SSO).
- [x] 2. Export its source, read-only, to `C:\Users\CSalgado\github\mom_comparison_export`
      (24 code/doc files from the `live` copy; `secrets.toml`, images and `uv.lock` deliberately
      NOT downloaded).
- [x] 3. PR 1 live walkthrough (2026-12-14): the 5 live client tests passed; the backend ran on
      Snowflake (externalbrowser, role `CDP_SF_MCA_SANDBOX`); three figures matched Snowsight
      (Carlos checked): total GP for November 2026, Singapore (`LOC_NM = 'SINGAPORE'`) volume for
      November 2026, and the November 2026 whole-book report (no drift, totals reconciled to the
      cent). The chat ran on the stub router, which ignores metric and port; the AI will be
      Snowflake's (Cortex REST, D40) and its first live run is in the deploy PR (Carlos).
- [x] 4. PR 2 (2026-12-14): the reconciliation PASSED at `4012126` (run 4 of 4) and Step A's 5 live
      client tests passed; `docs/snowflake/DATA_BUILD_SIGNOFF.md` filled (counts only), D88 logged.
      Carlos changed the count rule to `|a - b| <= 0.000001` (FLOAT counts) and chose a visible
      row for the 74 Win Rate blanks at exactly 5 inquiries (certified HAVING defect, fix queued).

## Recorded results

- mom-comparison app: `SANDBOX.MCA.MOM_COMPARISON`, owner role `CDP_SF_MCA_SANDBOX`,
  warehouse `MCA_WH`, main file `app/main.py`. Published version$1 is only the Snowflake example
  template; the real code is in `snow://streamlit/SANDBOX.MCA.MOM_COMPARISON/versions/live/`.
- Local CLI connection: `WFS` in `~/.snowflake/connections.toml` (account `wfs.us-east-1`,
  authenticator `externalbrowser`).
- Design: `docs/superpowers/specs/2026-12-10-snowflake-data-client-design.md`.
- Walkthrough lessons (PR 1):
  - The live tests need `DATABASE_URL` when `POSEIDON_ENV_FILE=` is blank.
  - The sign-in tab opens in the Windows default browser (Chrome).
  - A cold sign-in inside a chat turn waits up to 120 s, silently.
  - The local database `poseidon` (5434) predates Drizzle and lacks `report_run`; use
    `poseidon_sdd` (migrated and seeded) for a host-run backend.
  - In this shell the backend runs `llm_mode=stub` unless `LLM_MODE=live` is set.
- Walkthrough lessons (PR 2):
  - This shell's `SNOWFLAKE_USER` is a different identity from the browser SSO user: an
    `externalbrowser` run fails with 390191. Set `SNOWFLAKE_USER` to the `WFS` connection's user
    for the command (never print it).
  - The count columns are FLOAT: two queries over the same rows differ by ~1e-9. Exact equality
    on counts is wrong; the certified `HAVING SUM("#_INQUIRIES") >= 5` drops some groups of exactly
    5 for the same reason (real defect, next PR).
  - Some count values are fractional on both sides, although the ontology says inquiries are one
    per row (data note for Carlos).
  - One run is ~150 queries and ~3 minutes after sign-in; the harness's own connection may
    reuse the cached sign-in.

## Handoff prompt for the next chat (PR 3: certified Win Rate HAVING fix)

Paste this into a new chat once PR 2 (`feature/snowflake-reconciliation`) is merged:

```
You are Fable, supervising PR 3 of Poseidon's real-data work: the certified Win Rate HAVING fix.
You design, dispatch and review; you never write implementation code.

Repo: C:\Users\CSalgado\github\latest_poseidon (Windows 11, PowerShell; Bash tool available).
Read CLAUDE.md first; its Gotchas and Frozen surfaces are binding. This PR touches a FROZEN
surface (the query builder's certified SQL), so it starts with superpowers:brainstorming and a
plan Carlos approves; contracts and snapshots change only with a reviewed diff.

State:
- PR 1 (SnowflakeDataClient, D87) and PR 2 (mom-comparison reconciliation, D88) are merged.
  The reconciliation PASSED on 2026-12-14 (docs/snowflake/DATA_BUILD_SIGNOFF.md).
- The defect: `HAVING SUM("#_INQUIRIES") >= 5` (query_builder `_SMALL_SAMPLE_HAVING`) runs on a
  FLOAT column, so a group of exactly 5 inquiries can sum to 4.9999999999 and lose its Win Rate.
  74 such groups in the reconciliation grid; the harness reports them on the row "WIN_RATE at the
  5-inquiry cutoff (known certified-HAVING defect)".
- Questions for Carlos in brainstorming: the fix shape (e.g. ROUND(SUM(...), 6) >= 5 vs a small
  epsilon) on both dialects; whether WIN_RATE's NULLIF/division also needs it; what the
  ontology rule text says after certification; whether the reconciliation then drops the
  boundary row (expected: count 0, row kept as a regression guard).
- Progress and lessons: docs/superpowers/plans/2026-12-10-snowflake-data.task.md (this file).

Branch: git checkout -b fix/win-rate-having-float main (after pulling main).
Model split: decided in the plan (default: Sonnet implements, Fable reviews, Opus final review).
Live check: rerun the reconciliation (docs/snowflake/DATA_HANDOFF.md) with Carlos; expect the
boundary row at 0 and RESULT: PASS.

Rules:
- git rev-parse --abbrev-ref HEAD before every commit; git log --oneline main..HEAD after.
- Commit via a scratch file and git commit -F; never --no-verify.
- TDD with failing-first evidence and revert proofs; the reviewer never re-runs suites.
- Always backend/.venv/Scripts/python.exe; never pipe pytest; never ruff format; never a bare
  -m router_live or -m snowflake_live.
- Never read backend/.env; never print SNOWFLAKE_* values; set SNOWFLAKE_USER to the WFS
  connection's user for live commands (CLAUDE.md gotcha).
- No real metric value, token or email in the repo, logs or test output.
- pg suite: DATABASE_URL=postgresql+psycopg://poseidon:poseidon@localhost:5434/poseidon_sdd.
- gh pr create only on Carlos's word. Carlos merges in the GitHub UI.
```
