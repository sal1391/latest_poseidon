from datetime import date

import pytest

from poseidon.scripts.reconcile.baseline import render_mom_sql

METRICS = (
    'SUM(FIXED_TONS) AS VOLUME, SUM(GROSS_PROFIT) AS GP, '
    'SUM(GROSS_PROFIT)/NULLIF(SUM(FIXED_TONS),0) AS MARGIN, SUM("#_FIXTURES") AS WON, '
    'SUM("#_INQUIRIES") AS INQUIRIES, SUM("#_INQUIRIES")-SUM("#_FIXTURES") AS LOST'
)


def test_mom_sql_total_shape():
    assert render_mom_sql(date(2026, 11, 17), (), None) == (
        f"SELECT {METRICS}\n"
        "FROM SANDBOX.MCA.MARINE_SALES_PLANNING_V\n"
        "WHERE DATE_TRUNC('MONTH', LIFT_ETA_DATE) = '2026-11-01'"
    )


def test_mom_sql_grouped_shape():
    sql = render_mom_sql(date(2026, 11, 1), ("LOC_NM", "CUST_NM"), ("A", "B"))
    assert sql == (
        "SELECT COALESCE(LOC_NM, 'Unknown') AS LOC_NM, "
        f"COALESCE(CUST_NM, 'Unknown') AS CUST_NM, {METRICS}\n"
        "FROM SANDBOX.MCA.MARINE_SALES_PLANNING_V\n"
        "WHERE DATE_TRUNC('MONTH', LIFT_ETA_DATE) = '2026-11-01' "
        "AND DEAL_CLASSIFICATION_TRADE_CUT IN ('A', 'B')\n"
        "GROUP BY COALESCE(LOC_NM, 'Unknown'), COALESCE(CUST_NM, 'Unknown')"
    )


def test_mom_sql_escapes_quotes():
    sql = render_mom_sql(date(2026, 11, 1), (), ("A", "B's"))
    assert "IN ('A', 'B''s')" in sql


def test_empty_deal_types_adds_no_clause():
    assert "DEAL_CLASSIFICATION" not in render_mom_sql(date(2026, 1, 1), (), ())


def test_group_by_allow_list():
    with pytest.raises(ValueError):
        render_mom_sql(date(2026, 11, 1), ("LOC_NM; DROP",), None)
