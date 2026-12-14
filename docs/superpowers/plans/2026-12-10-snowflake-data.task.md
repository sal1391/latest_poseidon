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
- [ ] 4. PR 2: run the reconciliation, fill `docs/snowflake/DATA_BUILD_SIGNOFF.md`.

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

## Handoff prompt for the next chat (PR 2: mom-comparison reconciliation)

Paste this into a new chat once PR 1 (`feature/snowflake-data-client`) is merged:

```
You are Fable, supervising PR 2 of Poseidon's real-data work: the mom-comparison
reconciliation. You design, dispatch and review; you never write implementation code.

Repo: C:\Users\CSalgado\github\latest_poseidon (Windows 11, PowerShell; Bash tool available).
Read CLAUDE.md first; its Gotchas and Frozen surfaces are binding.

State:
- PR 1 (SnowflakeDataClient, D87) is merged into main. It runs the certified builder SQL on
  Snowflake behind DataClient, with a D54 drift check (float-tolerant), report retry and a 503.
  The Next.js chat reaches Snowflake; the legacy Vite route stays synthetic (synthetic_only flag).
- Live-verified 2026-12-14: 5 live client tests passed; total GP, Singapore volume and the
  November 2026 whole-book report matched Snowsight.
- Progress and lessons: docs/superpowers/plans/2026-12-10-snowflake-data.task.md (this file).

Plan: docs/superpowers/plans/2026-12-10-snowflake-reconciliation-pr2.md (approved 2026-12-10).
Spec: docs/superpowers/specs/2026-12-10-snowflake-data-client-design.md section 6.6.
Branch: git checkout -b feature/snowflake-reconciliation main (after pulling main).
Model split: Tasks 1-2 Sonnet, Task 3 Haiku, Task 4 Fable with Carlos; review per diff;
Opus final review. Execution: superpowers:subagent-driven-development, task by task.
mom-comparison export (read-only, outside the repo): C:\Users\CSalgado\github\mom_comparison_export

Rules:
- git rev-parse --abbrev-ref HEAD before every commit; git log --oneline main..HEAD after.
- Commit via a scratch file and git commit -F; never --no-verify.
- TDD with failing-first evidence and revert proofs; the reviewer never re-runs suites.
- Always backend/.venv/Scripts/python.exe; never pipe pytest; never ruff format; never a bare
  -m router_live or -m snowflake_live.
- Never read backend/.env; never print SNOWFLAKE_* values (the shell holds a real password);
  no real metric value, token or email in the repo, logs or test output.
- pg suite: DATABASE_URL=postgresql+psycopg://poseidon:poseidon@localhost:5434/poseidon_sdd
  (compose db on :5434 via the override file in CLAUDE.md; start Docker Desktop first).
- Live steps: one action at a time with Carlos; the sign-in tab opens in Chrome.
- gh pr create only on Carlos's word. Carlos merges in the GitHub UI.
- Commit trailer: the attribution line the session gives you.
```
