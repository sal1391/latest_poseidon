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

- [x] 5. PR 3 (2026-12-15): certified Win Rate guard is now
      `HAVING CAST(SUM("#_INQUIRIES") AS NUMERIC(38,6)) >= 5` (D89, Carlos certified the ontology
      rule text). Live rerun at `2b34a3e`: RESULT: PASS, cutoff row 0, WIN_RATE 6179/6179.
      Carlos to mirror the new ontology rule line into the WFS workspace.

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

- Walkthrough lessons (PR 3):
  - The live reconciliation needs `DATABASE_URL` in the shell (any valid DSN; it never touches
    Postgres). Without it the run exits 2 with `cannot build Settings (ValidationError)` before
    sign-in. The CLAUDE.md command now sets it.
  - Python 3.12+ `sum()` of floats is compensated (0.1 x 50 is exactly 5.0), so a test that proves
    SQL float noise must ask the database for its own SUM, not Python.
  - Docker Desktop may be stopped at session start; `infra-db-1` (5434) then needs `docker start`.
  - The grid's checked count can move by a group between days (16354 -> 16353): live data changes.

## Handoff prompt for the next chat (SPCS + Snowflake Postgres deploy)

Paste this into a new chat once PR 3 (`fix/win-rate-having-float`) is merged:

```
You are Fable, supervising the next phase of Poseidon's path to a first real deployment: the SPCS +
Snowflake Postgres deploy. You design, dispatch and review; you never write implementation code.

Repo: C:\Users\CSalgado\github\latest_poseidon (Windows 11, PowerShell; Bash tool available).
Read CLAUDE.md first; its Gotchas and Frozen surfaces are binding. Read
docs/architecture/07-infrastructure.md (sections 3-6) and the decision log in
docs/architecture/00-overview.md (D20, D22, D40, D68, D79, D84, D87-D89) before proposing anything.

State:
- Real data is done: PR 1 (SnowflakeDataClient, D87), PR 2 (mom-comparison reconciliation, D88)
  and PR 3 (float-safe certified Win Rate guard, D89) are merged. The reconciliation PASSED on
  2026-12-15 with the cutoff row at 0 (docs/snowflake/DATA_BUILD_SIGNOFF.md).
- Nothing is deployed. The app's AI is Snowflake Cortex over the REST Messages endpoint (D40, D79;
  Carlos, 2026-12-14: never Bedrock); its first live run belongs to this phase.
- Known from Carlos (2026-12-10): compute pools exist (shared CP_SHARED_CPU_X64_S is the likely
  home; USAGE for a Poseidon service unconfirmed); a Snowflake Postgres instance exists in AWS
  us-east-1 (hostname kept out of notes). Open: Poseidon's database/user on that instance; whether
  its backups meet RPO 24h / RTO next business day; the Snowflake secret for the data token
  (deferred from PR 1).
- Carlos owes: mirroring the D89 ontology rule line into the WFS workspace.
- Progress and lessons: docs/superpowers/plans/2026-12-10-snowflake-data.task.md.

How to start: superpowers:brainstorming. This is a project, not a small change: batch 3-4 sharp
multiple-choice questions (recommendation first) on scope and order (image registry, service
spec, secrets, Postgres roles and RLS on Snowflake Postgres, Cortex live smoke, backup/restore
rehearsal), and split it into PRs that each end in something Carlos can click. Any Snowsight or
console step is a one-action-at-a-time walkthrough with a durable .task.md file (Carlos's global
rule). Plan reviewed and approved before any dispatch.

Branch: branch from main explicitly once the first PR is planned (git checkout -b <name> main).
Model split: decided in each plan (default: Sonnet implements, Fable reviews, Opus final review;
Haiku when the plan carries the complete text).

Rules:
- git rev-parse --abbrev-ref HEAD before every commit; git log --oneline main..HEAD after.
- Commit via a scratch file and git commit -F; never --no-verify.
- TDD with failing-first evidence and revert proofs; the reviewer never re-runs suites.
- Always backend/.venv/Scripts/python.exe; never pipe pytest; never ruff format; never a bare
  -m router_live or -m snowflake_live.
- Never read backend/.env; never print SNOWFLAKE_* values or tokens; set SNOWFLAKE_USER to the WFS
  connection's user for live commands; live reconciliation also needs DATABASE_URL (any DSN).
- No real metric value, token, hostname or email in the repo, logs or test output.
- pg suite: DATABASE_URL=postgresql+psycopg://poseidon:poseidon@localhost:5434/poseidon_sdd
  (docker start infra-db-1 if Docker Desktop was stopped).
- gh pr create and any Snowflake object creation only on Carlos's word. Carlos merges in the
  GitHub UI.
```
