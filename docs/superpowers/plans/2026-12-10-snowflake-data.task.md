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
- [ ] 3. PR 1 live walkthrough (after the build): host-run backend on Snowflake, chat check.
- [ ] 4. PR 2: run the reconciliation, fill `docs/snowflake/DATA_BUILD_SIGNOFF.md`.

## Recorded results

- mom-comparison app: `SANDBOX.MCA.MOM_COMPARISON`, owner role `CDP_SF_MCA_SANDBOX`,
  warehouse `MCA_WH`, main file `app/main.py`. Published version$1 is only the Snowflake example
  template; the real code is in `snow://streamlit/SANDBOX.MCA.MOM_COMPARISON/versions/live/`.
- Local CLI connection: `WFS` in `~/.snowflake/connections.toml` (account `wfs.us-east-1`,
  authenticator `externalbrowser`).
- Design: `docs/superpowers/specs/2026-12-10-snowflake-data-client-design.md`.
