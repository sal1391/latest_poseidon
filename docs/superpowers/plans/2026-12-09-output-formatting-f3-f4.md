# Plan: output formatting (F3) and narrative failure label (F4)

**Model split:** Fable/Sonnet supervise and review only. Sonnet implements all tasks (routine,
no complex logic). No Opus needed. Reviewer never re-runs the suite.
**Branch:** `git checkout -b fix/output-formatting main`. Check `git rev-parse --abbrev-ref HEAD`
before each commit; commit via `git commit -F`. PR only on Carlos's word.
**Owner calls (2026-12-09):** human period labels; percent for ratio metrics everywhere; commas
in tables; "AI narrative unavailable" on a failed call; period caption on the brief ports table.

## Task 1: period labels in the metric grid (web only)
- New pure helper `web/src/ui/format/period.ts`: `periodLabel(start, end)` over half-open ISO
  dates. Calendar month -> "June 2026"; calendar quarter -> "Q2 2026"; calendar year -> "2026";
  anything else -> "Apr 1 - Jun 30, 2026" (end minus one day, inclusive).
- `MetricGridPart.tsx` uses it in place of `{start} - {end}`.
- Tests: month, quarter, year, custom range, year boundary (Dec 1 -> Jan 1), single day.

## Task 2: commas and percent in tables and grid
- Grid: `formatValue` takes the metric name; WIN_RATE prints `value * 100` to 1dp with `%`
  (0.56 -> "56.0%", matching the report's "47.0%").
- Table part: numbers print with thousands separators. Percent in a table needs to know which
  column is a ratio, and the payload carries only friendly column names. **Decision for Carlos
  below.**
- MARGIN is also in `_RATIO_METRICS` but it is not a 0-1 fraction (grid shows it with no unit).
  It stays a plain number; only WIN_RATE becomes a percent.

## Task 3: F4 narrative label (web only)
- `Narrative.tsx`: if `flags` contains an entry starting "model narrative failed", show
  "AI narrative unavailable (model error); template shown". Otherwise keep "AI narrative withheld".
- Update `ReportPart.test.tsx` (existing test asserts the old text); add a failed-call case.

## Task 4: brief ports table period caption
- Backend `existing_customer_brief/skill.py`: emit a caption (text part or table title) naming the
  ports window (`_ports_window`). Touches brief output, so it needs the pg suite and possibly
  `contracts/turns` regeneration with a reviewed diff.

## Verification (implementer shows the evidence)
- TDD: each test fails first. Prove guards by reverting the change and watching the test fail.
- `cd web && npm test` and `npx tsc --noEmit`; for Task 4 also the offline Python suite (full
  marker exclusion, `env -u PERPLEXITY_API_KEY`), the pg suite, and `tests/contracts`.
- Live check in the browser at the end (grid, table, report with a failed narrative).

## Not in scope
F5 (run-log coverage) and F6 (routing calls). The silent failed synthesis call (log line) goes
with F5.

## Rulings added 2026-12-09 (after review)
- Table percent: **Option A**. Table part payload gains an optional `formats` list, one entry per
  column (`"percent"`, `"integer"`, or null). Additive; the part kind and existing fields do not
  change. `contracts/turns` regenerates with `POSEIDON_UPDATE_CONTRACTS=1` in the same commit and
  a reviewed diff.
- Two PRs. **PR 1 (web only):** Tasks 1 and 3, plus grid percent and thousands separators in
  tables for plain integers. **PR 2 (backend + web):** `formats` hint on table parts (metric_query
  breakdown/compare tables, brief ports table), web table reads it, and Task 4's ports caption.
  PR 2 starts only after PR 1 is merged; a fresh chat each.

## Handoff prompt, PR 1 (paste into a fresh chat)

> You are Fable, supervising Poseidon in C:\Users\CSalgado\github\latest_poseidon (design,
> dispatch, review; never implementation code). Read `CLAUDE.md` (gotchas), the decision log in
> `docs/architecture/00-overview.md`, and `docs/superpowers/plans/2026-12-09-output-formatting-f3-f4.md`
> (including "Rulings added"). State: `main` @ e94dc3c (confirm with `git checkout main && git pull
> --ff-only`), nothing deployed, no open PRs. Job: PR 1 only, web-only: Task 1 (period labels
> in `MetricGridPart`), Task 3 (F4 narrative label), WIN_RATE as percent in the grid, and thousands
> separators for numbers in `TablePart`. Do NOT touch the backend, `contracts/`, or table percent
> (that is PR 2). Model split: Sonnet implements, Fable reviews; Opus not needed. Execution:
> subagent-driven, one Sonnet implementer per task, a fresh reviewer per diff; tell Carlos the
> approach before dispatching. The plan is already approved, so no new plan is needed unless the
> code contradicts it; if so, stop and ask. Rules: branch `git checkout -b fix/output-formatting
> main`; before every commit run `git rev-parse --abbrev-ref HEAD` and after committing check
> `git log --oneline main..HEAD` shows only your work (stop and report otherwise); TDD, implementer
> shows each test failing first and proves guards by reverting the change; reviewer never re-runs
> the suite. Gate: `cd web && npm test` and `npx tsc --noEmit` (no web lint script). Finish with a
> live browser check (grid, table, a report with a failed narrative; the dev router or a stub is
> fine, no Bedrock ever). Commit via scratch file and `git commit -F`, no `--no-verify`.
> `gh pr create` only on Carlos's word, with a full description (what, why, how verified); he
> merges in the GitHub UI. Never bare `python`, never pipe pytest, never `ruff format`. End with
> the PR link, any open judgment calls (recommendation first), and a paste-ready handoff prompt
> for PR 2 appended to the bottom of the plan file.

## PR 1 outcome (2026-12-09)
Branch `fix/output-formatting`, 3 commits (a97cce7 period labels, b43d09b WIN_RATE percent + table integer commas,
0732a56 failed-narrative label). Web only; `npm test` 262 passed / 15 skipped, `tsc --noEmit` clean (after
`npx next typegen`, which generates the git-ignored `.next/types` that `layout.tsx` needs). Live check done in a browser
against a throwaway Vite harness (grid, table, report with a failed narrative); no DB, no Bedrock.
Findings that matter for PR 2: backend sends `unit: null` for WIN_RATE; no backend table has a non-quantity integer
column today (dimension keys are strings), so integer commas are safe; JS cannot tell 12.0 from 12, so integer-valued
floats also get separators.

## Handoff prompt, PR 2 (paste into a fresh chat; start only after PR 1 is merged)

> You are Fable, supervising Poseidon in C:\Users\CSalgado\github\latest_poseidon (design, dispatch, review;
> never implementation code). Read `CLAUDE.md` (gotchas), the decision log in `docs/architecture/00-overview.md`, and
> `docs/superpowers/plans/2026-12-09-output-formatting-f3-f4.md` (including "Rulings added" and "PR 1 outcome").
> State: PR 1 (`fix/output-formatting`) is merged; confirm with `git checkout main && git pull --ff-only` and
> `git log --oneline -5`. Nothing deployed. Job: PR 2 only (backend + web): (a) additive optional `formats` list on
> `table` parts, one entry per column (`"percent"`, `"integer"`, or null), emitted by the metric_query
> breakdown/compare tables and the brief ports table; (b) `TablePart` reads it (percent columns print value*100 to
> 1dp with `%`; keep PR 1's integer commas; absent `formats` behaves exactly as today); (c) Task 4: a caption naming the
> ports window (`_ports_window`) on the existing_customer_brief ports table. WIN_RATE is a 0-1 fraction; MARGIN is NOT a
> fraction and must not be flagged percent. This touches the frozen SSE/part contract only additively and
> regenerates `contracts/turns` with `POSEIDON_UPDATE_CONTRACTS=1` in the same commit with a reviewed diff (read
> `contracts/turns/README.md`). Model split: Sonnet implements, Fable reviews; Opus only if a worker is stuck after
> 2-3 real attempts. Execution: subagent-driven, one Sonnet implementer per task, fresh reviewer per diff; tell Carlos
> the approach before dispatching; if the code contradicts the plan, stop and ask. Gates: offline Python suite with
> the full marker exclusion and `env -u PERPLEXITY_API_KEY`, the pg suite (chip/part text changed), `tests/contracts`,
> `ruff check`, `cd web && npm test` and `npx tsc --noEmit` (run `npx next typegen` first if `LayoutProps` is
> missing). Never pipe pytest, never bare `python`, never `ruff format`, never a bare `-m router_live`. Branch
> `git checkout -b fix/output-formatting-2 main`; before every commit run `git rev-parse --abbrev-ref HEAD`, and after
> committing check `git log --oneline main..HEAD` shows only your work. Commit via scratch file and `git commit -F`,
> no `--no-verify`. `gh pr create` only on Carlos's word, with a full description; he merges in the GitHub UI. End
> with the PR link, open judgment calls (recommendation first), and a closing note in this plan file.

## PR 2 rulings (Fable, 2026-12-09, Carlos away; authorized "do all PRs and merge")
- Stacked: `fix/output-formatting-2` branches from `fix/output-formatting` (PR 1 could not be pushed: the gh
  token is read-only). Its PR targets `fix/output-formatting` until PR 1 merges, then is re-targeted to main.
- `formats` semantics: `"percent"` = a 0-1 fraction, web prints value*100 to 1dp + "%". `"integer"` = a 0dp metric
  column (web: thousands separators, same as PR 1's default). null = render as today.
- Emitted on column-oriented metric tables only: single breakdown, compare breakdown, frame breakdown, brief ports
  table. Per metric column: WIN_RATE -> percent, MARGIN -> null (2dp, not a fraction), every other certified metric ->
  integer; a compare table's Change column takes its metric's format; dimension, bucket, Driver and the
  already-0-100 "%" column -> null.
- NOT emitted on row-oriented tables (`Metric | Value`, share-of-total, report_lookup sections): a per-column hint
  cannot express a WIN_RATE row. Those keep printing WIN_RATE as 0.56. Morning-review item.
- Task 4 caption: optional `title` on the table payload (additive, like `formats`) rather than a separate text part,
  so the caption stays bound to its table and the brief's PDF markdown can print it with one line.

## PR 2 outcome and morning review (2026-12-09, autonomous run)
Branch `fix/output-formatting-2` (stacked on `fix/output-formatting`): 367a74a backend hints + caption + contracts
regen, 3139ab1 singular "day" + pinned brief test, 489ce68 web TablePart formats/caption, 0ab1f80 pg payload
expectations, plus a docs commit (this plan, CLAUDE.md figures). Gates: offline 2499/14/153, ruff clean, contracts 9
(unchanged after run), pg 368/0, pdf 2 passed (host), web 271/15, tsc clean. Live browser check done. Independent
Opus final review: PASS, no Critical/Important.

### Blocked: nothing is pushed, no PRs exist, nothing is merged
The `gh` token for sal1391 can read the repo but not write it: `git push` returns 403 and `gh pr create` returns
"Resource not accessible by personal access token". Fixing the credential is Carlos's call; once fixed:
1. `git push -u origin fix/output-formatting` and `gh pr create --base main --head fix/output-formatting --body-file <pr1-body.md>`
2. `git push -u origin fix/output-formatting-2` and `gh pr create --base fix/output-formatting --head fix/output-formatting-2 --body-file <pr2-body.md>`
3. Merge PR 1, re-target PR 2 to `main` (`gh pr edit <n> --base main`), merge PR 2.
PR bodies were drafted in the session scratchpad; regenerate from the "outcome" sections here if they are gone.

### Judgment calls for Carlos (recommendation first)
1. WIN_RATE precision: backend rounds to 2dp, web prints 1dp, so cells read "46.0%". Recommend: leave it (honest
   about precision); alternatively print 0dp ("46%").
2. WIN_RATE compare tables: the Change column shows a point change as "4.0%" next to the relative "%" column.
   Recommend: label the change in points ("+4.0 pts", as the report already does) in a follow-up.
3. Row-oriented tables (Metric | Value, share-of-total, report_lookup) still print WIN_RATE as 0.56. Recommend:
   a small follow-up giving those a per-row hint, or switching single-metric answers to the grid.
4. Pre-existing: chat table headers are left-aligned over right-aligned numbers (TH vs TH_NUM). Recommend fixing in
   a UI polish pass.

### Environment changes made during the run (local only)
- `backend/.venv` was missing in this clone; rebuilt with uv from the global Python **3.14.3** (CLAUDE.md says
  3.14.4) plus the CLAUDE.md pins. Baselines matched exactly before any change.
- `web/node_modules` was a corrupt partial install; `npm ci` (lockfile unchanged).
- Docker Desktop started. A throwaway compose project `poseidon-pr2` (db on :5434, migrated from the host with
  `npx drizzle-kit migrate`, seeded) was created for the pg suite. Remove when done:
  `docker compose -p poseidon-pr2 -f infra/docker-compose.yml down -v`. The old `infra-db-1` volume is a
  pre-cutover Alembic database; it was left untouched (stopped).
- The compose `migrate` service's in-container `npm ci` fails on the corporate TLS proxy ("unable to get local issuer
  certificate"); migrating from the host works.
- Untracked scratch files from an implementer sit at the `.superpowers/` root (not committed); safe to delete.

## Carlos's rulings on the morning list (2026-12-09)
1. WIN_RATE precision: keep 1dp ("46.0%"). No change.
2. Compare-table Change column for WIN_RATE: show points ("+4.0 pts"), as the report does. Done in PR 3.
3. Row-oriented tables (Metric | Value, share-of-total) print WIN_RATE as a percent. Done in PR 3. Report lookup
   already copied the report's display strings ("46.0%", "+4.0 pts"); PR 3 pins that with a test only.
4. Header alignment (TH vs TH_NUM): a later UI polish pass, not PR 3.

## PR 3 outcome (2026-12-09)
Plan `docs/superpowers/plans/2026-12-09-output-formatting-pr3.md`, design
`docs/superpowers/specs/2026-12-09-output-formatting-pr3-design.md`. Branch `fix/output-formatting-3`.
Shape (Carlos's picks): a new `"points"` table format (0-1 fraction difference; the web prints "+4.0 pts",
"-2.0 pts", "flat"), and an optional per-row `row_formats` list (Win Rate rows "percent", others null). Column hint
wins when non-null. Both are additive, and `contracts/turns` is unchanged.
Commits: 0b9a8a0 backend hints and the report-lookup pin, ea1ede8 docstring precedence fix, a69a0a1 web TablePart,
plus the docs commit. Gates: offline 2508/14/153, ruff clean, contracts 9 (unchanged), pg 368/0, web 276/15, tsc
clean. Live check: real backend payloads rendered by the real TablePart inside the running Next app. Pre-existing, not changed: whole-number
cells in the relative "%" / "Share %" columns print "0" / "20" rather than "0.0" / "20.0" (JS cannot tell 20.0 from 20).

## Follow-up: Win Rate precision (2026-12-10)
The known limitation PR 3 shipped with (a Win Rate change under 0.5 pt read "flat") is resolved by
`fix/win-rate-precision`: metric_query sends WIN_RATE at 3dp, so chat shows "46.3%" / "+0.3 pts" (D86). Carlos
chose this over ruling 1's "keep 46.0%" once the cause (2dp rounding of the fraction, not the 1dp display) was clear.
Plan `docs/superpowers/plans/2026-12-09-win-rate-precision.md`, design
`docs/superpowers/specs/2026-12-09-win-rate-precision-design.md`.
