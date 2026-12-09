const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

const MONTHS_LONG = [
  "January", "February", "March", "April", "May", "June",
  "July", "August", "September", "October", "November", "December",
];
const MONTHS_SHORT = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

const DAY_MS = 24 * 60 * 60 * 1000;

interface Ymd {
  y: number;
  m: number; // 0-based month
  d: number;
}

/** Parses a strict `YYYY-MM-DD` into UTC-based parts; `null` when malformed
 * or not a real calendar date. No local-timezone `Date` parsing is involved. */
function parse(iso: string): { ymd: Ymd; ms: number } | null {
  if (!ISO_DATE.test(iso)) return null;
  const y = Number(iso.slice(0, 4));
  const m = Number(iso.slice(5, 7)) - 1;
  const d = Number(iso.slice(8, 10));
  const ms = Date.UTC(y, m, d);
  const back = new Date(ms);
  if (back.getUTCFullYear() !== y || back.getUTCMonth() !== m || back.getUTCDate() !== d) return null;
  return { ymd: { y, m, d }, ms };
}

function fromMs(ms: number): Ymd {
  const dt = new Date(ms);
  return { y: dt.getUTCFullYear(), m: dt.getUTCMonth(), d: dt.getUTCDate() };
}

/** Months from `a` to `b` when both fall on the 1st of a month, else `null`. */
function wholeMonths(a: Ymd, b: Ymd): number | null {
  if (a.d !== 1 || b.d !== 1) return null;
  return (b.y - a.y) * 12 + (b.m - a.m);
}

/** Human label for a half-open ISO date period (`end` is exclusive).
 *
 * A whole year reads "2026", a whole calendar quarter "Q2 2026", a whole
 * month "June 2026"; anything else is an inclusive range ("Apr 1 - Jun 30,
 * 2026"). Malformed input or `end <= start` returns `"<start> - <end>"`
 * unchanged. Pure UTC date math and literal month names, so the output is
 * identical in every environment. Never throws. */
export function periodLabel(start: string, end: string): string {
  const fallback = `${start} - ${end}`;
  const s = parse(start);
  const e = parse(end);
  if (!s || !e || e.ms <= s.ms) return fallback;

  const months = wholeMonths(s.ymd, e.ymd);
  if (months !== null) {
    if (months === 12 && s.ymd.m === 0) return String(s.ymd.y);
    if (months === 3 && s.ymd.m % 3 === 0) return `Q${s.ymd.m / 3 + 1} ${s.ymd.y}`;
    if (months === 1) return `${MONTHS_LONG[s.ymd.m]} ${s.ymd.y}`;
  }

  const last = fromMs(e.ms - DAY_MS);
  const first = s.ymd;
  const fmt = (v: Ymd) => `${MONTHS_SHORT[v.m]} ${v.d}`;
  if (e.ms - s.ms === DAY_MS) return `${fmt(first)}, ${first.y}`;
  if (first.y !== last.y) return `${fmt(first)}, ${first.y} - ${fmt(last)}, ${last.y}`;
  return `${fmt(first)} - ${fmt(last)}, ${last.y}`;
}
