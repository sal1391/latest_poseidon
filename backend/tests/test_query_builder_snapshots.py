"""Byte-pinned snapshot tests for the deterministic query builder.

Every case below asserts the EXACT rendered SQL string and the EXACT params
list (in %s-placeholder order) for one dialect/spec-shape combination, per
the rendering-rules contract in the Task 2 brief. These strings ARE the
contract — the builder was written to reproduce them, not the other way
around.

Error-message tests pin the exact `SpecValidationError` text (and, for an
unknown entity, the loader's own `KeyError` text) since those strings are
part of the contract too.

ADJUDICATED CONTRACT CHANGE (final-review wave) — the COALESCE() NULL
placeholder is now per-entity, read from `Entity.null_placeholder` instead
of a hardcoded 'Unknown'. Every W_MARINE_GL_SOURCE_AI snapshot below
therefore expects `'Unassigned'`, in both group-by projections and filter
predicates: that is what the GL table's own certified rules require
(ontology.yml business_rules "COALESCE(<col>,'Unassigned') on every GROUP
BY", and the CLASS1 column description). MARINE_SALES_PLANNING_V snapshots
are UNCHANGED at 'Unknown' — that entity's certified rule says 'Unknown',
which is `null_placeholder`'s default. The previous GL strings were wrong
against the certified rules, not merely different; they are not preserved.
"""

import datetime as dt

import pytest

from poseidon.core.data import query_builder as qb
from poseidon.core.data.specs import (
    BreakdownQuerySpec,
    FrameQuerySpec,
    MetricQuerySpec,
    PeriodWindow,
)
from poseidon.core.identity import UserContext
from poseidon.core.ontology.models import Column, Entity, Metric, Ontology, RowScope

APRIL = PeriodWindow(dt.date(2026, 4, 1), dt.date(2026, 5, 1))


# ---------------------------------------------------------------------------
# build_metric_query — postgres
# ---------------------------------------------------------------------------


def test_six_metric_summary_postgres():
    spec = MetricQuerySpec(
        entity="MARINE_SALES_PLANNING_V",
        metrics=("VOLUME", "GP", "MARGIN", "NUM_WON", "NUM_INQUIRIES", "NUM_LOST"),
        period=APRIL)
    sql, params = qb.build_metric_query(spec, "postgres")
    assert sql == (
        'SELECT SUM(FIXED_TONS) AS "VOLUME", SUM(GROSS_PROFIT) AS "GP", '
        'SUM(GROSS_PROFIT) / NULLIF(SUM(FIXED_TONS), 0) AS "MARGIN", '
        'SUM("#_FIXTURES") AS "NUM_WON", SUM("#_INQUIRIES") AS "NUM_INQUIRIES", '
        'SUM("#_INQUIRIES") - SUM("#_FIXTURES") AS "NUM_LOST"\n'
        "FROM synthetic.marine_sales_planning_v\n"
        "WHERE LIFT_ETA_DATE >= %s AND LIFT_ETA_DATE < %s")
    assert params == [dt.date(2026, 4, 1), dt.date(2026, 5, 1)]


def test_metric_query_multi_value_and_multi_column_filters_postgres():
    """OR within a filter column's IN-list, AND across filter columns."""
    spec = MetricQuerySpec(
        entity="MARINE_SALES_PLANNING_V",
        metrics=("GP",),
        period=APRIL,
        filters={
            "LOC_NM": ("Singapore", "Rotterdam"),
            "CUST_NM": ("Acme Shipping",),
        },
    )
    sql, params = qb.build_metric_query(spec, "postgres")
    assert sql == (
        'SELECT SUM(GROSS_PROFIT) AS "GP"\n'
        "FROM synthetic.marine_sales_planning_v\n"
        "WHERE LIFT_ETA_DATE >= %s AND LIFT_ETA_DATE < %s "
        "AND COALESCE(LOC_NM, 'Unknown') IN (%s, %s) "
        "AND COALESCE(CUST_NM, 'Unknown') IN (%s)")
    assert params == [
        dt.date(2026, 4, 1), dt.date(2026, 5, 1),
        "Singapore", "Rotterdam", "Acme Shipping",
    ]


def test_win_rate_appends_having_guard_postgres():
    spec = MetricQuerySpec(
        entity="MARINE_SALES_PLANNING_V",
        metrics=("WIN_RATE",),
        period=APRIL,
    )
    sql, params = qb.build_metric_query(spec, "postgres")
    assert sql == (
        'SELECT SUM("#_FIXTURES") / NULLIF(SUM("#_INQUIRIES"), 0) AS "WIN_RATE"\n'
        "FROM synthetic.marine_sales_planning_v\n"
        "WHERE LIFT_ETA_DATE >= %s AND LIFT_ETA_DATE < %s\n"
        'HAVING CAST(SUM("#_INQUIRIES") AS NUMERIC(38,6)) >= 5')
    assert params == [dt.date(2026, 4, 1), dt.date(2026, 5, 1)]


# ---------------------------------------------------------------------------
# build_metric_query — snowflake
# ---------------------------------------------------------------------------


def test_six_metric_summary_snowflake():
    """FQN table name; LIFT_ETA_DATE is DATE-typed, so even on snowflake the
    date filter is a plain comparison (no TO_DATE)."""
    spec = MetricQuerySpec(
        entity="MARINE_SALES_PLANNING_V",
        metrics=("VOLUME", "GP", "MARGIN", "NUM_WON", "NUM_INQUIRIES", "NUM_LOST"),
        period=APRIL)
    sql, params = qb.build_metric_query(spec, "snowflake")
    assert sql == (
        'SELECT SUM(FIXED_TONS) AS "VOLUME", SUM(GROSS_PROFIT) AS "GP", '
        'SUM(GROSS_PROFIT) / NULLIF(SUM(FIXED_TONS), 0) AS "MARGIN", '
        'SUM("#_FIXTURES") AS "NUM_WON", SUM("#_INQUIRIES") AS "NUM_INQUIRIES", '
        'SUM("#_INQUIRIES") - SUM("#_FIXTURES") AS "NUM_LOST"\n'
        "FROM SANDBOX.MCA.MARINE_SALES_PLANNING_V\n"
        "WHERE LIFT_ETA_DATE >= %s AND LIFT_ETA_DATE < %s")
    assert params == [dt.date(2026, 4, 1), dt.date(2026, 5, 1)]


def test_win_rate_appends_having_guard_snowflake():
    """The float-safe guard text is identical on both dialects (D89)."""
    spec = MetricQuerySpec(
        entity="MARINE_SALES_PLANNING_V",
        metrics=("WIN_RATE",),
        period=APRIL,
    )
    sql, params = qb.build_metric_query(spec, "snowflake")
    assert sql.splitlines()[-1] == 'HAVING CAST(SUM("#_INQUIRIES") AS NUMERIC(38,6)) >= 5'
    assert params == [dt.date(2026, 4, 1), dt.date(2026, 5, 1)]


def test_gl_monetary_total_snowflake_volume_exclusion_and_to_date():
    """PERIOD_DATE is VARCHAR-typed, so snowflake wraps it in TO_DATE(...);
    MONETARY_TOTAL always appends the dual-purpose Volume-exclusion guard,
    rendered from the ontology's dual_purpose_exclusion field."""
    spec = MetricQuerySpec(
        entity="W_MARINE_GL_SOURCE_AI",
        metrics=("MONETARY_TOTAL",),
        period=APRIL,
    )
    sql, params = qb.build_metric_query(spec, "snowflake")
    assert sql == (
        'SELECT SUM(AMOUNT_USD) AS "MONETARY_TOTAL"\n'
        "FROM SANDBOX.MCA.W_MARINE_GL_SOURCE_AI\n"
        "WHERE TO_DATE(PERIOD_DATE) >= %s AND TO_DATE(PERIOD_DATE) < %s "
        "AND COALESCE(CLASS4,'') <> 'Volume'")
    assert params == [dt.date(2026, 4, 1), dt.date(2026, 5, 1)]


def test_gl_metric_query_mixed_class4_filter_keeps_guard_snowflake():
    """CLASS4 IN ('Volume', 'Trade GP') is a mixed IN-list, not volume mode
    (the filter isn't pinned to *exactly* the pivot value) — this is still a
    monetary query, so the dual-purpose guard still applies, silently
    narrowing the IN-list to the monetary-compatible category."""
    spec = MetricQuerySpec(
        entity="W_MARINE_GL_SOURCE_AI",
        metrics=("MONETARY_TOTAL",),
        period=APRIL,
        filters={"CLASS4": ("Volume", "Trade GP")},
    )
    sql, params = qb.build_metric_query(spec, "snowflake")
    assert sql == (
        'SELECT SUM(AMOUNT_USD) AS "MONETARY_TOTAL"\n'
        "FROM SANDBOX.MCA.W_MARINE_GL_SOURCE_AI\n"
        "WHERE TO_DATE(PERIOD_DATE) >= %s AND TO_DATE(PERIOD_DATE) < %s "
        "AND COALESCE(CLASS4, 'Unassigned') IN (%s, %s) "
        "AND COALESCE(CLASS4,'') <> 'Volume'")
    assert params == [
        dt.date(2026, 4, 1), dt.date(2026, 5, 1), "Volume", "Trade GP",
    ]


# ---------------------------------------------------------------------------
# build_breakdown_query — postgres
# ---------------------------------------------------------------------------


def test_breakdown_top_5_ports_by_gp_for_customer_postgres():
    spec = BreakdownQuerySpec(
        entity="MARINE_SALES_PLANNING_V",
        metrics=("GP",),
        period=APRIL,
        group_by="LOC_NM",
        order_by_metric="GP",
        top_n=5,
        filters={"CUST_NM": ("Acme Shipping",)},
    )
    sql, params = qb.build_breakdown_query(spec, "postgres")
    assert sql == (
        "SELECT COALESCE(LOC_NM, 'Unknown') AS LOC_NM, SUM(GROSS_PROFIT) AS \"GP\"\n"
        "FROM synthetic.marine_sales_planning_v\n"
        "WHERE LIFT_ETA_DATE >= %s AND LIFT_ETA_DATE < %s "
        "AND COALESCE(CUST_NM, 'Unknown') IN (%s)\n"
        "GROUP BY 1\n"
        'ORDER BY "GP" DESC NULLS LAST\n'
        "LIMIT %s")
    assert params == [dt.date(2026, 4, 1), dt.date(2026, 5, 1), "Acme Shipping", 5]


def test_breakdown_top_customers_by_gp_in_singapore_postgres():
    spec = BreakdownQuerySpec(
        entity="MARINE_SALES_PLANNING_V",
        metrics=("GP",),
        period=APRIL,
        group_by="CUST_NM",
        order_by_metric="GP",
        top_n=5,
        filters={"LOC_NM": ("Singapore",)},
    )
    sql, params = qb.build_breakdown_query(spec, "postgres")
    assert sql == (
        "SELECT COALESCE(CUST_NM, 'Unknown') AS CUST_NM, SUM(GROSS_PROFIT) AS \"GP\"\n"
        "FROM synthetic.marine_sales_planning_v\n"
        "WHERE LIFT_ETA_DATE >= %s AND LIFT_ETA_DATE < %s "
        "AND COALESCE(LOC_NM, 'Unknown') IN (%s)\n"
        "GROUP BY 1\n"
        'ORDER BY "GP" DESC NULLS LAST\n'
        "LIMIT %s")
    assert params == [dt.date(2026, 4, 1), dt.date(2026, 5, 1), "Singapore", 5]


def test_breakdown_win_rate_appends_having_guard_postgres():
    """Exercises the full clause order in one query: SELECT / FROM / WHERE /
    GROUP BY / HAVING / ORDER BY / LIMIT."""
    spec = BreakdownQuerySpec(
        entity="MARINE_SALES_PLANNING_V",
        metrics=("WIN_RATE",),
        period=APRIL,
        group_by="LOC_NM",
        order_by_metric="WIN_RATE",
        top_n=5,
    )
    sql, params = qb.build_breakdown_query(spec, "postgres")
    assert sql == (
        "SELECT COALESCE(LOC_NM, 'Unknown') AS LOC_NM, "
        'SUM("#_FIXTURES") / NULLIF(SUM("#_INQUIRIES"), 0) AS "WIN_RATE"\n'
        "FROM synthetic.marine_sales_planning_v\n"
        "WHERE LIFT_ETA_DATE >= %s AND LIFT_ETA_DATE < %s\n"
        "GROUP BY 1\n"
        'HAVING CAST(SUM("#_INQUIRIES") AS NUMERIC(38,6)) >= 5\n'
        'ORDER BY "WIN_RATE" DESC NULLS LAST\n'
        "LIMIT %s")
    assert params == [dt.date(2026, 4, 1), dt.date(2026, 5, 1), 5]


def test_gl_breakdown_by_company_postgres_dual_purpose_and_plain_date():
    """The dual-purpose guard applies in the breakdown shape too, and under
    postgres — not just snowflake. Postgres never wraps TO_DATE even though
    PERIOD_DATE is VARCHAR-typed (that rule is snowflake-only)."""
    spec = BreakdownQuerySpec(
        entity="W_MARINE_GL_SOURCE_AI",
        metrics=("MONETARY_TOTAL",),
        period=APRIL,
        group_by="COMPANY",
        order_by_metric="MONETARY_TOTAL",
        top_n=5,
    )
    sql, params = qb.build_breakdown_query(spec, "postgres")
    assert sql == (
        "SELECT COALESCE(COMPANY, 'Unassigned') AS COMPANY, "
        'SUM(AMOUNT_USD) AS "MONETARY_TOTAL"\n'
        "FROM synthetic.w_marine_gl_source_ai\n"
        "WHERE PERIOD_DATE >= %s AND PERIOD_DATE < %s "
        "AND COALESCE(CLASS4,'') <> 'Volume'\n"
        "GROUP BY 1\n"
        'ORDER BY "MONETARY_TOTAL" DESC NULLS LAST\n'
        "LIMIT %s")
    assert params == [dt.date(2026, 4, 1), dt.date(2026, 5, 1), 5]


def test_gl_breakdown_by_class1_postgres_uses_unassigned_placeholder():
    """The certified-placeholder case, on the column the rule was written
    for: CLASS1 is NULL on ~76% of GL rows, and ontology.yml requires
    `COALESCE(<col>,'Unassigned')` on every GL GROUP BY. Both COALESCE sites
    — the group-by projection AND the filter predicate — must render
    'Unassigned', not the default 'Unknown' the sales snapshots still use.
    COMPANY is filtered here purely so the filter site appears in the same
    snapshot as the projection site."""
    spec = BreakdownQuerySpec(
        entity="W_MARINE_GL_SOURCE_AI",
        metrics=("MONETARY_TOTAL",),
        period=APRIL,
        group_by="CLASS1",
        order_by_metric="MONETARY_TOTAL",
        top_n=10,
        filters={"COMPANY": ("Poseidon Marine Fuels Ltd",)},
    )
    sql, params = qb.build_breakdown_query(spec, "postgres")
    assert sql == (
        "SELECT COALESCE(CLASS1, 'Unassigned') AS CLASS1, "
        'SUM(AMOUNT_USD) AS "MONETARY_TOTAL"\n'
        "FROM synthetic.w_marine_gl_source_ai\n"
        "WHERE PERIOD_DATE >= %s AND PERIOD_DATE < %s "
        "AND COALESCE(COMPANY, 'Unassigned') IN (%s) "
        "AND COALESCE(CLASS4,'') <> 'Volume'\n"
        "GROUP BY 1\n"
        'ORDER BY "MONETARY_TOTAL" DESC NULLS LAST\n'
        "LIMIT %s")
    assert params == [
        dt.date(2026, 4, 1), dt.date(2026, 5, 1), "Poseidon Marine Fuels Ltd", 10,
    ]


def test_volume_mode_class3_breakdown_postgres_drops_guard():
    """Volume mode (CLASS4 pinned to exactly ('Volume',)) drops the
    dual-purpose guard entirely — the filter itself already scopes
    AMOUNT_USD to one unit — under postgres; the guard drop isn't
    snowflake-specific, and postgres's usual NULLS LAST/plain-date rules
    still apply on top of it."""
    spec = BreakdownQuerySpec(
        entity="W_MARINE_GL_SOURCE_AI",
        metrics=("MONETARY_TOTAL",),
        period=APRIL,
        group_by="CLASS3",
        order_by_metric="MONETARY_TOTAL",
        top_n=5,
        filters={"CLASS4": ("Volume",)},
    )
    sql, params = qb.build_breakdown_query(spec, "postgres")
    assert sql == (
        "SELECT COALESCE(CLASS3, 'Unassigned') AS CLASS3, "
        'SUM(AMOUNT_USD) AS "MONETARY_TOTAL"\n'
        "FROM synthetic.w_marine_gl_source_ai\n"
        "WHERE PERIOD_DATE >= %s AND PERIOD_DATE < %s "
        "AND COALESCE(CLASS4, 'Unassigned') IN (%s)\n"
        "GROUP BY 1\n"
        'ORDER BY "MONETARY_TOTAL" DESC NULLS LAST\n'
        "LIMIT %s")
    assert params == [dt.date(2026, 4, 1), dt.date(2026, 5, 1), "Volume", 5]


# ---------------------------------------------------------------------------
# build_breakdown_query — snowflake
# ---------------------------------------------------------------------------


def test_breakdown_top_suppliers_by_volume_snowflake():
    """Snowflake ORDER BY has no NULLS LAST suffix; FQN table name; plain
    date comparison (LIFT_ETA_DATE is DATE-typed, not VARCHAR)."""
    spec = BreakdownQuerySpec(
        entity="MARINE_SALES_PLANNING_V",
        metrics=("VOLUME",),
        period=APRIL,
        group_by="SUPPLIER_NM",
        order_by_metric="VOLUME",
        top_n=5,
    )
    sql, params = qb.build_breakdown_query(spec, "snowflake")
    assert sql == (
        "SELECT COALESCE(SUPPLIER_NM, 'Unknown') AS SUPPLIER_NM, "
        'SUM(FIXED_TONS) AS "VOLUME"\n'
        "FROM SANDBOX.MCA.MARINE_SALES_PLANNING_V\n"
        "WHERE LIFT_ETA_DATE >= %s AND LIFT_ETA_DATE < %s\n"
        "GROUP BY 1\n"
        'ORDER BY "VOLUME" DESC\n'
        "LIMIT %s")
    assert params == [dt.date(2026, 4, 1), dt.date(2026, 5, 1), 5]


def test_volume_mode_class3_breakdown_snowflake_drops_guard():
    """Volume mode drops the dual-purpose guard under snowflake too, and
    CLASS3 is the certified required group_by — the hierarchy level
    immediately below the CLASS4 pivot (`hierarchy_levels`), computed from
    the loader's pivot fields, not a hardcoded name. This is the case that
    used to be a self-contradicting WHERE clause before volume mode:
    `CLASS4 = 'Volume'` and the guard `<> 'Volume'` can no longer both
    appear at once."""
    spec = BreakdownQuerySpec(
        entity="W_MARINE_GL_SOURCE_AI",
        metrics=("MONETARY_TOTAL",),
        period=APRIL,
        group_by="CLASS3",
        order_by_metric="MONETARY_TOTAL",
        top_n=5,
        filters={"CLASS4": ("Volume",)},
    )
    sql, params = qb.build_breakdown_query(spec, "snowflake")
    assert sql == (
        "SELECT COALESCE(CLASS3, 'Unassigned') AS CLASS3, "
        'SUM(AMOUNT_USD) AS "MONETARY_TOTAL"\n'
        "FROM SANDBOX.MCA.W_MARINE_GL_SOURCE_AI\n"
        "WHERE TO_DATE(PERIOD_DATE) >= %s AND TO_DATE(PERIOD_DATE) < %s "
        "AND COALESCE(CLASS4, 'Unassigned') IN (%s)\n"
        "GROUP BY 1\n"
        'ORDER BY "MONETARY_TOTAL" DESC\n'
        "LIMIT %s")
    assert params == [dt.date(2026, 4, 1), dt.date(2026, 5, 1), "Volume", 5]


def test_volume_mode_breakdown_duplicate_pivot_values_snowflake():
    """`_is_volume_mode` compares DISTINCT filter values, so a duplicate-
    laden tuple like `("Volume", "Volume")` is still volume mode — the
    guard stays dropped — even though it isn't the single-element tuple the
    simplest reading of the rule would expect. Rendering itself doesn't
    dedupe: the IN-list carries both %s params exactly as given."""
    spec = BreakdownQuerySpec(
        entity="W_MARINE_GL_SOURCE_AI",
        metrics=("MONETARY_TOTAL",),
        period=APRIL,
        group_by="CLASS3",
        order_by_metric="MONETARY_TOTAL",
        top_n=5,
        filters={"CLASS4": ("Volume", "Volume")},
    )
    sql, params = qb.build_breakdown_query(spec, "snowflake")
    assert sql == (
        "SELECT COALESCE(CLASS3, 'Unassigned') AS CLASS3, "
        'SUM(AMOUNT_USD) AS "MONETARY_TOTAL"\n'
        "FROM SANDBOX.MCA.W_MARINE_GL_SOURCE_AI\n"
        "WHERE TO_DATE(PERIOD_DATE) >= %s AND TO_DATE(PERIOD_DATE) < %s "
        "AND COALESCE(CLASS4, 'Unassigned') IN (%s, %s)\n"
        "GROUP BY 1\n"
        'ORDER BY "MONETARY_TOTAL" DESC\n'
        "LIMIT %s")
    assert params == [
        dt.date(2026, 4, 1), dt.date(2026, 5, 1), "Volume", "Volume", 5,
    ]


# ---------------------------------------------------------------------------
# build_dimension_values_query
# ---------------------------------------------------------------------------


def test_dimension_values_with_search_postgres():
    sql, params = qb.build_dimension_values_query(
        "MARINE_SALES_PLANNING_V", "LOC_NM", "Sing", "postgres")
    assert sql == (
        "SELECT DISTINCT LOC_NM\n"
        "FROM synthetic.marine_sales_planning_v\n"
        "WHERE LOC_NM IS NOT NULL AND LOC_NM ILIKE %s\n"
        "ORDER BY LOC_NM")
    assert params == ["%Sing%"]


def test_dimension_values_without_search_postgres():
    sql, params = qb.build_dimension_values_query(
        "MARINE_SALES_PLANNING_V", "LOC_NM", None, "postgres")
    assert sql == (
        "SELECT DISTINCT LOC_NM\n"
        "FROM synthetic.marine_sales_planning_v\n"
        "WHERE LOC_NM IS NOT NULL\n"
        "ORDER BY LOC_NM")
    assert params == []


def test_dimension_values_with_search_snowflake():
    """ILIKE is used on snowflake too — dialect only changes the table name."""
    sql, params = qb.build_dimension_values_query(
        "MARINE_SALES_PLANNING_V", "LOC_NM", "Sing", "snowflake")
    assert sql == (
        "SELECT DISTINCT LOC_NM\n"
        "FROM SANDBOX.MCA.MARINE_SALES_PLANNING_V\n"
        "WHERE LOC_NM IS NOT NULL AND LOC_NM ILIKE %s\n"
        "ORDER BY LOC_NM")
    assert params == ["%Sing%"]


def test_gl_dimension_values_with_search_snowflake():
    """Dimension-values queries never touch the dual-purpose guard (that
    clause is only ever appended inside `_where_clause`, which this builder
    doesn't call) — this case exercises the one snowflake/entity combination
    the existing snapshots don't: W_MARINE_GL_SOURCE_AI's FQN table name."""
    sql, params = qb.build_dimension_values_query(
        "W_MARINE_GL_SOURCE_AI", "COMPANY", "Acme", "snowflake")
    assert sql == (
        "SELECT DISTINCT COMPANY\n"
        "FROM SANDBOX.MCA.W_MARINE_GL_SOURCE_AI\n"
        "WHERE COMPANY IS NOT NULL AND COMPANY ILIKE %s\n"
        "ORDER BY COMPANY")
    assert params == ["%Acme%"]


def test_dimension_values_query_rejects_non_dimension_column():
    with pytest.raises(qb.SpecValidationError) as exc_info:
        qb.build_dimension_values_query(
            "MARINE_SALES_PLANNING_V", "GROSS_PROFIT", None, "postgres")
    assert str(exc_info.value) == "'GROSS_PROFIT' is not a dimension of MARINE_SALES_PLANNING_V"


# ---------------------------------------------------------------------------
# build_frame_query -- postgres / snowflake (Phase 17 PR A1, reports design 7.4)
# ---------------------------------------------------------------------------


def test_frame_by_customer_and_port_in_an_office_postgres():
    spec = FrameQuerySpec(
        entity="MARINE_SALES_PLANNING_V",
        metrics=("GP", "VOLUME"),
        period=APRIL,
        group_by=("CUST_NM", "LOC_NM"),
        filters={"CUSTOMER_TEAM_NAME": ("Rotterdam",)},
    )
    sql, params = qb.build_frame_query(spec, "postgres")
    assert sql == (
        "SELECT COALESCE(CUST_NM, 'Unknown') AS CUST_NM, "
        "COALESCE(LOC_NM, 'Unknown') AS LOC_NM, "
        'SUM(GROSS_PROFIT) AS "GP", SUM(FIXED_TONS) AS "VOLUME"\n'
        "FROM synthetic.marine_sales_planning_v\n"
        "WHERE LIFT_ETA_DATE >= %s AND LIFT_ETA_DATE < %s "
        "AND COALESCE(CUSTOMER_TEAM_NAME, 'Unknown') IN (%s)\n"
        "GROUP BY 1, 2"
    )
    assert params == [dt.date(2026, 4, 1), dt.date(2026, 5, 1), "Rotterdam"]


def test_frame_by_customer_and_port_in_an_office_snowflake():
    spec = FrameQuerySpec(
        entity="MARINE_SALES_PLANNING_V",
        metrics=("GP", "VOLUME"),
        period=APRIL,
        group_by=("CUST_NM", "LOC_NM"),
        filters={"CUSTOMER_TEAM_NAME": ("Rotterdam",)},
    )
    sql, params = qb.build_frame_query(spec, "snowflake")
    assert sql == (
        "SELECT COALESCE(CUST_NM, 'Unknown') AS CUST_NM, "
        "COALESCE(LOC_NM, 'Unknown') AS LOC_NM, "
        'SUM(GROSS_PROFIT) AS "GP", SUM(FIXED_TONS) AS "VOLUME"\n'
        "FROM SANDBOX.MCA.MARINE_SALES_PLANNING_V\n"
        "WHERE LIFT_ETA_DATE >= %s AND LIFT_ETA_DATE < %s "
        "AND COALESCE(CUSTOMER_TEAM_NAME, 'Unknown') IN (%s)\n"
        "GROUP BY 1, 2"
    )
    assert params == [dt.date(2026, 4, 1), dt.date(2026, 5, 1), "Rotterdam"]


def test_frame_with_the_report_six_way_group_by_and_no_filter_postgres():
    spec = FrameQuerySpec(
        entity="MARINE_SALES_PLANNING_V",
        metrics=("GP", "VOLUME", "NUM_WON", "NUM_INQUIRIES", "NUM_LOST"),
        period=APRIL,
        group_by=(
            "CUST_NM",
            "SUPPLIER_NM",
            "LOC_NM",
            "CUSTOMER_TEAM_NAME",
            "PRIMARY_SUPPLY_TEAM_OFFICE",
            "DEAL_CLASSIFICATION_TRADE_CUT",
        ),
    )
    sql, params = qb.build_frame_query(spec, "postgres")
    assert sql.startswith("SELECT COALESCE(CUST_NM, 'Unknown') AS CUST_NM, ")
    assert sql.endswith("\nGROUP BY 1, 2, 3, 4, 5, 6")
    assert "ORDER BY" not in sql and "LIMIT" not in sql and "HAVING" not in sql
    assert 'SUM("#_INQUIRIES") - SUM("#_FIXTURES") AS "NUM_LOST"' in sql
    assert params == [dt.date(2026, 4, 1), dt.date(2026, 5, 1)]


def test_frame_refuses_win_rate():
    spec = FrameQuerySpec(
        entity="MARINE_SALES_PLANNING_V",
        metrics=("GP", "WIN_RATE"),
        period=APRIL,
        group_by=("CUST_NM",),
    )
    with pytest.raises(qb.SpecValidationError, match="WIN_RATE is a ratio"):
        qb.build_frame_query(spec, "postgres")


def test_frame_refuses_an_empty_group_by():
    spec = FrameQuerySpec(
        entity="MARINE_SALES_PLANNING_V", metrics=("GP",), period=APRIL, group_by=()
    )
    with pytest.raises(qb.SpecValidationError, match="at least one group_by column"):
        qb.build_frame_query(spec, "postgres")


def test_frame_refuses_a_repeated_group_by_column():
    spec = FrameQuerySpec(
        entity="MARINE_SALES_PLANNING_V",
        metrics=("GP",),
        period=APRIL,
        group_by=("CUST_NM", "CUST_NM"),
    )
    with pytest.raises(qb.SpecValidationError, match="group_by repeats 'CUST_NM'"):
        qb.build_frame_query(spec, "postgres")


def test_frame_refuses_a_non_dimension_column():
    spec = FrameQuerySpec(
        entity="MARINE_SALES_PLANNING_V",
        metrics=("GP",),
        period=APRIL,
        group_by=("GROSS_PROFIT",),
    )
    with pytest.raises(qb.SpecValidationError, match="is not a dimension of"):
        qb.build_frame_query(spec, "postgres")


def test_frame_refuses_volume_mode():
    spec = FrameQuerySpec(
        entity="W_MARINE_GL_SOURCE_AI",
        metrics=("MONETARY_TOTAL",),
        period=APRIL,
        group_by=("CLASS3",),
        filters={"CLASS4": ("Volume",)},
    )
    with pytest.raises(qb.SpecValidationError, match="frames are not allowed in volume mode"):
        qb.build_frame_query(spec, "snowflake")


def test_frame_carries_row_scope_last_like_the_other_builders(fixture_ontology):
    """Same injected-ontology shape the row-scope tests below use: the
    scope predicate is the LAST condition and its value the LAST param."""
    spec = FrameQuerySpec(
        entity="SCOPED_FIXTURE_V",
        metrics=("GP",),
        period=APRIL,
        group_by=("CUST_NM",),
        scope_value=SCOPE_VALUE,
    )
    sql, params = qb.build_frame_query(spec, "postgres")
    assert sql == (
        "SELECT COALESCE(CUST_NM, 'Unknown') AS CUST_NM, SUM(GROSS_PROFIT) AS \"GP\"\n"
        "FROM synthetic.scoped_fixture_v\n"
        "WHERE LIFT_ETA_DATE >= %s AND LIFT_ETA_DATE < %s AND PRIMARY_BRKR = %s\n"
        "GROUP BY 1"
    )
    assert params == [dt.date(2026, 4, 1), dt.date(2026, 5, 1), SCOPE_VALUE]



def test_frame_by_port_and_month_postgres():
    spec = FrameQuerySpec(
        entity="MARINE_SALES_PLANNING_V",
        metrics=("GP",),
        period=PeriodWindow(dt.date(2025, 1, 1), dt.date(2026, 1, 1)),
        group_by=("LOC_NM", "MONTH"),
        filters={"CUST_NM": ("Northstar Lines",)},
    )
    sql, params = qb.build_frame_query(spec, "postgres")
    assert sql == (
        "SELECT COALESCE(LOC_NM, 'Unknown') AS LOC_NM, "
        "CAST(DATE_TRUNC('month', LIFT_ETA_DATE) AS DATE) AS \"MONTH\", "
        'SUM(GROSS_PROFIT) AS "GP"\n'
        "FROM synthetic.marine_sales_planning_v\n"
        "WHERE LIFT_ETA_DATE >= %s AND LIFT_ETA_DATE < %s "
        "AND COALESCE(CUST_NM, 'Unknown') IN (%s)\n"
        "GROUP BY 1, 2"
    )
    assert params == [dt.date(2025, 1, 1), dt.date(2026, 1, 1), "Northstar Lines"]


def test_frame_by_quarter_on_the_gl_view_wraps_the_varchar_date_snowflake():
    spec = FrameQuerySpec(
        entity="W_MARINE_GL_SOURCE_AI",
        metrics=("MONETARY_TOTAL",),
        period=PeriodWindow(dt.date(2025, 1, 1), dt.date(2026, 1, 1)),
        group_by=("QUARTER",),
    )
    sql, _ = qb.build_frame_query(spec, "snowflake")
    assert sql.startswith(
        "SELECT CAST(DATE_TRUNC('quarter', TO_DATE(PERIOD_DATE)) AS DATE) AS \"QUARTER\", "
    )
    assert "GROUP BY 1" in sql


def test_frame_by_year_alone_postgres():
    spec = FrameQuerySpec(
        entity="MARINE_SALES_PLANNING_V",
        metrics=("GP", "VOLUME"),
        period=PeriodWindow(dt.date(2024, 1, 1), dt.date(2026, 1, 1)),
        group_by=("YEAR",),
    )
    sql, _ = qb.build_frame_query(spec, "postgres")
    assert sql.startswith("SELECT CAST(DATE_TRUNC('year', LIFT_ETA_DATE) AS DATE) AS \"YEAR\", ")


def test_frame_refuses_two_time_buckets():
    spec = FrameQuerySpec(
        entity="MARINE_SALES_PLANNING_V", metrics=("GP",), period=APRIL, group_by=("MONTH", "YEAR")
    )
    with pytest.raises(qb.SpecValidationError, match="at most one time bucket"):
        qb.build_frame_query(spec, "postgres")


def test_frame_still_refuses_a_non_dimension_that_is_not_a_bucket():
    spec = FrameQuerySpec(
        entity="MARINE_SALES_PLANNING_V", metrics=("GP",), period=APRIL, group_by=("GROSS_PROFIT",)
    )
    with pytest.raises(qb.SpecValidationError, match="is not a dimension"):
        qb.build_frame_query(spec, "postgres")


def test_a_bucket_name_in_filters_is_still_not_a_dimension():
    spec = FrameQuerySpec(
        entity="MARINE_SALES_PLANNING_V",
        metrics=("GP",),
        period=APRIL,
        group_by=("LOC_NM",),
        filters={"MONTH": ("2025-01-01",)},
    )
    with pytest.raises(qb.SpecValidationError, match="'MONTH' is not a dimension"):
        qb.build_frame_query(spec, "postgres")

# ---------------------------------------------------------------------------
# build_months_query
# ---------------------------------------------------------------------------


def test_months_query_with_an_office_filter_postgres():
    sql, params = qb.build_months_query(
        "MARINE_SALES_PLANNING_V", {"CUSTOMER_TEAM_NAME": ("Rotterdam",)}, "postgres"
    )
    assert sql == (
        'SELECT DISTINCT CAST(DATE_TRUNC(\'month\', LIFT_ETA_DATE) AS DATE) AS "MONTH"\n'
        "FROM synthetic.marine_sales_planning_v\n"
        "WHERE COALESCE(CUSTOMER_TEAM_NAME, 'Unknown') IN (%s)\n"
        "ORDER BY 1"
    )
    assert params == ["Rotterdam"]


def test_months_query_without_filters_omits_the_where_line_snowflake():
    sql, params = qb.build_months_query("MARINE_SALES_PLANNING_V", {}, "snowflake")
    assert sql == (
        'SELECT DISTINCT CAST(DATE_TRUNC(\'month\', LIFT_ETA_DATE) AS DATE) AS "MONTH"\n'
        "FROM SANDBOX.MCA.MARINE_SALES_PLANNING_V\n"
        "ORDER BY 1"
    )
    assert params == []


def test_months_query_on_gl_snowflake_wraps_the_varchar_date():
    sql, _ = qb.build_months_query("W_MARINE_GL_SOURCE_AI", {}, "snowflake")
    assert sql.startswith(
        'SELECT DISTINCT CAST(DATE_TRUNC(\'month\', TO_DATE(PERIOD_DATE)) AS DATE) AS "MONTH"\n'
    )


def _gl_exclusion() -> str:
    from poseidon.core.ontology.loader import get_ontology

    return get_ontology().entity("W_MARINE_GL_SOURCE_AI").dual_purpose_exclusion


def test_months_query_applies_the_dual_purpose_exclusion_on_gl_postgres():
    sql, params = qb.build_months_query("W_MARINE_GL_SOURCE_AI", {}, "postgres")
    assert sql == (
        'SELECT DISTINCT CAST(DATE_TRUNC(\'month\', PERIOD_DATE) AS DATE) AS "MONTH"\n'
        "FROM synthetic.w_marine_gl_source_ai\n"
        f"WHERE {_gl_exclusion()}\n"
        "ORDER BY 1"
    )
    assert params == []


def test_months_query_applies_the_dual_purpose_exclusion_on_gl_snowflake():
    sql, params = qb.build_months_query("W_MARINE_GL_SOURCE_AI", {}, "snowflake")
    assert sql == (
        'SELECT DISTINCT CAST(DATE_TRUNC(\'month\', TO_DATE(PERIOD_DATE)) AS DATE) AS "MONTH"\n'
        "FROM SANDBOX.MCA.W_MARINE_GL_SOURCE_AI\n"
        f"WHERE {_gl_exclusion()}\n"
        "ORDER BY 1"
    )
    assert params == []


def test_months_query_has_no_exclusion_on_sales():
    for dialect in ("postgres", "snowflake"):
        sql, _ = qb.build_months_query("MARINE_SALES_PLANNING_V", {}, dialect)
        assert "CLASS4" not in sql


# ---------------------------------------------------------------------------
# build_period_range_query
# ---------------------------------------------------------------------------


def test_period_range_marine_sales_postgres():
    sql, params = qb.build_period_range_query("MARINE_SALES_PLANNING_V", "postgres")
    assert sql == (
        'SELECT MIN(LIFT_ETA_DATE) AS "MIN_DATE", MAX(LIFT_ETA_DATE) AS "MAX_DATE"\n'
        "FROM synthetic.marine_sales_planning_v")
    assert params == []


def test_period_range_gl_snowflake_wraps_to_date():
    """PERIOD_DATE is VARCHAR-typed: both MIN and MAX wrap it in TO_DATE(...)."""
    sql, params = qb.build_period_range_query("W_MARINE_GL_SOURCE_AI", "snowflake")
    assert sql == (
        'SELECT MIN(TO_DATE(PERIOD_DATE)) AS "MIN_DATE", '
        'MAX(TO_DATE(PERIOD_DATE)) AS "MAX_DATE"\n'
        "FROM SANDBOX.MCA.W_MARINE_GL_SOURCE_AI")
    assert params == []


# ---------------------------------------------------------------------------
# Validation errors — exact messages are part of the contract
# ---------------------------------------------------------------------------


def test_unknown_metric_raises():
    spec = MetricQuerySpec(
        entity="MARINE_SALES_PLANNING_V",
        metrics=("REVENUE",),
        period=APRIL,
    )
    with pytest.raises(qb.SpecValidationError) as exc_info:
        qb.build_metric_query(spec, "postgres")
    assert str(exc_info.value) == (
        "unknown metric 'REVENUE' for entity MARINE_SALES_PLANNING_V — "
        "certified: ['GP', 'MARGIN', 'NUM_INQUIRIES', 'NUM_LOST', 'NUM_WON', "
        "'VOLUME', 'WIN_RATE']")


def test_non_dimension_group_by_raises():
    spec = BreakdownQuerySpec(
        entity="MARINE_SALES_PLANNING_V",
        metrics=("GP",),
        period=APRIL,
        group_by="GROSS_PROFIT",
        order_by_metric="GP",
    )
    with pytest.raises(qb.SpecValidationError) as exc_info:
        qb.build_breakdown_query(spec, "postgres")
    assert str(exc_info.value) == "'GROSS_PROFIT' is not a dimension of MARINE_SALES_PLANNING_V"


def test_filter_on_unknown_column_raises():
    """PORT_NM is the hallucinated column from the shipped apps' negative
    constraints — it isn't a certified column at all (the real one is LOC_NM)."""
    spec = MetricQuerySpec(
        entity="MARINE_SALES_PLANNING_V",
        metrics=("GP",),
        period=APRIL,
        filters={"PORT_NM": ("Singapore",)},
    )
    with pytest.raises(qb.SpecValidationError) as exc_info:
        qb.build_metric_query(spec, "postgres")
    assert str(exc_info.value) == "'PORT_NM' is not a dimension of MARINE_SALES_PLANNING_V"


def test_empty_filter_values_raises():
    """A filter column whose value collection is EMPTY used to render an
    invalid `IN ()` (a syntax error on both dialects) instead of failing —
    it is now refused before rendering, in both spec shapes. The message is
    asserted by exact equality, snapshot-style: it is part of the contract,
    not an informal hint."""
    metric_spec = MetricQuerySpec(
        entity="MARINE_SALES_PLANNING_V",
        metrics=("GP",),
        period=APRIL,
        filters={"LOC_NM": ()},
    )
    with pytest.raises(qb.SpecValidationError) as exc_info:
        qb.build_metric_query(metric_spec, "postgres")
    assert str(exc_info.value) == (
        "filter on 'LOC_NM' has no values — omit the column or provide "
        "at least one value")

    breakdown_spec = BreakdownQuerySpec(
        entity="MARINE_SALES_PLANNING_V",
        metrics=("GP",),
        period=APRIL,
        group_by="CUST_NM",
        order_by_metric="GP",
        filters={"LOC_NM": ()},
    )
    with pytest.raises(qb.SpecValidationError) as exc_info:
        qb.build_breakdown_query(breakdown_spec, "postgres")
    assert str(exc_info.value) == (
        "filter on 'LOC_NM' has no values — omit the column or provide "
        "at least one value")


def test_inverted_period_window_raises():
    """`PeriodWindow` rejects `start >= end` at construction — before any
    builder call — so an inverted window can never reach SQL and quietly
    return "no data". Both the strictly-inverted case and the degenerate
    `start == end` case (a half-open window with coincident bounds is empty
    by definition) raise, with the same message shape."""
    with pytest.raises(ValueError) as exc_info:
        PeriodWindow(dt.date(2026, 5, 1), dt.date(2026, 4, 1))
    assert str(exc_info.value) == (
        "period window start 2026-05-01 must be before end 2026-04-01")

    with pytest.raises(ValueError) as exc_info:
        PeriodWindow(dt.date(2026, 4, 1), dt.date(2026, 4, 1))
    assert str(exc_info.value) == (
        "period window start 2026-04-01 must be before end 2026-04-01")


def test_order_by_metric_not_in_metrics_raises():
    spec = BreakdownQuerySpec(
        entity="MARINE_SALES_PLANNING_V",
        metrics=("GP",),
        period=APRIL,
        group_by="LOC_NM",
        order_by_metric="VOLUME",
    )
    with pytest.raises(qb.SpecValidationError) as exc_info:
        qb.build_breakdown_query(spec, "postgres")
    assert str(exc_info.value) == (
        "order_by_metric 'VOLUME' must be one of the requested metrics ('GP',)")


def test_top_n_less_than_one_raises():
    spec = BreakdownQuerySpec(
        entity="MARINE_SALES_PLANNING_V",
        metrics=("GP",),
        period=APRIL,
        group_by="LOC_NM",
        order_by_metric="GP",
        top_n=0,
    )
    with pytest.raises(qb.SpecValidationError) as exc_info:
        qb.build_breakdown_query(spec, "postgres")
    assert str(exc_info.value) == "top_n must be >= 1, got 0"


def test_unknown_entity_raises_loader_keyerror():
    """Entity resolution delegates to the loader — its KeyError passes
    through unwrapped, not a SpecValidationError."""
    spec = MetricQuerySpec(
        entity="NOT_AN_ENTITY",
        metrics=("GP",),
        period=APRIL,
    )
    with pytest.raises(KeyError, match="unknown entity 'NOT_AN_ENTITY'"):
        qb.build_metric_query(spec, "postgres")


def test_volume_mode_metric_query_rejects_single_aggregate():
    """CLASS4 pinned to exactly ('Volume',) on a plain MetricQuerySpec is
    volume mode — refused outright, since a single aggregate mixes
    incompatible units (tons, gallons, ...) across CLASS3 categories. The
    message is built from the entity's own pivot fields (never a hardcoded
    'CLASS4'/'Volume' literal) plus the computed required breakdown level."""
    spec = MetricQuerySpec(
        entity="W_MARINE_GL_SOURCE_AI",
        metrics=("MONETARY_TOTAL",),
        period=APRIL,
        filters={"CLASS4": ("Volume",)},
    )
    with pytest.raises(qb.SpecValidationError) as exc_info:
        qb.build_metric_query(spec, "postgres")
    assert str(exc_info.value) == (
        "CLASS4 = 'Volume' is unit-mixed — a single aggregate is not "
        "allowed; use a breakdown grouped by CLASS3")


def test_volume_mode_breakdown_wrong_group_by_rejects():
    """Volume mode further restricts group_by to CLASS3 (the hierarchy
    level immediately below the CLASS4 pivot) — COMPANY is a perfectly
    certified dimension of this entity outside volume mode (see
    `test_gl_breakdown_by_company_postgres_dual_purpose_and_plain_date`),
    but not once CLASS4 is pinned to 'Volume'."""
    spec = BreakdownQuerySpec(
        entity="W_MARINE_GL_SOURCE_AI",
        metrics=("MONETARY_TOTAL",),
        period=APRIL,
        group_by="COMPANY",
        order_by_metric="MONETARY_TOTAL",
        top_n=5,
        filters={"CLASS4": ("Volume",)},
    )
    with pytest.raises(qb.SpecValidationError) as exc_info:
        qb.build_breakdown_query(spec, "postgres")
    assert str(exc_info.value) == (
        "volume-mode breakdowns must group by CLASS3 "
        "(each CLASS3 is one unit); got 'COMPANY'")


def test_volume_mode_required_group_by_defensive_errors():
    """`_volume_mode_required_group_by`'s two defensive branches are
    unreachable through `build_metric_query`/`build_breakdown_query` against
    the vendored ontology — W_MARINE_GL_SOURCE_AI's CLASS4 pivot is always
    present in `hierarchy_levels` and is never the last (narrowest) level —
    so both are exercised directly here, against synthetic `Entity` objects
    constructed inline rather than the loaded ontology."""
    pivot_not_a_level = Entity(
        name="SYNTHETIC_MISSING_PIVOT",
        fqn="X.Y.SYNTHETIC_MISSING_PIVOT",
        hierarchy_levels=["L1", "L2"],
        dual_purpose_pivot_column="NOT_A_LEVEL",
        dual_purpose_pivot_value="Volume",
    )
    with pytest.raises(qb.SpecValidationError) as exc_info:
        qb._volume_mode_required_group_by(pivot_not_a_level)
    assert str(exc_info.value) == (
        "pivot column 'NOT_A_LEVEL' is not a hierarchy level of SYNTHETIC_MISSING_PIVOT")

    pivot_is_last_level = Entity(
        name="SYNTHETIC_LAST_LEVEL",
        fqn="X.Y.SYNTHETIC_LAST_LEVEL",
        hierarchy_levels=["L1", "L2", "PIVOT"],
        dual_purpose_pivot_column="PIVOT",
        dual_purpose_pivot_value="Volume",
    )
    with pytest.raises(qb.SpecValidationError) as exc_info:
        qb._volume_mode_required_group_by(pivot_is_last_level)
    assert str(exc_info.value) == (
        "pivot column 'PIVOT' has no level below it in SYNTHETIC_LAST_LEVEL")


# ---------------------------------------------------------------------------
# D16 row_scope (Phase 14 Task 6b) -- the dormant scope hook, mechanism only
#
# NO certified entity declares `row_scope`, which is exactly why every
# snapshot ABOVE this line is byte-unchanged by this feature: that is the
# regression pin (the certified side is pinned in test_ontology_loader.py's
# `test_no_certified_entity_declares_row_scope`). Everything below runs
# against FIXTURE entities injected in place of the loaded ontology, so a
# scope predicate can be pinned without any entity in ontology.yml declaring
# one.
# ---------------------------------------------------------------------------

# The value a resolved caller identity would supply -- `dev|...`-shaped, as
# every `UserContext.sub` in this codebase is.
SCOPE_VALUE = "dev|alice"

_FIXTURE_COLUMNS = {
    "LIFT_ETA_DATE": Column(
        name="LIFT_ETA_DATE", type="DATE", role="date", friendly="Lift ETA"),
    "CUST_NM": Column(name="CUST_NM", type="VARCHAR", role="dimension", friendly="Customer"),
    "PRIMARY_BRKR": Column(
        name="PRIMARY_BRKR", type="VARCHAR", role="dimension", friendly="Broker"),
    "GROSS_PROFIT": Column(
        name="GROSS_PROFIT", type="NUMBER", role="measure", friendly="Gross Profit"),
}
_FIXTURE_METRICS = {"GP": Metric(name="GP", sql="SUM(GROSS_PROFIT)", kind="sum")}

SCOPED = Entity(
    name="SCOPED_FIXTURE_V",
    fqn="SANDBOX.MCA.SCOPED_FIXTURE_V",
    date_column="LIFT_ETA_DATE",
    columns=_FIXTURE_COLUMNS,
    metrics=_FIXTURE_METRICS,
    row_scope=RowScope(column="PRIMARY_BRKR", claim="sub"),
)
EMAIL_SCOPED = Entity(
    name="EMAIL_SCOPED_FIXTURE_V",
    fqn="SANDBOX.MCA.EMAIL_SCOPED_FIXTURE_V",
    date_column="LIFT_ETA_DATE",
    columns=_FIXTURE_COLUMNS,
    metrics=_FIXTURE_METRICS,
    row_scope=RowScope(column="CUST_NM", claim="email"),
)
UNSCOPED = Entity(
    name="UNSCOPED_FIXTURE_V",
    fqn="SANDBOX.MCA.UNSCOPED_FIXTURE_V",
    date_column="LIFT_ETA_DATE",
    columns=_FIXTURE_COLUMNS,
    metrics=_FIXTURE_METRICS,
)

FIXTURE_ONTOLOGY = Ontology(
    version=2, entities={e.name: e for e in (SCOPED, EMAIL_SCOPED, UNSCOPED)}
)


@pytest.fixture
def fixture_ontology(monkeypatch):
    """Swap the loaded ontology for the fixture one, for one test. `_entity`
    reads `get_ontology` as a module global at call time, so patching the
    name on the module is enough -- no cache clearing, and the vendored
    ontology.yml is never touched."""
    monkeypatch.setattr(qb, "get_ontology", lambda: FIXTURE_ONTOLOGY)


def _metric_spec(entity: str, scope_value: str | None) -> MetricQuerySpec:
    return MetricQuerySpec(
        entity=entity, metrics=("GP",), period=APRIL, scope_value=scope_value)


def _frame_spec(entity: str, scope_value: str | None) -> FrameQuerySpec:
    return FrameQuerySpec(
        entity=entity,
        metrics=("GP",),
        period=APRIL,
        group_by=("CUST_NM",),
        scope_value=scope_value,
    )


def _breakdown_spec(entity: str, scope_value: str | None) -> BreakdownQuerySpec:
    return BreakdownQuerySpec(
        entity=entity,
        metrics=("GP",),
        period=APRIL,
        group_by="CUST_NM",
        order_by_metric="GP",
        top_n=5,
        scope_value=scope_value,
    )


# -- the four builders, both dialects, WITH a declared scope ----------------


def test_scoped_metric_query_postgres(fixture_ontology):
    """The scope predicate is appended LAST in the WHERE clause, as a bound
    parameter -- never interpolated into the SQL string."""
    sql, params = qb.build_metric_query(_metric_spec("SCOPED_FIXTURE_V", SCOPE_VALUE), "postgres")
    assert sql == (
        'SELECT SUM(GROSS_PROFIT) AS "GP"\n'
        "FROM synthetic.scoped_fixture_v\n"
        "WHERE LIFT_ETA_DATE >= %s AND LIFT_ETA_DATE < %s AND PRIMARY_BRKR = %s")
    assert params == [dt.date(2026, 4, 1), dt.date(2026, 5, 1), SCOPE_VALUE]


def test_scoped_metric_query_snowflake(fixture_ontology):
    sql, params = qb.build_metric_query(_metric_spec("SCOPED_FIXTURE_V", SCOPE_VALUE), "snowflake")
    assert sql == (
        'SELECT SUM(GROSS_PROFIT) AS "GP"\n'
        "FROM SANDBOX.MCA.SCOPED_FIXTURE_V\n"
        "WHERE LIFT_ETA_DATE >= %s AND LIFT_ETA_DATE < %s AND PRIMARY_BRKR = %s")
    assert params == [dt.date(2026, 4, 1), dt.date(2026, 5, 1), SCOPE_VALUE]


def test_scoped_breakdown_query_postgres(fixture_ontology):
    sql, params = qb.build_breakdown_query(
        _breakdown_spec("SCOPED_FIXTURE_V", SCOPE_VALUE), "postgres")
    assert sql == (
        "SELECT COALESCE(CUST_NM, 'Unknown') AS CUST_NM, SUM(GROSS_PROFIT) AS \"GP\"\n"
        "FROM synthetic.scoped_fixture_v\n"
        "WHERE LIFT_ETA_DATE >= %s AND LIFT_ETA_DATE < %s AND PRIMARY_BRKR = %s\n"
        "GROUP BY 1\n"
        'ORDER BY "GP" DESC NULLS LAST\n'
        "LIMIT %s")
    assert params == [dt.date(2026, 4, 1), dt.date(2026, 5, 1), SCOPE_VALUE, 5]


def test_scoped_breakdown_query_snowflake(fixture_ontology):
    """The scope param lands BEFORE the LIMIT param -- %s order in the string
    is the params-list order, which is what the driver binds against."""
    sql, params = qb.build_breakdown_query(
        _breakdown_spec("SCOPED_FIXTURE_V", SCOPE_VALUE), "snowflake")
    assert sql == (
        "SELECT COALESCE(CUST_NM, 'Unknown') AS CUST_NM, SUM(GROSS_PROFIT) AS \"GP\"\n"
        "FROM SANDBOX.MCA.SCOPED_FIXTURE_V\n"
        "WHERE LIFT_ETA_DATE >= %s AND LIFT_ETA_DATE < %s AND PRIMARY_BRKR = %s\n"
        "GROUP BY 1\n"
        'ORDER BY "GP" DESC\n'
        "LIMIT %s")
    assert params == [dt.date(2026, 4, 1), dt.date(2026, 5, 1), SCOPE_VALUE, 5]


def test_scoped_dimension_values_query_postgres(fixture_ontology):
    sql, params = qb.build_dimension_values_query(
        "SCOPED_FIXTURE_V", "CUST_NM", "Sing", "postgres", scope_value=SCOPE_VALUE)
    assert sql == (
        "SELECT DISTINCT CUST_NM\n"
        "FROM synthetic.scoped_fixture_v\n"
        "WHERE CUST_NM IS NOT NULL AND CUST_NM ILIKE %s AND PRIMARY_BRKR = %s\n"
        "ORDER BY CUST_NM")
    assert params == ["%Sing%", SCOPE_VALUE]


def test_scoped_dimension_values_query_snowflake(fixture_ontology):
    """Without a search term the scope predicate is the only condition after
    the NOT NULL guard -- a type-ahead list is scoped exactly like a metric."""
    sql, params = qb.build_dimension_values_query(
        "SCOPED_FIXTURE_V", "CUST_NM", None, "snowflake", scope_value=SCOPE_VALUE)
    assert sql == (
        "SELECT DISTINCT CUST_NM\n"
        "FROM SANDBOX.MCA.SCOPED_FIXTURE_V\n"
        "WHERE CUST_NM IS NOT NULL AND PRIMARY_BRKR = %s\n"
        "ORDER BY CUST_NM")
    assert params == [SCOPE_VALUE]


def test_scoped_period_range_query_postgres(fixture_ontology):
    """This builder renders no WHERE clause at all without a scope; with one
    it gains exactly that clause, in SELECT / FROM / WHERE order."""
    sql, params = qb.build_period_range_query(
        "SCOPED_FIXTURE_V", "postgres", scope_value=SCOPE_VALUE)
    assert sql == (
        'SELECT MIN(LIFT_ETA_DATE) AS "MIN_DATE", MAX(LIFT_ETA_DATE) AS "MAX_DATE"\n'
        "FROM synthetic.scoped_fixture_v\n"
        "WHERE PRIMARY_BRKR = %s")
    assert params == [SCOPE_VALUE]


def test_scoped_period_range_query_snowflake(fixture_ontology):
    sql, params = qb.build_period_range_query(
        "SCOPED_FIXTURE_V", "snowflake", scope_value=SCOPE_VALUE)
    assert sql == (
        'SELECT MIN(LIFT_ETA_DATE) AS "MIN_DATE", MAX(LIFT_ETA_DATE) AS "MAX_DATE"\n'
        "FROM SANDBOX.MCA.SCOPED_FIXTURE_V\n"
        "WHERE PRIMARY_BRKR = %s")
    assert params == [SCOPE_VALUE]


# -- an entity that declares NO row_scope renders exactly as it always did --


def test_unscoped_entity_renders_no_scope_predicate(fixture_ontology):
    """The control case for every snapshot above this section: same fixture
    columns, no `row_scope`, no scope_value -- and no predicate."""
    sql, params = qb.build_metric_query(_metric_spec("UNSCOPED_FIXTURE_V", None), "postgres")
    assert sql == (
        'SELECT SUM(GROSS_PROFIT) AS "GP"\n'
        "FROM synthetic.unscoped_fixture_v\n"
        "WHERE LIFT_ETA_DATE >= %s AND LIFT_ETA_DATE < %s")
    assert params == [dt.date(2026, 4, 1), dt.date(2026, 5, 1)]


# -- the fail-closed matrix: both directions, all four builders -------------

_DECLARED_NO_VALUE = (
    "SCOPED_FIXTURE_V declares row_scope on PRIMARY_BRKR (claim 'sub') but this "
    "query carries no scope_value -- refusing to build an unscoped query")

_UNDECLARED_BUT_SUPPLIED = (
    "UNSCOPED_FIXTURE_V declares no row_scope -- a scope_value must not be "
    "supplied for it")


def test_declared_row_scope_without_a_scope_value_is_refused_by_every_builder(fixture_ontology):
    """FAIL CLOSED. A call path that never threaded a scope value breaks
    LOUDLY the day an entity declares one -- it never silently renders the
    unscoped query and hands back every row."""
    with pytest.raises(qb.SpecValidationError) as exc_info:
        qb.build_metric_query(_metric_spec("SCOPED_FIXTURE_V", None), "postgres")
    assert str(exc_info.value) == _DECLARED_NO_VALUE

    with pytest.raises(qb.SpecValidationError) as exc_info:
        qb.build_breakdown_query(_breakdown_spec("SCOPED_FIXTURE_V", None), "postgres")
    assert str(exc_info.value) == _DECLARED_NO_VALUE

    with pytest.raises(qb.SpecValidationError) as exc_info:
        qb.build_dimension_values_query("SCOPED_FIXTURE_V", "CUST_NM", None, "postgres")
    assert str(exc_info.value) == _DECLARED_NO_VALUE

    with pytest.raises(qb.SpecValidationError) as exc_info:
        qb.build_period_range_query("SCOPED_FIXTURE_V", "postgres")
    assert str(exc_info.value) == _DECLARED_NO_VALUE

    with pytest.raises(qb.SpecValidationError) as exc_info:
        qb.build_frame_query(_frame_spec("SCOPED_FIXTURE_V", None), "postgres")
    assert str(exc_info.value) == _DECLARED_NO_VALUE

    with pytest.raises(qb.SpecValidationError) as exc_info:
        qb.build_months_query("SCOPED_FIXTURE_V", {}, "postgres")
    assert str(exc_info.value) == _DECLARED_NO_VALUE


def test_scope_value_for_an_undeclared_entity_is_refused_by_every_builder(fixture_ontology):
    """The symmetric half. A caller that believes scoping applies where the
    ontology certifies none is a bug -- silently ignoring the value would let
    that belief survive all the way to a real entity that also has none."""
    with pytest.raises(qb.SpecValidationError) as exc_info:
        qb.build_metric_query(_metric_spec("UNSCOPED_FIXTURE_V", SCOPE_VALUE), "postgres")
    assert str(exc_info.value) == _UNDECLARED_BUT_SUPPLIED

    with pytest.raises(qb.SpecValidationError) as exc_info:
        qb.build_breakdown_query(_breakdown_spec("UNSCOPED_FIXTURE_V", SCOPE_VALUE), "postgres")
    assert str(exc_info.value) == _UNDECLARED_BUT_SUPPLIED

    with pytest.raises(qb.SpecValidationError) as exc_info:
        qb.build_dimension_values_query(
            "UNSCOPED_FIXTURE_V", "CUST_NM", None, "postgres", scope_value=SCOPE_VALUE)
    assert str(exc_info.value) == _UNDECLARED_BUT_SUPPLIED

    with pytest.raises(qb.SpecValidationError) as exc_info:
        qb.build_period_range_query("UNSCOPED_FIXTURE_V", "postgres", scope_value=SCOPE_VALUE)
    assert str(exc_info.value) == _UNDECLARED_BUT_SUPPLIED

    with pytest.raises(qb.SpecValidationError) as exc_info:
        qb.build_frame_query(_frame_spec("UNSCOPED_FIXTURE_V", SCOPE_VALUE), "postgres")
    assert str(exc_info.value) == _UNDECLARED_BUT_SUPPLIED

    with pytest.raises(qb.SpecValidationError) as exc_info:
        qb.build_months_query("UNSCOPED_FIXTURE_V", {}, "postgres", scope_value=SCOPE_VALUE)
    assert str(exc_info.value) == _UNDECLARED_BUT_SUPPLIED


def test_scoped_months_query_postgres(fixture_ontology):
    """Filter first, scope LAST; the scope value is the LAST bound param."""
    sql, params = qb.build_months_query(
        "SCOPED_FIXTURE_V", {"CUST_NM": ("Acme",)}, "postgres", scope_value=SCOPE_VALUE)
    assert sql == (
        "SELECT DISTINCT CAST(DATE_TRUNC('month', LIFT_ETA_DATE) AS DATE) AS \"MONTH\"\n"
        "FROM synthetic.scoped_fixture_v\n"
        "WHERE COALESCE(CUST_NM, 'Unknown') IN (%s) AND PRIMARY_BRKR = %s\n"
        "ORDER BY 1")
    assert params == ["Acme", SCOPE_VALUE]


def test_a_certified_entity_refuses_a_scope_value_too():
    """No fixture patch: against the REAL vendored ontology, no entity
    declares a row_scope, so supplying one is refused there as well -- the
    mechanism is live on certified entities, it simply has nothing to
    enforce yet."""
    with pytest.raises(qb.SpecValidationError) as exc_info:
        qb.build_metric_query(_metric_spec("MARINE_SALES_PLANNING_V", SCOPE_VALUE), "postgres")
    assert str(exc_info.value) == (
        "MARINE_SALES_PLANNING_V declares no row_scope -- a scope_value must "
        "not be supplied for it")


# -- resolve_row_scope_value: the UserContext -> scope value seam -----------

ALICE = UserContext(sub="dev|alice", email="alice@local", name="Alice", roles=("Poseidon:Sales",))
NO_EMAIL = UserContext(sub="dev|bob", email=None, name="Bob", roles=("Poseidon:Sales",))


def test_resolve_row_scope_value_is_none_when_the_entity_declares_none(fixture_ontology):
    """The whole codebase's answer today: every certified entity takes this
    branch, so every threaded call site passes `scope_value=None`."""
    assert qb.resolve_row_scope_value("UNSCOPED_FIXTURE_V", ALICE) is None


def test_resolve_row_scope_value_is_none_for_an_undeclared_entity_with_no_user(fixture_ontology):
    """No declaration means no identity requirement -- an unauthenticated dev
    CLI can still query an unscoped entity."""
    assert qb.resolve_row_scope_value("UNSCOPED_FIXTURE_V", None) is None


def test_resolve_row_scope_value_refuses_a_declared_entity_without_a_user(fixture_ontology):
    with pytest.raises(qb.SpecValidationError) as exc_info:
        qb.resolve_row_scope_value("SCOPED_FIXTURE_V", None)
    assert str(exc_info.value) == (
        "SCOPED_FIXTURE_V declares row_scope on PRIMARY_BRKR (claim 'sub') but "
        "there is no caller identity to read it from -- refusing to build an "
        "unscoped query")


def test_resolve_row_scope_value_refuses_an_empty_claim(fixture_ontology):
    """`email` is optional on UserContext: an identity carrying none cannot
    key an email-scoped entity, and falling back to another claim would scope
    the query to the wrong rows."""
    with pytest.raises(qb.SpecValidationError) as exc_info:
        qb.resolve_row_scope_value("EMAIL_SCOPED_FIXTURE_V", NO_EMAIL)
    assert str(exc_info.value) == (
        "EMAIL_SCOPED_FIXTURE_V declares row_scope on CUST_NM but the caller's "
        "'email' claim is empty -- refusing to build an unscoped query")


def test_resolve_row_scope_value_returns_the_named_claim(fixture_ontology):
    assert qb.resolve_row_scope_value("SCOPED_FIXTURE_V", ALICE) == "dev|alice"
    assert qb.resolve_row_scope_value("EMAIL_SCOPED_FIXTURE_V", ALICE) == "alice@local"


def test_resolve_row_scope_value_is_none_for_every_certified_entity():
    """The resolver against the REAL ontology -- the value every threaded
    call site actually passes today, for both queryable entities."""
    for entity in ("MARINE_SALES_PLANNING_V", "W_MARINE_GL_SOURCE_AI"):
        assert qb.resolve_row_scope_value(entity, ALICE) is None


def test_breakdown_asc_renders_order_by_asc_postgres():
    spec = BreakdownQuerySpec(
        entity="MARINE_SALES_PLANNING_V",
        metrics=("GP",),
        period=APRIL,
        group_by="LOC_NM",
        order_by_metric="GP",
        top_n=5,
        order="asc",
    )
    sql, params = qb.build_breakdown_query(spec, "postgres")
    assert sql.endswith('ORDER BY "GP" ASC NULLS LAST\nLIMIT %s')
    assert params[-1] == 5


def test_breakdown_default_order_is_unchanged_desc():
    spec = BreakdownQuerySpec(
        entity="MARINE_SALES_PLANNING_V",
        metrics=("GP",),
        period=APRIL,
        group_by="LOC_NM",
        order_by_metric="GP",
    )
    sql, _ = qb.build_breakdown_query(spec, "snowflake")
    assert sql.endswith('ORDER BY "GP" DESC\nLIMIT %s')


def test_breakdown_rejects_an_unknown_order():
    spec = BreakdownQuerySpec(
        entity="MARINE_SALES_PLANNING_V",
        metrics=("GP",),
        period=APRIL,
        group_by="LOC_NM",
        order_by_metric="GP",
        order="sideways",
    )
    with pytest.raises(qb.SpecValidationError, match="order must be 'desc' or 'asc'"):
        qb.build_breakdown_query(spec, "postgres")
