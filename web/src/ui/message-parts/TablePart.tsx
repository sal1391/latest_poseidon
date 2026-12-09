import { TABLE, TD, TD_NUM, TH, TR } from "../primitives/data-table";
import type { PartProps, TablePayload } from "./registry";

/** "percent" is a 0-1 fraction printed as value*100 to 1dp with "%".
 * "points" is a 0-1 fraction difference printed signed to 1dp with " pts", or
 * "flat" when it rounds to zero. Strings, "integer", null and unknown formats
 * get the default (thousands separators on integers, other numbers as-is). */
function formatCell(cell: string | number, format: string | null | undefined): string | number {
  if (typeof cell !== "number") return cell;
  if (format === "percent") return `${(cell * 100).toFixed(1)}%`;
  if (format === "points") {
    const s = (cell * 100).toFixed(1);
    if (s === "0.0" || s === "-0.0") return "flat";
    return `${cell > 0 ? "+" : ""}${s} pts`;
  }
  return Number.isInteger(cell) ? cell.toLocaleString("en-US") : cell;
}

/** Renders `table` parts as a plain table inside a horizontal scroll
 * wrapper: one header cell per column, numeric cells right-aligned with
 * tabular figures so a column of amounts lines up on its decimal point,
 * rows lifting to the raised surface on hover (spec 4). */
export function TablePart({ part }: PartProps) {
  const { columns, rows, formats, row_formats, title } = part.payload as TablePayload;
  return (
    <div className="overflow-x-auto">
      <table className={TABLE}>
        {title ? <caption className="caption-top text-left text-[12px] text-ink-muted pb-1">{title}</caption> : null}
        <thead>
          <tr>
            {columns.map((column) => (
              <th key={column} className={TH}>
                {column}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, rowIndex) => (
            <tr key={rowIndex} className={TR}>
              {row.map((cell, cellIndex) => (
                <td key={cellIndex} className={typeof cell === "number" ? TD_NUM : TD}>
                  {formatCell(cell, formats?.[cellIndex] ?? row_formats?.[rowIndex])}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
