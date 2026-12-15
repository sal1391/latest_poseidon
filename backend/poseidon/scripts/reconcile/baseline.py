"""Renders mom-comparison's own SQL shape for a month, so both apps read the same table."""

from __future__ import annotations

from datetime import date

TABLE = "SANDBOX.MCA.MARINE_SALES_PLANNING_V"

GROUP_COLUMNS = frozenset(
    {"LOC_NM", "CUST_NM", "PRIMARY_BRKR_OFFICE", "DEAL_CLASSIFICATION_TRADE_CUT"}
)

# Verbatim from mom-comparison's _build_sql_prompt (agent.py), formula before AS.
_METRIC_ITEMS = (
    "SUM(FIXED_TONS) AS VOLUME",
    "SUM(GROSS_PROFIT) AS GP",
    "SUM(GROSS_PROFIT)/NULLIF(SUM(FIXED_TONS),0) AS MARGIN",
    'SUM("#_FIXTURES") AS WON',
    'SUM("#_INQUIRIES") AS INQUIRIES',
    'SUM("#_INQUIRIES")-SUM("#_FIXTURES") AS LOST',
)


def _quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def render_mom_sql(
    month: date, group_by: tuple[str, ...], deal_types: tuple[str, ...] | None
) -> str:
    for col in group_by:
        if col not in GROUP_COLUMNS:
            raise ValueError(f"group_by column not allowed: {col!r}")
    coalesced = [f"COALESCE({c}, 'Unknown')" for c in group_by]
    items = [f"{expr} AS {c}" for expr, c in zip(coalesced, group_by, strict=True)]
    lines = [
        "SELECT " + ", ".join([*items, *_METRIC_ITEMS]),
        f"FROM {TABLE}",
    ]
    where = f"WHERE DATE_TRUNC('MONTH', LIFT_ETA_DATE) = '{month.year:04d}-{month.month:02d}-01'"
    if deal_types:
        where += " AND DEAL_CLASSIFICATION_TRADE_CUT IN (" + ", ".join(
            _quote(d) for d in deal_types
        ) + ")"
    lines.append(where)
    if group_by:
        lines.append("GROUP BY " + ", ".join(coalesced))
    return "\n".join(lines)
