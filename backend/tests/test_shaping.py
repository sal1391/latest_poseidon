"""Row shaping with an explicit dialect (``poseidon.core.data._shaping``)."""

from datetime import date
from decimal import Decimal

from poseidon.core.data import _shaping as sh
from poseidon.core.data import query_builder as qb
from poseidon.core.data.specs import (
    BreakdownQuerySpec,
    FrameQuerySpec,
    MetricQuerySpec,
    PeriodWindow,
)

ENTITY = "MARINE_SALES_PLANNING_V"
PERIOD = PeriodWindow(date(2026, 4, 1), date(2026, 5, 1))
FILTERS = {"LOC_NM": ("SINGAPORE",)}


class Recorder:
    """A ``fetch`` that records (sql, params, limit) and returns scripted rows."""

    def __init__(self, rows: list[tuple] | None = None) -> None:
        self.rows = rows or []
        self.calls: list[tuple] = []

    def __call__(self, sql, params, limit):
        self.calls.append((sql, list(params), limit))
        return self.rows


def _metric_spec(metrics=("VOLUME", "GP")):
    return MetricQuerySpec(entity=ENTITY, metrics=metrics, period=PERIOD, filters=FILTERS)


def _breakdown_spec():
    return BreakdownQuerySpec(
        entity=ENTITY,
        metrics=("GP",),
        period=PERIOD,
        group_by="LOC_NM",
        order_by_metric="GP",
        top_n=5,
        filters=FILTERS,
    )


def _frame_spec():
    return FrameQuerySpec(
        entity=ENTITY,
        metrics=("VOLUME", "GP"),
        period=PERIOD,
        group_by=("MONTH", "LOC_NM"),
        filters=FILTERS,
    )


def test_snowflake_dialect_sql_is_the_builders():
    d = "snowflake"
    cases = [
        (
            lambda f: sh.list_dimension_values(f, d, ENTITY, "LOC_NM", "SING", None),
            qb.build_dimension_values_query(ENTITY, "LOC_NM", "SING", d, scope_value=None),
        ),
        (
            lambda f: sh.available_periods(f, d, ENTITY, None),
            qb.build_period_range_query(ENTITY, d, scope_value=None),
        ),
        (
            lambda f: sh.list_months(f, d, ENTITY, FILTERS, None),
            qb.build_months_query(ENTITY, FILTERS, d, scope_value=None),
        ),
        (
            lambda f: sh.run_metric_query(f, d, _metric_spec()),
            qb.build_metric_query(_metric_spec(), d),
        ),
        (
            lambda f: sh.run_breakdown_query(f, d, _breakdown_spec()),
            qb.build_breakdown_query(_breakdown_spec(), d),
        ),
        (
            lambda f: sh.run_frame_query(f, d, _frame_spec()),
            qb.build_frame_query(_frame_spec(), d),
        ),
    ]
    for call, (sql, params) in cases:
        rec = Recorder()
        call(rec)
        assert len(rec.calls) == 1
        assert rec.calls[0][0] == sql
        assert rec.calls[0][1] == list(params)


def test_snowflake_dialect_decimal_becomes_float():
    rec = Recorder([(Decimal("12.50"), Decimal("3"))])
    spec = _metric_spec(("VOLUME", "NUM_WON"))
    result = sh.run_metric_query(rec, "snowflake", spec)
    assert result.values == {"VOLUME": 12.5, "NUM_WON": 3.0}
    assert all(type(v) is float for v in result.values.values())


def test_snowflake_dialect_metric_no_row_is_all_none():
    rec = Recorder([])
    result = sh.run_metric_query(rec, "snowflake", _metric_spec(("WIN_RATE", "GP")))
    assert result.values == {"WIN_RATE": None, "GP": None}


def test_dimension_values_fetch_uses_limit():
    rec = Recorder([("A",), ("B",)])
    out = sh.list_dimension_values(rec, "snowflake", ENTITY, "LOC_NM", None, None)
    assert out == ["A", "B"]
    assert rec.calls[0][2] == 200
