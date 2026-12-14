# Data reconciliation: runbook

You do not need to have opened this repository before. Follow the steps in order, record the result in `DATA_BUILD_SIGNOFF.md` (same folder), and return that file. The commands are PowerShell (Windows 11). Run them from the folder named in each step.

## 1. What this proves and who runs it

Poseidon is a chat app for marine fuel sales. Its numbers come from Snowflake through its `SnowflakeDataClient`. A second app, mom-comparison, computes similar figures with its own maths. This reconciliation checks that the two agree.

It proves **mom-comparison's maths on the SQL its prompt asks for**. The script renders, as fixed text, the SQL that mom-comparison's `_build_sql_prompt` instructs the model to write. It runs that SQL through mom-comparison's own `execute_query` guard, and compares the result, and mom-comparison's own `_compute_kpis` totals, with Poseidon's `SnowflakeDataClient` cell by cell.

It does **not** prove what any one past LLM-written query returned. No past query is replayed.

WIN_RATE has no mom-comparison column. Its baseline is derived from mom-comparison's WON and INQUIRIES counts with the certified rule (no value when INQUIRIES is below 5; INQUIRIES within 0.000001 of 5 counts as 5, so float noise cannot flip the cutoff). So WIN_RATE is not independent of those counts.

Nothing here writes to Snowflake. Every statement passes a SELECT/WITH-only guard.

The operator runs this on the Windows machine and signs in to Snowflake through the browser (SSO).

## 2. Prerequisites

1. Windows PowerShell, the repository cloned, and the Python environment at `backend/.venv` (setup is in `backend/README.md`).
2. The `[reconcile]` extra installed into that environment. From the repository root:

   ```powershell
   cd C:\Users\CSalgado\github\latest_poseidon
   uv pip install --python backend/.venv/Scripts/python.exe -e "backend[dev,reconcile]"
   ```

   Expected: the install finishes without an error.

3. The Snowflake settings from PR 1, read from `backend/.env` or from the shell: `DATA_BACKEND=snowflake`, `SNOWFLAKE_ACCOUNT`, `SNOWFLAKE_USER`, `SNOWFLAKE_WAREHOUSE`, optionally `SNOWFLAKE_ROLE`, `SNOWFLAKE_AUTHENTICATOR` (default `externalbrowser`, browser SSO), and `DATABASE_URL`. The settings require `DATABASE_URL`, but the reconciliation never touches Postgres. For the full Snowflake settings list, see `docs/architecture/07-infrastructure.md`, section 6. Never paste any of these values into chat or into the sign-off.
4. `MOM_COMPARISON_PATH` set to the export folder `C:\Users\CSalgado\github\mom_comparison_export`. The script refuses to run without it (see section 5).
5. `DEPLOY_MODE` unset or set to `local`. The loader refuses any other value. Check it with:

   ```powershell
   $env:DEPLOY_MODE
   ```

   Expected: a blank line, or `local`.

## 3. Refreshing the export (only when mom-comparison's code changed)

Skip this section unless mom-comparison's code has changed since the export was last refreshed. It uses the Snowflake CLI with the `WFS` connection (`~/.snowflake/connections.toml`, browser SSO).

Step 3.1: list the files in the live version.

```powershell
snow sql -c WFS -q "LIST 'snow://streamlit/SANDBOX.MCA.MOM_COMPARISON/versions/live/'"
```

Expected: a list of file paths under the live version.

Step 3.2: download each code or doc file you need. One `GET` per file, for example:

```powershell
snow sql -c WFS -q "GET 'snow://streamlit/SANDBOX.MCA.MOM_COMPARISON/versions/live/app/agent.py' 'file://C:/Users/CSalgado/github/mom_comparison_export/app/'"
```

Expected: the file appears in the export folder.

Rules: never download `secrets.toml`. The export folder stays outside the repository and is read-only.

## 4. Step A: the live client tests

From `backend/`:

```powershell
cd C:\Users\CSalgado\github\latest_poseidon\backend
$env:POSEIDON_SNOWFLAKE_LIVE = "1"
.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -m snowflake_live tests/test_snowflake_client_live.py
Remove-Item Env:POSEIDON_SNOWFLAKE_LIVE
```

**Expected last line:** `5 passed`.

A browser sign-in tab opens (the Windows default browser). A cold sign-in waits up to 120 seconds with no visible progress. Always name the test file as shown. Never run `-m snowflake_live` without a file.

## 5. Step B: the reconciliation

From `backend/`:

```powershell
cd C:\Users\CSalgado\github\latest_poseidon\backend
$env:MOM_COMPARISON_PATH = "C:\Users\CSalgado\github\mom_comparison_export"
$env:DATA_BACKEND = "snowflake"
.venv\Scripts\python.exe -m poseidon.scripts.reconcile_mom_comparison
```

`DATA_BACKEND` set in the shell overrides `backend/.env` for this window only.

Optional: `--out-dir DIR` sets the folder for the output files. The default is the `poseidon\reconcile` folder under `$env:LOCALAPPDATA`. A folder inside the repository is refused.

The run may open up to two sign-in tabs, one per connection. The script holds its own connection for the baseline SQL on purpose, so that SQL never passes through the app.

Right after the run, check the exit code:

```powershell
$LASTEXITCODE
```

| Exit code | Meaning |
|---|---|
| `0` | PASS: every checked cell matched. |
| `1` | FAIL: at least one mismatch. |
| `2` | Setup problem, or the run stopped part way. |

A setup problem prints one line on stderr that names what is missing. For example, a missing extra prints `install the reconcile extra`. If that appears, go back to section 2, step 2.

A run that stops part way (a Snowflake error, for example) prints one stderr line in this form:

    RESULT: ERROR (<ExceptionType>[ errno <n>], detail in <path>)

The full message is in the `reconcile-error-<timestamp>.txt` file in the out-dir. That file may quote data. Open it locally only, and never paste it.

The stdout of a normal run looks like this. The script itself prints counts only, never a value or a customer or port name; the Snowflake connector may print its own sign-in messages (such as a login URL line) or warnings, so paste only the table and the RESULT line. The numbers below are illustrative row counts from a test run, not data.

    months: 2026-11, 2026-10, 2026-09, 2025-11
    filters: all, deal-type
    cells: 48
    note: a browser sign-in tab may open (one per connection)
    metric                                          checked   matched  mismatched
    VOLUME                                               96        96           0
    ...
    WIN_RATE (derived from mom-comparison counts)        72        68           0
    WIN_RATE at the 5-inquiry cutoff (known certified-HAVING defect)     4
    compute_kpis re-check                               240       240           0
    duplicate keys                                       96        96           0
    RESULT: PASS
    boundary detail in <path>

The rows are VOLUME, GP, MARGIN, NUM_WON, NUM_INQUIRIES, NUM_LOST, WIN_RATE (derived from mom-comparison counts), the cutoff row, compute_kpis re-check, and duplicate keys. On FAIL, the last line is:

    RESULT: FAIL (<n> mismatches, detail in <path>)

**The cutoff row.** `WIN_RATE at the 5-inquiry cutoff (known certified-HAVING defect)` is a count, not a mismatch. It counts groups where Poseidon has no Win Rate but mom-comparison has one, and mom-comparison's INQUIRIES is within 0.000001 of 5. This is a known defect in the certified query: its `HAVING SUM("#_INQUIRIES") >= 5` runs on a FLOAT column, so a group with exactly 5 inquiries can sum to 4.9999999999 and be dropped. The fix is queued for a certification PR. These cases do not change PASS or FAIL. The WIN_RATE row's checked count includes them (checked = matched + mismatched + cutoff), and its matched count excludes them. When there are any, the script writes the detail CSV and prints a last line `boundary detail in <path>`; that line holds no values.

## 6. What the run checks

**Grid.** 48 cells in total:

- Months: the three latest complete months, counted back from the earlier of the data's last date and today, plus the same month a year before the latest. That is four months.
- Filters: none, and one deal type (the first value alphabetically). That is two filters.
- Groupings: total, `LOC_NM`, `CUST_NM`, `PRIMARY_BRKR_OFFICE`, `DEAL_CLASSIFICATION_TRADE_CUT`, and `CUST_NM x LOC_NM`. That is six groupings.
- 4 months x 2 filters x 6 groupings = 48 cells.

Per-group WIN_RATE is checked for single-column groupings only.

**Tolerances.** Set by Carlos on 2026-12-10; the count tolerance was changed on 2026-12-14 after the first live run. "a" is Poseidon's value and "b" is mom-comparison's value.

| Metric | Rule |
|---|---|
| NUM_WON, NUM_INQUIRIES, NUM_LOST | The absolute difference is at most 0.000001 (the count columns are FLOAT; this absorbs summing-order noise and still catches any real miscount). |
| VOLUME, GP | The absolute difference is at most 0.01. |
| MARGIN, WIN_RATE | The absolute difference is at most 0.0001. |

**Blanks.** A blank matches a blank. Poseidon blank against mom-comparison 0.0 matches only in two cases: MARGIN where VOLUME is 0 (mom-comparison's own divide guard), and WIN_RATE where INQUIRIES is below 5 (with the same 0.000001 allowance at the cutoff). Any other blank against a number is a mismatch.

Never loosen a tolerance to make a run pass.

## 7. What to paste and what to keep local

Paste the summary table (including the cutoff row) and the `RESULT:` line into the sign-off, exactly as printed.

Never paste the detail file or anything from it. It holds real values.

The detail CSV (written on FAIL, and on PASS when there are cutoff cases, whose rows carry the rule `win-rate-cutoff-boundary`) has the columns month, filter, grouping, key, metric, poseidon, mom, rule and mom_inquiries (the mom-comparison INQUIRIES for that key, filled on WIN_RATE rows only, to show whether a mismatch sits on the cutoff). The operator opens it locally only. A real difference in the data's meaning goes to Carlos as a finding.

## 8. What to capture on failure

1. The stdout summary table (including the cutoff row) and the `RESULT:` line. Paste these into the sign-off.
2. The exit code (`$LASTEXITCODE`).
3. For ERROR, the one stderr line only. The `reconcile-error-<timestamp>.txt` file stays local.
4. For FAIL, the number of mismatches. The detail CSV stays local.

## 9. Where to record the result

Fill in `docs/snowflake/DATA_BUILD_SIGNOFF.md` and return it. Record counts and result lines only, never values.
