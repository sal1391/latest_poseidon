# Output formatting PR 3: Win Rate in compare and row-oriented tables (short design)

**Why.** Win Rate is a 0-1 fraction. PR 2 taught column-oriented tables to print it as "46.0%", but two
places still read wrong: a compare table's Change column prints a point change as "4.0%" (next to a
relative "%" column, so it reads as a second relative change), and row-oriented tables (Metric | Value,
share-of-total) print "0.56". The monthly report already gets both right ("46.0%", "+4.0 pts"); chat
should match it.

**Goals.** Win Rate Change in compare tables reads "+4.0 pts" / "-2.0 pts" / "flat", exactly as
`mom.fmt_change(x, "rate")` does. Win Rate rows in Metric | Value and share-of-total tables read as a
percent. Report lookup keeps reading correctly (pinned by a test).

**Non-goals.** Win Rate precision (stays 1dp, "46.0%"), header alignment (later UI polish), the legacy
Vite `frontend/`, the "%" relative-change column (unchanged), MARGIN (not a fraction, no hint).

**Constraints.** The table-part contract is frozen except for additive optional fields. Absent hints must
render exactly as today. Any `contracts/turns` change regenerates in the same commit (none expected: the
corpus holds no Metric | Value, share-of-total or compare table).

## Approaches (Carlos chose 2026-12-09)
- Row-oriented tables. **Chosen: per-row hint** (`row_formats`, one entry per row). Rejected: backend
  pre-formatted strings (cells turn into left-aligned text, the web can no longer format them), and a
  per-cell hint grid (heavier than one metric needs).
- Compare Change column. **Chosen: a new `"points"` column format**. The backend keeps sending the
  number, and the web prints it. Rejected: backend string "+4.0 pts" (left-aligned text, a second
  formatting path).
- Sign and zero. **Chosen: match the report**: "+4.0 pts", "-2.0 pts", "flat".
- Report lookup. **Chosen: a pin test only**. It already copies the report's display strings.

## Design
- `core/skills/result.py` `table_part`: the format vocabulary becomes `"percent" | "integer" | "points" |
  None`. A new optional `row_formats` kwarg, validated like `formats` (one entry per row, same
  vocabulary), rides in the payload after `formats` and before `title`. When absent, the payload is
  byte-identical to today.
- `"points"` means the cell is a 0-1 fraction difference. The web prints `x*100` to 1dp with a sign and
  " pts", or "flat" when that rounds to zero, mirroring `mom.fmt_change(x, "rate")`.
- `format_parts.py`: new `change_format(metric)`: WIN_RATE -> `"points"`, else `column_format(metric)`.
  `compare_breakdown.py` uses it for the Change column only.
- Row hint per metric (Fable's call): WIN_RATE -> `"percent"`, every other metric -> `None`. It is not
  `column_format`, because in share-of-total an `"integer"` row hint would also reach the Share % cell.
  `None` already renders integers with separators. `_metric_table_parts` and `share_parts` always send
  `row_formats` (Fable's call: consistent payloads, like PR 2's `formats`).
- Web `TablePart`: a cell's format is `formats[col]` if non-null, else `row_formats[row]`, else the
  default. `"points"` is added to `formatCell`. `TablePayload` gains `"points"` and `row_formats?`.
- Share-of-total's Win Rate Share % stays the string "n/a" (strings never get formatted).

## Left to the builder
Test names and layout; the exact zero check (format first, then compare against "0.0"/"-0.0", as
`mom._is_zero_display` does).
