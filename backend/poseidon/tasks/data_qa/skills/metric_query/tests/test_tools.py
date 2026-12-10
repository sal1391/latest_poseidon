"""Offline, hand-authored contract tests for the skill's two pure tools.

``build_spec`` and ``format_parts`` never touch a database - every fixture
below is authored directly (no generator, no Postgres), so these tests pin
the mapping/rendering CONTRACT byte-for-byte: exact spec fields, exact part
dicts, exact proof lists. The pg-marked ``test_skill.py`` alongside this
module is what proves the same contract holds end to end against real
seeded data, through the registry.

The final section pins one thing ``skill.run`` itself owns rather than
either tool: the D16 ``row_scope`` threading (Phase 14 Task 6b).
``build_spec`` deliberately knows nothing about it -- ``skill.run`` is this
skill's only code with ``ctx.user`` in hand -- and ``test_skill.py`` is
``@pytest.mark.pg`` top to bottom, so the offline pin lives here, next to
the spec-shape tests it is really about.
"""

import datetime as dt
from dataclasses import replace

import pytest
from pydantic import ValidationError

from poseidon.core.config import Settings
from poseidon.core.data.client import (
    BreakdownResult,
    BreakdownRow,
    FrameResult,
    FrameRow,
    MetricResult,
    PeriodRange,
)
from poseidon.core.data.query_builder import TIME_BUCKETS
from poseidon.core.data.specs import (
    BreakdownQuerySpec,
    FrameQuerySpec,
    MetricQuerySpec,
    PeriodWindow,
)
from poseidon.core.identity import UserContext
from poseidon.core.skills.context import ConversationSlots, SkillContext
from poseidon.core.skills.result import text_part
from poseidon.tasks._shared.fragments import DimFilter, PeriodArg
from poseidon.tasks.data_qa.skills.metric_query.schema import Args
from poseidon.tasks.data_qa.skills.metric_query.skill import run
from poseidon.tasks.data_qa.skills.metric_query.tools.build_spec import build_spec, is_frame_path
from poseidon.tasks.data_qa.skills.metric_query.tools.compare_breakdown import (
    compare_breakdown_parts,
)
from poseidon.tasks.data_qa.skills.metric_query.tools.format_parts import (
    EMPTY_RESULT_PROOF,
    NO_DATA_TEXT,
    _round,
    change_format,
    column_format,
    format_parts,
    row_format,
)
from poseidon.tasks.data_qa.skills.metric_query.tools.frame_breakdown import (
    BUCKET_HEADERS,
    bucket_label,
    frame_breakdown_parts,
)
from poseidon.tasks.data_qa.skills.metric_query.tools.share_of_total import (
    denominator_spec,
    share_parts,
)

SALES = "MARINE_SALES_PLANNING_V"
APRIL = PeriodWindow(dt.date(2026, 4, 1), dt.date(2026, 5, 1))
_APRIL_ARG = PeriodArg(start=dt.date(2026, 4, 1), end=dt.date(2026, 5, 1))
PRIOR_APRIL = PeriodWindow(dt.date(2025, 4, 1), dt.date(2025, 5, 1))

# Present-and-non-blank is all Settings asks of this field; nothing in
# this module connects anywhere.
SETTINGS = Settings(
    _env_file=None,
    database_url="postgresql+psycopg://nobody:nope@127.0.0.1:1/void",
)


def _args(**overrides: object) -> Args:
    defaults: dict[str, object] = {
        "entity": SALES,
        "metrics": ["GP", "VOLUME"],
        "period": PeriodArg(start=dt.date(2026, 4, 1), end=dt.date(2026, 5, 1)),
    }
    defaults.update(overrides)
    return Args(**defaults)


# ---------------------------------------------------------------------------
# build_spec
# ---------------------------------------------------------------------------


def test_build_spec_plain_metric_query_maps_field_for_field():
    args = _args(filters=[DimFilter(column="LOC_NM", values=["Singapore"])])

    spec = build_spec(args)

    assert spec == MetricQuerySpec(
        entity=SALES,
        metrics=("GP", "VOLUME"),
        period=APRIL,
        filters={"LOC_NM": ("Singapore",)},
    )


def test_build_spec_breakdown_orders_by_first_metric():
    args = _args(metrics=["GP", "VOLUME", "MARGIN"], group_by="CUST_NM", top_n=5)

    spec = build_spec(args)

    assert spec == BreakdownQuerySpec(
        entity=SALES,
        metrics=("GP", "VOLUME", "MARGIN"),
        period=APRIL,
        group_by="CUST_NM",
        order_by_metric="GP",
        top_n=5,
        filters={},
    )


def test_build_spec_multiple_filters_become_a_tuple_mapping():
    args = _args(
        filters=[
            DimFilter(column="LOC_NM", values=["Singapore", "Rotterdam"]),
            DimFilter(column="CUST_NM", values=["Acme Shipping"]),
        ]
    )

    spec = build_spec(args)

    assert spec.filters == {
        "LOC_NM": ("Singapore", "Rotterdam"),
        "CUST_NM": ("Acme Shipping",),
    }


def test_build_spec_no_filters_is_an_empty_mapping():
    assert build_spec(_args()).filters == {}


def test_build_spec_ignores_compare_period_and_maps_the_primary_window():
    """``build_spec`` only ever reads ``args.period`` - ``compare_period`` is
    ``skill.run``'s signal to call it again on a period-swapped copy, not
    something this function branches on itself."""
    args = _args(compare_period=PeriodArg(start=dt.date(2025, 4, 1), end=dt.date(2025, 5, 1)))

    spec = build_spec(args)

    assert spec == MetricQuerySpec(entity=SALES, metrics=("GP", "VOLUME"), period=APRIL, filters={})


def test_build_spec_over_a_swapped_compare_period_maps_it_as_the_window():
    """The mechanism ``skill.run`` actually uses for a comparison: swap
    ``period`` for ``compare_period`` and call ``build_spec`` again."""
    args = _args(compare_period=PeriodArg(start=dt.date(2025, 4, 1), end=dt.date(2025, 5, 1)))
    compare_args = args.model_copy(update={"period": args.compare_period})

    spec = build_spec(compare_args)

    assert spec == MetricQuerySpec(
        entity=SALES, metrics=("GP", "VOLUME"), period=PRIOR_APRIL, filters={}
    )


# ---------------------------------------------------------------------------
# Args validation: breakdown + compare_period is legal; office scope defaults
# ---------------------------------------------------------------------------


def test_args_accepts_breakdown_combined_with_compare_period():
    """Phase 17 A2: a breakdown with a comparison window runs both windows
    and merges them into comparison tables, so the combination validates."""
    args = _args(
        group_by="CUST_NM",
        compare_period=PeriodArg(start=dt.date(2025, 4, 1), end=dt.date(2025, 5, 1)),
    )

    assert args.group_by == ["CUST_NM"]
    assert args.compare_period is not None
    assert args.scope == "office"


def test_args_accepts_scope_book():
    assert _args(scope="book").scope == "book"


# ---------------------------------------------------------------------------
# format_parts - breakdown
# ---------------------------------------------------------------------------

_BREAKDOWN_SPEC = BreakdownQuerySpec(
    entity=SALES,
    metrics=("GP", "VOLUME", "MARGIN"),
    period=APRIL,
    group_by="CUST_NM",
    order_by_metric="GP",
    top_n=5,
    filters={"LOC_NM": ("Singapore",)},
)

# The three phase-1 demo customers (profiles.yml's named, forced-Singapore
# customers) - hand-authored values, not pulled from any generator or DB.
# Crestline Freight is an all-lost group (no won fixtures): GP and VOLUME are
# both legitimately 0, and MARGIN is NULL (NULLIF guards the 0/0 divide) -
# exercising the "a real row can still carry a None cell" case.
_BREAKDOWN_RESULT = BreakdownResult(
    entity=SALES,
    group_by="CUST_NM",
    rows=[
        BreakdownRow(
            key="Northstar Lines", values={"GP": 125350.6, "VOLUME": 2504.3, "MARGIN": 50.037}
        ),
        BreakdownRow(
            key="Blue Anchor Marine", values={"GP": 98200.2, "VOLUME": 1980.9, "MARGIN": 49.566}
        ),
        BreakdownRow(key="Crestline Freight", values={"GP": 0.0, "VOLUME": 0.0, "MARGIN": None}),
    ],
)


def test_format_parts_breakdown_table_and_proof():
    parts, proof = format_parts(_BREAKDOWN_SPEC, _BREAKDOWN_RESULT, SETTINGS)

    assert parts == [
        {
            "kind": "table",
            "payload": {
                "columns": ["Customer", "Gross Profit", "Volume", "Margin"],
                "rows": [
                    ["Northstar Lines", 125351, 2504, 50.04],
                    ["Blue Anchor Marine", 98200, 1981, 49.57],
                    ["Crestline Freight", 0, 0, None],
                ],
                "formats": [None, "integer", "integer", None],
            },
        }
    ]
    assert proof == [
        "Entity: SANDBOX.MCA.MARINE_SALES_PLANNING_V",
        "Backend: synthetic",
        "Period: 2026-04-01..2026-05-01",
        "Filters: LOC_NM IN (Singapore)",
        "Group by: CUST_NM (top 5)",
        "Rows: 3",
    ]


def test_format_parts_breakdown_multi_column_filters_are_joined_with_and():
    spec = BreakdownQuerySpec(
        entity=SALES,
        metrics=("GP",),
        period=APRIL,
        group_by="CUST_NM",
        order_by_metric="GP",
        filters={"LOC_NM": ("Singapore", "Rotterdam"), "CUST_NM": ("Acme Shipping",)},
    )
    result = BreakdownResult(
        entity=SALES,
        group_by="CUST_NM",
        rows=[BreakdownRow(key="Acme Shipping", values={"GP": 100.0})],
    )

    _, proof = format_parts(spec, result, SETTINGS)

    assert "Filters: LOC_NM IN (Singapore, Rotterdam) AND CUST_NM IN (Acme Shipping)" in proof


def test_format_parts_breakdown_zero_rows_is_no_data():
    empty_result = BreakdownResult(entity=SALES, group_by="CUST_NM", rows=[])

    parts, proof = format_parts(_BREAKDOWN_SPEC, empty_result, SETTINGS)

    assert parts == [{"kind": "text", "payload": {"markdown": "No data for this selection."}}]
    assert proof == [
        "Entity: SANDBOX.MCA.MARINE_SALES_PLANNING_V",
        "Backend: synthetic",
        "Period: 2026-04-01..2026-05-01",
        "Filters: LOC_NM IN (Singapore)",
        "Group by: CUST_NM (top 5)",
        "Result: empty",
    ]


# ---------------------------------------------------------------------------
# format_parts - metric, no compare
# ---------------------------------------------------------------------------

_METRIC_SPEC = MetricQuerySpec(entity=SALES, metrics=("GP", "VOLUME"), period=APRIL, filters={})


def test_format_parts_metric_without_compare():
    result = MetricResult(entity=SALES, period=APRIL, values={"GP": 204000.4, "VOLUME": 4102.6})

    parts, proof = format_parts(_METRIC_SPEC, result, SETTINGS)

    assert parts == [
        {
            "kind": "table",
            "payload": {
                "columns": ["Metric", "Value"],
                "rows": [["Gross Profit", 204000], ["Volume", 4103]],
                "row_formats": [None, None],
            },
        }
    ]
    assert proof == [
        "Entity: SANDBOX.MCA.MARINE_SALES_PLANNING_V",
        "Backend: synthetic",
        "Period: 2026-04-01..2026-05-01",
        "Filters: none",
        "Metrics: 2 values",
    ]


def test_format_parts_metric_all_none_is_no_data():
    result = MetricResult(entity=SALES, period=APRIL, values={"GP": None, "VOLUME": None})

    parts, proof = format_parts(_METRIC_SPEC, result, SETTINGS)

    assert parts == [{"kind": "text", "payload": {"markdown": "No data for this selection."}}]
    assert proof == [
        "Entity: SANDBOX.MCA.MARINE_SALES_PLANNING_V",
        "Backend: synthetic",
        "Period: 2026-04-01..2026-05-01",
        "Filters: none",
        "Result: empty",
    ]


# ---------------------------------------------------------------------------
# format_parts - metric, WITH compare
# ---------------------------------------------------------------------------


def test_format_parts_metric_with_compare_builds_metric_grid():
    result = MetricResult(entity=SALES, period=APRIL, values={"GP": 204000.4, "VOLUME": 4102.6})
    compare_result = MetricResult(
        entity=SALES, period=PRIOR_APRIL, values={"GP": 180500.9, "VOLUME": 3900.2}
    )

    parts, proof = format_parts(
        _METRIC_SPEC, result, SETTINGS, compare_period=PRIOR_APRIL, compare_result=compare_result
    )

    assert parts == [
        {
            "kind": "metric_grid",
            "payload": {
                "periods": {
                    "a": {"start": "2026-04-01", "end": "2026-05-01"},
                    "b": {"start": "2025-04-01", "end": "2025-05-01"},
                },
                "metrics": [
                    {
                        "name": "GP",
                        "friendly": "Gross Profit",
                        "a": 204000,
                        "b": 180501,
                        "unit": "USD",
                    },
                    {
                        "name": "VOLUME",
                        "friendly": "Volume",
                        "a": 4103,
                        "b": 3900,
                        "unit": "tons",
                    },
                ],
            },
        }
    ]
    assert proof == [
        "Entity: SANDBOX.MCA.MARINE_SALES_PLANNING_V",
        "Backend: synthetic",
        "Period: 2026-04-01..2026-05-01",
        "Compare: 2025-04-01..2025-05-01",
        "Filters: none",
        "Metrics: 2 values",
    ]


def test_format_parts_compare_both_sides_empty_is_no_data():
    result = MetricResult(entity=SALES, period=APRIL, values={"GP": None, "VOLUME": None})
    compare_result = MetricResult(
        entity=SALES, period=PRIOR_APRIL, values={"GP": None, "VOLUME": None}
    )

    parts, proof = format_parts(
        _METRIC_SPEC, result, SETTINGS, compare_period=PRIOR_APRIL, compare_result=compare_result
    )

    assert parts == [{"kind": "text", "payload": {"markdown": "No data for this selection."}}]
    assert proof[-1] == "Result: empty"


def test_format_parts_compare_one_side_empty_is_still_a_real_answer():
    """Only one period being empty is a partial answer, not "no data" - the
    other period is real and must not be hidden behind a no-data message."""
    result = MetricResult(entity=SALES, period=APRIL, values={"GP": 204000.4, "VOLUME": 4102.6})
    compare_result = MetricResult(
        entity=SALES, period=PRIOR_APRIL, values={"GP": None, "VOLUME": None}
    )

    parts, proof = format_parts(
        _METRIC_SPEC, result, SETTINGS, compare_period=PRIOR_APRIL, compare_result=compare_result
    )

    assert parts[0]["kind"] == "metric_grid"
    gp_entry = next(m for m in parts[0]["payload"]["metrics"] if m["name"] == "GP")
    assert gp_entry["a"] == 204000
    assert gp_entry["b"] is None
    assert proof[-1] == "Metrics: 2 values"


# ---------------------------------------------------------------------------
# friendly-name display overrides (MARGIN/WIN_RATE/NUM_LOST)
# ---------------------------------------------------------------------------


def test_format_parts_margin_and_win_rate_use_the_display_override():
    """MARGIN's first depends_on column (GROSS_PROFIT) describes an INPUT to
    the ratio, not the ratio itself - using its friendly ("Gross Profit")
    would misname a USD/ton figure. Both are `kind: ratio`, so the general
    rule (kind == "sum" only) would already skip the column lookup and
    title-case their own name instead - _DISPLAY_OVERRIDES pins that same
    text explicitly rather than leaving it to coincide with the generic
    fallback. Values round to 2dp
    (MARGIN) and 3dp (WIN_RATE)."""
    spec = MetricQuerySpec(entity=SALES, metrics=("MARGIN", "WIN_RATE"), period=APRIL, filters={})
    result = MetricResult(entity=SALES, period=APRIL, values={"MARGIN": 50.037, "WIN_RATE": 0.612})

    parts, _ = format_parts(spec, result, SETTINGS)

    assert parts[0]["payload"]["rows"] == [["Margin", 50.04], ["Win Rate", 0.612]]


def test_format_parts_num_lost_and_num_inquiries_have_distinct_friendlies():
    """Regression: NUM_LOST (`kind: derived`) and NUM_INQUIRIES (`kind: sum`)
    both name "#_INQUIRIES" as their FIRST depends_on column. Before
    _DISPLAY_OVERRIDES existed, the plain "first depends_on column" rule gave
    both metrics the identical friendly "# Inquiries" - a real collision that
    would print two different numbers under one header in the same table.
    NUM_LOST is display-overridden to "# Lost"; NUM_INQUIRIES is unaffected
    (kind == "sum", so it still legitimately borrows the column's friendly)."""
    spec = MetricQuerySpec(
        entity=SALES, metrics=("NUM_INQUIRIES", "NUM_LOST"), period=APRIL, filters={}
    )
    result = MetricResult(
        entity=SALES, period=APRIL, values={"NUM_INQUIRIES": 120.0, "NUM_LOST": 45.0}
    )

    parts, _ = format_parts(spec, result, SETTINGS)

    rows = parts[0]["payload"]["rows"]
    assert rows == [["# Inquiries", 120], ["# Lost", 45]]
    labels = [row[0] for row in rows]
    assert len(set(labels)) == len(labels), "the two metrics must not share a label"


# ---------------------------------------------------------------------------
# D16 row_scope threading (Phase 14 Task 6b) - skill.run, not build_spec
# ---------------------------------------------------------------------------

_RESOLVER = "poseidon.tasks.data_qa.skills.metric_query.skill.resolve_row_scope_value"

ALICE = UserContext(sub="dev|alice", email="alice@local", name="Alice", roles=("Poseidon:Sales",))


class _RecordingDataClient:
    """Records the specs it is handed and answers with empty results - enough
    for ``format_parts`` to render a "No data" part, which is all these tests
    need past the spec itself."""

    def __init__(
        self,
        breakdown_rows: list[list[BreakdownRow]] | None = None,
        frame_rows: list[list[FrameRow]] | None = None,
    ) -> None:
        self.metric_specs: list[MetricQuerySpec] = []
        self.breakdown_specs: list[BreakdownQuerySpec] = []
        self.frame_specs: list[FrameQuerySpec] = []
        # One row list per breakdown / frame call, in call order; empty when unset.
        self._breakdown_rows = list(breakdown_rows or [])
        self._frame_rows = list(frame_rows or [])

    def list_dimension_values(self, *args: object, **kwargs: object) -> list[str]:
        raise AssertionError("metric_query must never list dimension values")

    def available_periods(self, *args: object, **kwargs: object) -> PeriodRange:
        raise AssertionError("metric_query must never query available periods")

    def run_metric_query(self, spec: MetricQuerySpec) -> MetricResult:
        self.metric_specs.append(spec)
        return MetricResult(
            entity=spec.entity, period=spec.period, values=dict.fromkeys(spec.metrics)
        )

    def run_breakdown_query(self, spec: BreakdownQuerySpec) -> BreakdownResult:
        self.breakdown_specs.append(spec)
        rows = self._breakdown_rows.pop(0) if self._breakdown_rows else []
        return BreakdownResult(entity=spec.entity, group_by=spec.group_by, rows=rows)

    def run_frame_query(self, spec: FrameQuerySpec) -> FrameResult:
        self.frame_specs.append(spec)
        rows = self._frame_rows.pop(0) if self._frame_rows else []
        return FrameResult(entity=spec.entity, group_by=tuple(spec.group_by), rows=rows)


def _ctx(
    client: _RecordingDataClient,
    user: object = ALICE,
    state: ConversationSlots | None = None,
) -> SkillContext:
    return SkillContext(
        data=client,
        settings=SETTINGS,
        user=user,
        state=ConversationSlots() if state is None else state,
    )


def test_run_consults_the_row_scope_resolver_with_the_caller_identity(monkeypatch):
    """The resolver is called with the spec's OWN entity and ``ctx.user``
    verbatim - not with a hardcoded entity, and not with None."""
    consulted: list[tuple[str, object]] = []

    def _spy(entity: str, user: object) -> str | None:
        consulted.append((entity, user))
        return None

    monkeypatch.setattr(_RESOLVER, _spy)
    client = _RecordingDataClient()

    result = run(_ctx(client), _args())

    assert result.ok is True
    assert consulted == [(SALES, ALICE)]


def test_run_threads_the_resolved_value_onto_both_windows_of_a_comparison(monkeypatch):
    """One resolution per dispatch, carried onto BOTH specs - a comparison
    must not leave its second window unscoped."""
    monkeypatch.setattr(_RESOLVER, lambda entity, user: "dev|alice")
    client = _RecordingDataClient()
    args = _args(compare_period=PeriodArg(start=dt.date(2025, 4, 1), end=dt.date(2025, 5, 1)))

    run(_ctx(client), args)

    assert [spec.scope_value for spec in client.metric_specs] == ["dev|alice", "dev|alice"]


def test_run_threads_the_resolved_value_onto_a_breakdown(monkeypatch):
    monkeypatch.setattr(_RESOLVER, lambda entity, user: "dev|alice")
    client = _RecordingDataClient()

    run(_ctx(client), _args(group_by="CUST_NM"))

    assert [spec.scope_value for spec in client.breakdown_specs] == ["dev|alice"]


def test_run_passes_scope_value_none_today_for_the_certified_entity():
    """The REAL resolver, no spy: MARINE_SALES_PLANNING_V declares no
    row_scope, so every spec this skill builds carries ``scope_value=None``
    -- the byte-identical query it built before the mechanism existed. This
    is the "mechanism without policy" pin at the call-site level."""
    client = _RecordingDataClient()

    run(_ctx(client), _args())

    assert client.metric_specs[0].scope_value is None


def test_run_still_works_for_a_dispatch_with_no_caller_identity():
    """``SkillContext.user`` defaults to None (every pre-Phase-9 call site,
    and the dev runner). An entity with no row_scope needs no identity, so
    the dispatch succeeds -- it is only a DECLARING entity that would refuse
    this call, loudly, as a 422."""
    client = _RecordingDataClient()

    result = run(_ctx(client, user=None), _args())

    assert result.ok is True
    assert client.metric_specs[0].scope_value is None


# ---------------------------------------------------------------------------
# compare_breakdown_parts - breakdown with comparison (Phase 17 A2)
# ---------------------------------------------------------------------------


def _breakdown_spec(period: PeriodWindow) -> BreakdownQuerySpec:
    return BreakdownQuerySpec(
        entity=SALES,
        metrics=("GP", "VOLUME"),
        period=period,
        group_by="CUST_NM",
        order_by_metric="GP",
        top_n=50,
        filters={},
    )


def _rows(**by_key: tuple[float, float]) -> list[BreakdownRow]:
    return [
        BreakdownRow(key=k, values={"GP": gp, "VOLUME": vol}) for k, (gp, vol) in by_key.items()
    ]


def _result(rows: list[BreakdownRow]) -> BreakdownResult:
    return BreakdownResult(entity=SALES, group_by="CUST_NM", rows=rows)


def test_compare_breakdown_parts_shape_and_driver():
    prior = _result(_rows(A=(100.0, 10.0), B=(200.0, 20.0)))
    current = _result(_rows(A=(150.0, 10.0), C=(50.0, 5.0)))

    parts, proof = compare_breakdown_parts(
        _breakdown_spec(APRIL), current, _breakdown_spec(PRIOR_APRIL), prior, SETTINGS, 5
    )

    assert [p["kind"] for p in parts] == ["table", "table"]
    gp_table, volume_table = (p["payload"] for p in parts)
    assert gp_table["columns"] == [
        "Customer",
        "Gross Profit prior",
        "Gross Profit current",
        "Change",
        "%",
        "Driver",
    ]
    # B fell 200 (lost); A and C each rose 50 - the tie breaks by key.
    assert gp_table["rows"] == [
        ["B", 200, 0, -200, -100.0, "lost"],
        ["A", 100, 150, 50, 50.0, "margin-driven"],
        ["C", 0, 50, 50, "new", "new"],
    ]
    assert volume_table["columns"] == [
        "Customer",
        "Volume prior",
        "Volume current",
        "Change",
        "%",
        "Driver",
    ]
    assert volume_table["rows"] == [
        ["B", 20, 0, -20, -100.0, "lost"],
        ["A", 10, 10, 0, 0.0, "margin-driven"],
        ["C", 0, 5, 5, "new", "new"],
    ]
    assert proof == [
        "Entity: SANDBOX.MCA.MARINE_SALES_PLANNING_V",
        "Backend: synthetic",
        "Period: 2026-04-01..2026-05-01",
        "Compare: 2025-04-01..2025-05-01",
        "Filters: none",
        "Group by: CUST_NM (top 5 shown; merged over the top 50 per window)",
        "Rows: 3 (merged over the top 50 per window)",
    ]
    assert "Group by: CUST_NM (top 5 shown; merged over the top 50 per window)" in proof
    assert not any(line == "Group by: CUST_NM (top 50)" for line in proof)


def test_compare_breakdown_parts_caps_at_top_n_and_omits_driver_without_volume():
    spec_c = replace(_breakdown_spec(APRIL), metrics=("GP",))
    spec_p = replace(_breakdown_spec(PRIOR_APRIL), metrics=("GP",))
    prior = _result([BreakdownRow(key=k, values={"GP": v}) for k, v in (("A", 10.0), ("B", 10.0))])
    current = _result(
        [BreakdownRow(key=k, values={"GP": v}) for k, v in (("A", 40.0), ("B", 15.0))]
    )

    parts, proof = compare_breakdown_parts(spec_c, current, spec_p, prior, SETTINGS, 1)

    assert parts == [
        {
            "kind": "table",
            "payload": {
                "columns": [
                    "Customer",
                    "Gross Profit prior",
                    "Gross Profit current",
                    "Change",
                    "%",
                ],
                "rows": [["A", 10, 40, 30, 300.0]],
                "formats": [None, "integer", "integer", "integer", None],
            },
        }
    ]
    assert proof[-1] == "Rows: 1 (merged over the top 50 per window)"


def test_compare_breakdown_parts_both_sides_empty_is_no_data():
    empty = _result([])

    parts, proof = compare_breakdown_parts(
        _breakdown_spec(APRIL), empty, _breakdown_spec(PRIOR_APRIL), empty, SETTINGS, 5
    )

    assert parts == [{"kind": "text", "payload": {"markdown": "No data for this selection."}}]
    assert proof[-1] == "Result: empty"
    assert "Compare: 2025-04-01..2025-05-01" in proof


# ---------------------------------------------------------------------------
# skill.run - office scope stamping from the carried office (Phase 17 A2)
# ---------------------------------------------------------------------------

_ROTTERDAM = ConversationSlots(office_column="CUSTOMER_TEAM_NAME", office_value="Rotterdam")
_STAMPED_LINE = "Office scope: CUSTOMER_TEAM_NAME = Rotterdam (carried; scope=office)"
_BOOK_LINE = "Office scope: book (carried office not applied)"
_PRIOR_ARG = PeriodArg(start=dt.date(2025, 4, 1), end=dt.date(2025, 5, 1))


def test_carried_office_is_stamped_on_every_spec():
    plain, compare, breakdown = (_RecordingDataClient() for _ in range(3))

    plain_res = run(_ctx(plain, state=_ROTTERDAM), _args())
    compare_res = run(_ctx(compare, state=_ROTTERDAM), _args(compare_period=_PRIOR_ARG))
    breakdown_res = run(_ctx(breakdown, state=_ROTTERDAM), _args(group_by="CUST_NM"))

    specs = [*plain.metric_specs, *compare.metric_specs, *breakdown.breakdown_specs]
    assert len(specs) == 4
    assert [spec.filters.get("CUSTOMER_TEAM_NAME") for spec in specs] == [("Rotterdam",)] * 4
    for res in (plain_res, compare_res, breakdown_res):
        assert res.ok is True
        assert res.proof[-1] == _STAMPED_LINE


def test_carried_office_replaces_a_model_filter_on_the_same_column():
    client = _RecordingDataClient()
    args = _args(
        filters=[
            DimFilter(column="CUSTOMER_TEAM_NAME", values=["Houston"]),
            DimFilter(column="LOC_NM", values=["Singapore"]),
        ]
    )

    res = run(_ctx(client, state=_ROTTERDAM), args)

    assert client.metric_specs[0].filters == {
        "CUSTOMER_TEAM_NAME": ("Rotterdam",),
        "LOC_NM": ("Singapore",),
    }
    assert res.proof[-1] == _STAMPED_LINE


def test_scope_book_drops_the_carried_office():
    client = _RecordingDataClient()

    res = run(_ctx(client, state=_ROTTERDAM), _args(scope="book", group_by="CUST_NM"))

    assert "CUSTOMER_TEAM_NAME" not in client.breakdown_specs[0].filters
    assert res.proof[-1] == _BOOK_LINE


def test_no_carried_office_means_no_scope_line():
    client = _RecordingDataClient()

    res = run(_ctx(client), _args())

    assert client.metric_specs[0].filters == {}
    assert not any(line.startswith("Office scope") for line in res.proof)


def test_group_by_with_compare_period_runs_both_windows_and_returns_comparison_tables():
    current_rows = _rows(A=(150.0, 10.0), C=(50.0, 5.0))
    prior_rows = _rows(A=(100.0, 10.0), B=(200.0, 20.0))
    # The current window is queried first, the prior second.
    client = _RecordingDataClient(breakdown_rows=[current_rows, prior_rows])
    args = _args(group_by="CUST_NM", compare_period=_PRIOR_ARG, top_n=5)

    res = run(_ctx(client, state=_ROTTERDAM), args)

    assert res.ok is True, res.error
    assert [spec.top_n for spec in client.breakdown_specs] == [50, 50]
    assert [spec.period for spec in client.breakdown_specs] == [APRIL, PRIOR_APRIL]
    assert [spec.filters for spec in client.breakdown_specs] == [
        {"CUSTOMER_TEAM_NAME": ("Rotterdam",)}
    ] * 2
    expected_parts, expected_proof = compare_breakdown_parts(
        client.breakdown_specs[0],
        _result(current_rows),
        client.breakdown_specs[1],
        _result(prior_rows),
        SETTINGS,
        5,
    )
    assert res.parts == expected_parts
    assert res.proof == [*expected_proof, _STAMPED_LINE]
    # _repopulate_pass_through reads the first table's first column as keys.
    assert [row[0] for row in res.parts[0]["payload"]["rows"]] == ["B", "A", "C"]


def test_carried_office_is_not_stamped_on_an_entity_without_the_column():
    """The office stamp follows the entity, as D16 row scope does: the GL
    entity has no CUSTOMER_TEAM_NAME dimension, so the carried office stays
    off the spec (the builder would 422 on it) and the proof says why."""
    client = _RecordingDataClient()

    args = _args(entity="W_MARINE_GL_SOURCE_AI", metrics=["MONETARY_TOTAL"])

    res = run(_ctx(client, state=_ROTTERDAM), args)

    assert res.ok is True
    assert "CUSTOMER_TEAM_NAME" not in client.metric_specs[0].filters
    assert res.proof[-1] == (
        "Office scope: CUSTOMER_TEAM_NAME is not a dimension of W_MARINE_GL_SOURCE_AI; "
        "carried office not applied"
    )


# ---------------------------------------------------------------------------
# Phase 17 PR B Task 1: Args growth and the path rule
# ---------------------------------------------------------------------------


def test_args_group_by_string_is_wrapped_into_a_list():
    args = Args(metrics=["GP"], period=_APRIL_ARG, group_by="CUST_NM")
    assert args.group_by == ["CUST_NM"]


def test_args_group_by_accepts_up_to_three_entries_and_one_bucket():
    args = Args(metrics=["GP"], period=_APRIL_ARG, group_by=["LOC_NM", "SUPPLIER_NM", "MONTH"])
    assert args.group_by == ["LOC_NM", "SUPPLIER_NM", "MONTH"]


@pytest.mark.parametrize(
    "group_by, fragment",
    [
        ([], "one to three"),
        (["A", "B", "C", "D"], "one to three"),
        (["LOC_NM", "LOC_NM"], "repeats"),
        (["MONTH", "YEAR"], "at most one time bucket"),
    ],
)
def test_args_group_by_rejects_bad_shapes(group_by, fragment):
    with pytest.raises(ValidationError) as excinfo:
        Args(metrics=["GP"], period=_APRIL_ARG, group_by=group_by)
    assert fragment in str(excinfo.value)


def test_args_order_defaults_and_accepts_asc():
    args = Args(metrics=["GP", "VOLUME"], period=_APRIL_ARG)
    assert (args.order_by, args.order) == (None, "desc")
    assert Args(metrics=["GP"], period=_APRIL_ARG, order="asc").order == "asc"


def test_args_order_by_must_be_a_requested_metric():
    with pytest.raises(ValidationError) as excinfo:
        Args(metrics=["GP"], period=_APRIL_ARG, order_by="VOLUME")
    assert "order_by" in str(excinfo.value)


@pytest.mark.parametrize("extra", [{"group_by": "CUST_NM"}, {"compare_period": _PRIOR_ARG}])
def test_args_share_of_total_cannot_combine_with_group_by_or_compare(extra):
    with pytest.raises(ValidationError) as excinfo:
        Args(metrics=["GP"], period=_APRIL_ARG, share_of_total=["CUSTOMER_TEAM_NAME"], **extra)
    assert "share_of_total" in str(excinfo.value)


def test_is_frame_path_rule():
    assert is_frame_path(None) is False
    assert is_frame_path(["CUST_NM"]) is False
    assert is_frame_path(["MONTH"]) is True
    assert is_frame_path(["LOC_NM", "MONTH"]) is True
    assert is_frame_path(["LOC_NM", "SUPPLIER_NM"]) is True


def test_build_spec_single_dimension_keeps_the_breakdown_spec_with_order():
    spec = build_spec(
        Args(
            metrics=["GP", "VOLUME"],
            period=_APRIL_ARG,
            group_by=["LOC_NM"],
            order_by="VOLUME",
            order="asc",
        )
    )
    assert isinstance(spec, BreakdownQuerySpec)
    assert (spec.group_by, spec.order_by_metric, spec.order) == ("LOC_NM", "VOLUME", "asc")


def test_build_spec_frame_path_returns_a_frame_spec_in_group_by_order():
    spec = build_spec(Args(metrics=["GP"], period=_APRIL_ARG, group_by=["LOC_NM", "MONTH"]))
    assert isinstance(spec, FrameQuerySpec)
    assert spec.group_by == ("LOC_NM", "MONTH")
    assert set(TIME_BUCKETS) == {"MONTH", "QUARTER", "YEAR"}


# ---------------------------------------------------------------------------
# frame_breakdown_parts and skill.run on the frame path
# ---------------------------------------------------------------------------

_YEAR_2025 = PeriodWindow(dt.date(2025, 1, 1), dt.date(2026, 1, 1))


def _frame(group_by, rows):
    spec = FrameQuerySpec(
        entity=SALES, metrics=("GP", "VOLUME"), period=_YEAR_2025, group_by=group_by
    )
    return spec, FrameResult(
        entity=spec.entity, group_by=group_by, rows=[FrameRow(k, v) for k, v in rows]
    )


def test_bucket_labels():
    assert bucket_label("MONTH", "2025-01-01") == "Jan 2025"
    assert bucket_label("QUARTER", "2025-04-01") == "Q2 2025"
    assert bucket_label("YEAR", "2025-01-01") == "2025"
    assert BUCKET_HEADERS == {"MONTH": "Month", "QUARTER": "Quarter", "YEAR": "Year"}


def test_frame_breakdown_omits_missing_buckets_and_ranks_by_period_total():
    spec, result = _frame(
        ("LOC_NM", "MONTH"),
        [
            (("Singapore", "2025-02-01"), {"GP": 50.0, "VOLUME": 5.0}),
            (("Rotterdam", "2025-01-01"), {"GP": 40.0, "VOLUME": 4.0}),
            (("Rotterdam", "2025-02-01"), {"GP": 30.0, "VOLUME": 3.0}),
            (("Houston", "2025-01-01"), {"GP": 10.0, "VOLUME": 1.0}),
        ],
    )
    parts, proof = frame_breakdown_parts(
        spec, result, SETTINGS, order_by="GP", order="desc", top_n=2
    )
    (table,) = parts
    assert table["payload"]["columns"] == ["Month", "Port", "Gross Profit", "Volume"]
    # Rotterdam (70 over the year) outranks Singapore (50); Houston is cut;
    # no zero row for Singapore in January.
    assert table["payload"]["rows"] == [
        ["Jan 2025", "Rotterdam", 40, 4],
        ["Feb 2025", "Rotterdam", 30, 3],
        ["Feb 2025", "Singapore", 50, 5],
    ]
    assert proof[-3:] == [
        "Group by: LOC_NM, MONTH (top 2 keys; every bucket)",
        "Order: GP desc",
        "Rows: 3",
    ]


def test_frame_breakdown_month_only_shows_every_month_chronologically():
    spec, result = _frame(
        ("MONTH",),
        [
            (("2025-03-01",), {"GP": 3.0, "VOLUME": 1.0}),
            (("2025-01-01",), {"GP": 1.0, "VOLUME": 1.0}),
        ],
    )
    parts, proof = frame_breakdown_parts(
        spec, result, SETTINGS, order_by="GP", order="desc", top_n=5
    )
    assert [row[0] for row in parts[0]["payload"]["rows"]] == ["Jan 2025", "Mar 2025"]
    assert "Group by: MONTH (top 5 keys; every bucket)" in proof


def test_frame_breakdown_two_plain_columns_orders_asc_and_caps_rows():
    spec, result = _frame(
        ("LOC_NM", "SUPPLIER_NM"),
        [
            (("Singapore", "Vitol"), {"GP": 50.0, "VOLUME": 5.0}),
            (("Rotterdam", "Shell"), {"GP": 40.0, "VOLUME": 4.0}),
            (("Houston", "BP"), {"GP": 10.0, "VOLUME": 1.0}),
        ],
    )
    parts, proof = frame_breakdown_parts(
        spec, result, SETTINGS, order_by="GP", order="asc", top_n=2
    )
    assert [row[:2] for row in parts[0]["payload"]["rows"]] == [
        ["Houston", "BP"],
        ["Rotterdam", "Shell"],
    ]
    assert "Group by: LOC_NM, SUPPLIER_NM (top 2)" in proof and "Order: GP asc" in proof


def test_frame_breakdown_empty_is_no_data():
    spec, result = _frame(("MONTH",), [])
    parts, proof = frame_breakdown_parts(
        spec, result, SETTINGS, order_by="GP", order="desc", top_n=5
    )
    assert parts == [text_part(NO_DATA_TEXT)] and proof[-1] == EMPTY_RESULT_PROOF


def test_run_frame_path_queries_a_frame_and_stamps_the_office():
    client = _RecordingDataClient(
        frame_rows=[[FrameRow(("Rotterdam", "2026-04-01"), {"GP": 1.0})]]
    )
    res = run(_ctx(client, state=_ROTTERDAM), _args(metrics=["GP"], group_by=["LOC_NM", "MONTH"]))
    assert res.ok is True
    (spec,) = client.frame_specs
    assert spec.filters == {"CUSTOMER_TEAM_NAME": ("Rotterdam",)}
    assert res.proof[-1] == _STAMPED_LINE


def test_run_refuses_win_rate_on_the_frame_path_before_querying():
    client = _RecordingDataClient()
    res = run(_ctx(client), _args(metrics=["WIN_RATE"], group_by=["MONTH"]))
    assert res.ok is False and res.error["status"] == 422
    assert (
        "WIN_RATE cannot be broken down by more than one column or by a time bucket"
        in res.error["detail"]
    )
    assert client.frame_specs == []


def test_run_refuses_compare_with_a_multi_column_group_by():
    client = _RecordingDataClient()
    res = run(_ctx(client), _args(group_by=["LOC_NM", "MONTH"], compare_period=_PRIOR_ARG))
    assert res.ok is False and "compare one dimension at a time" in res.error["detail"]
    assert client.frame_specs == [] and client.breakdown_specs == []


def test_run_single_column_asc_adds_an_order_line_and_default_adds_none():
    row = BreakdownRow("Singapore", {"GP": 1.0, "VOLUME": 1.0})
    asc = _RecordingDataClient(breakdown_rows=[[row]])
    asc_res = run(_ctx(asc), _args(group_by=["LOC_NM"], order="asc"))
    assert asc.breakdown_specs[0].order == "asc"
    assert asc_res.proof[-2:] == ["Order: GP asc", "Rows: 1"]
    default = _RecordingDataClient(breakdown_rows=[[row]])
    res = run(_ctx(default), _args(group_by=["LOC_NM"]))
    assert not any(line.startswith("Order:") for line in res.proof)



def test_compare_windows_ignore_order_and_order_by():
    """Final review Important 1: the windows always fetch the top 50 by the
    first metric, descending; the merge orders by absolute change (D73), so
    ``order``/``order_by`` must not reach the window queries."""
    client = _RecordingDataClient(breakdown_rows=[[], []])
    res = run(
        _ctx(client),
        _args(
            metrics=["GP", "VOLUME"],
            group_by=["CUST_NM"],
            compare_period=_PRIOR_ARG,
            order="asc",
            order_by="VOLUME",
        ),
    )
    assert res.ok is True, res.error
    assert len(client.breakdown_specs) == 2
    assert [spec.order for spec in client.breakdown_specs] == ["desc", "desc"]
    assert [spec.order_by_metric for spec in client.breakdown_specs] == ["GP", "GP"]
    assert [spec.top_n for spec in client.breakdown_specs] == [50, 50]


def _margin_frame(rows):
    spec = FrameQuerySpec(
        entity=SALES,
        metrics=("MARGIN", "GP", "VOLUME"),
        period=_YEAR_2025,
        group_by=("LOC_NM", "MONTH"),
    )
    return spec, FrameResult(
        entity=spec.entity, group_by=spec.group_by, rows=[FrameRow(k, v) for k, v in rows]
    )


def test_frame_breakdown_ranks_a_ratio_metric_by_the_period_ratio():
    """Final review Important 2: Rotterdam's two months of margin 10 would
    sum to 20 and outrank Singapore's single 15; the period margin is
    sum(GP)/sum(VOLUME) = 10 vs 15, so Singapore leads."""
    spec, result = _margin_frame(
        [
            (("Rotterdam", "2025-01-01"), {"MARGIN": 10.0, "GP": 100.0, "VOLUME": 10.0}),
            (("Rotterdam", "2025-02-01"), {"MARGIN": 10.0, "GP": 100.0, "VOLUME": 10.0}),
            (("Singapore", "2025-02-01"), {"MARGIN": 15.0, "GP": 150.0, "VOLUME": 10.0}),
        ]
    )
    parts, proof = frame_breakdown_parts(
        spec,
        result,
        SETTINGS,
        order_by="MARGIN",
        order="desc",
        top_n=1,
        display_metrics=("MARGIN",),
    )
    (table,) = parts
    assert table["payload"]["columns"] == ["Month", "Port", "Margin"]
    assert table["payload"]["rows"] == [["Feb 2025", "Singapore", 15.0]]
    assert proof[-3:] == [
        "Group by: LOC_NM, MONTH (top 1 keys; every bucket)",
        "Order: MARGIN desc (period ratio)",
        "Rows: 1",
    ]


@pytest.mark.parametrize("order", ["desc", "asc"])
def test_frame_breakdown_zero_volume_key_ranks_last_under_a_ratio_order(order):
    spec, result = _margin_frame(
        [
            (("Houston", "2025-01-01"), {"MARGIN": None, "GP": 5.0, "VOLUME": 0.0}),
            (("Antwerp", "2025-01-01"), {"MARGIN": None, "GP": None, "VOLUME": None}),
            (("Rotterdam", "2025-01-01"), {"MARGIN": 10.0, "GP": 100.0, "VOLUME": 10.0}),
            (("Singapore", "2025-01-01"), {"MARGIN": 15.0, "GP": 150.0, "VOLUME": 10.0}),
        ]
    )
    parts, _ = frame_breakdown_parts(
        spec,
        result,
        SETTINGS,
        order_by="MARGIN",
        order=order,
        top_n=4,
        display_metrics=("MARGIN",),
    )
    ports = [row[1] for row in parts[0]["payload"]["rows"]]
    ranked = ["Singapore", "Rotterdam"] if order == "desc" else ["Rotterdam", "Singapore"]
    # Unrankable keys come after every ranked key, ties broken by key.
    assert ports == [*ranked, "Antwerp", "Houston"]


def test_run_adds_gp_and_volume_to_a_bucketed_margin_frame_but_renders_only_margin():
    client = _RecordingDataClient(
        frame_rows=[
            [
                FrameRow(
                    ("Rotterdam", "2026-04-01"), {"MARGIN": 10.0, "GP": 100.0, "VOLUME": 10.0}
                )
            ]
        ]
    )
    res = run(
        _ctx(client, state=_ROTTERDAM),
        _args(metrics=["MARGIN"], group_by=["LOC_NM", "MONTH"]),
    )
    assert res.ok is True, res.error
    (spec,) = client.frame_specs
    assert spec.metrics == ("MARGIN", "GP", "VOLUME")
    assert spec.filters == {"CUSTOMER_TEAM_NAME": ("Rotterdam",)}
    assert res.parts[0]["payload"]["columns"] == ["Month", "Port", "Margin"]
    assert res.parts[0]["payload"]["rows"] == [["Apr 2026", "Rotterdam", 10.0]]
    assert "Order: MARGIN desc (period ratio)" in res.proof


def test_run_bucketed_additive_frame_queries_only_the_requested_metrics():
    client = _RecordingDataClient()
    res = run(_ctx(client), _args(metrics=["GP"], group_by=["LOC_NM", "MONTH"]))
    assert res.ok is True, res.error
    assert client.frame_specs[0].metrics == ("GP",)
    assert "Order: GP desc" in res.proof



# ---------------------------------------------------------------------------
# share_of_total in the C04 order (Phase 17 PR B Task 4)
# ---------------------------------------------------------------------------


class _ShareClient(_RecordingDataClient):
    """Answers the selection and the total in call order."""

    def __init__(self, values: list[dict[str, float | None]]):
        super().__init__()
        self._values = list(values)

    def run_metric_query(self, spec: MetricQuerySpec) -> MetricResult:
        self.metric_specs.append(spec)
        return MetricResult(entity=spec.entity, period=spec.period, values=self._values.pop(0))


def test_share_of_total_office_gp_20_of_book_100_is_20_percent_with_the_office_only_on_the_numerator():  # noqa: E501
    client = _ShareClient([{"GP": 20.0}, {"GP": 100.0}])
    args = _args(
        metrics=["GP"],
        filters=[DimFilter(column="CUST_NM", values=["Northstar Lines"])],
        share_of_total=["CUSTOMER_TEAM_NAME"],
    )
    res = run(_ctx(client, state=_ROTTERDAM), args)
    assert res.ok is True
    numerator, denominator = client.metric_specs
    assert numerator.filters == {
        "CUST_NM": ("Northstar Lines",),
        "CUSTOMER_TEAM_NAME": ("Rotterdam",),
    }
    assert denominator.filters == {"CUST_NM": ("Northstar Lines",)}
    (table,) = res.parts
    assert table["payload"]["columns"] == ["Metric", "Selection", "Total", "Share %"]
    assert table["payload"]["rows"] == [["Gross Profit", 20, 100, 20.0]]
    assert (
        "Selection filters: CUST_NM IN (Northstar Lines) AND CUSTOMER_TEAM_NAME IN (Rotterdam)"
        in res.proof
    )
    assert "Total filters: CUST_NM IN (Northstar Lines)" in res.proof
    assert "Share of total: removed CUSTOMER_TEAM_NAME" in res.proof
    assert res.proof[-1] == _STAMPED_LINE


def test_share_of_total_column_absent_from_effective_filters_is_a_422():
    client = _ShareClient([])
    # no office carried, so CUSTOMER_TEAM_NAME is not among the effective filters
    res = run(_ctx(client), _args(metrics=["GP"], share_of_total=["CUSTOMER_TEAM_NAME"]))
    assert res.ok is False and res.error["status"] == 422
    assert (
        "share_of_total column 'CUSTOMER_TEAM_NAME' is not among the effective filters []"
        in res.error["detail"]
    )
    assert client.metric_specs == []


def test_share_of_total_zero_total_renders_na():
    client = _ShareClient([{"GP": 5.0}, {"GP": 0.0}])
    res = run(
        _ctx(client, state=_ROTTERDAM),
        _args(metrics=["GP"], share_of_total=["CUSTOMER_TEAM_NAME"]),
    )
    assert res.parts[0]["payload"]["rows"] == [["Gross Profit", 5, 0, "n/a"]]


def test_share_of_total_both_sides_empty_is_no_data():
    client = _ShareClient([{"GP": None}, {"GP": None}])
    res = run(
        _ctx(client, state=_ROTTERDAM),
        _args(metrics=["GP"], share_of_total=["CUSTOMER_TEAM_NAME"]),
    )
    assert res.parts == [text_part(NO_DATA_TEXT)]


def test_share_of_total_keeps_row_scope_on_both_queries(monkeypatch):
    monkeypatch.setattr(_RESOLVER, lambda entity, user: "alice@example.com")
    client = _ShareClient([{"GP": 1.0}, {"GP": 2.0}])
    run(
        _ctx(client, state=_ROTTERDAM),
        _args(metrics=["GP"], share_of_total=["CUSTOMER_TEAM_NAME"]),
    )
    assert [s.scope_value for s in client.metric_specs] == [
        "alice@example.com",
        "alice@example.com",
    ]


def test_denominator_spec_removes_only_the_named_columns_and_keeps_scope_value():
    selection = MetricQuerySpec(
        entity=SALES,
        metrics=("GP",),
        period=APRIL,
        filters={"CUST_NM": ("A",), "CUSTOMER_TEAM_NAME": ("Rotterdam",)},
        scope_value="dev|alice",
    )
    total = denominator_spec(selection, ["CUSTOMER_TEAM_NAME"])
    assert total == replace(selection, filters={"CUST_NM": ("A",)})
    assert selection.filters["CUSTOMER_TEAM_NAME"] == ("Rotterdam",)  # selection untouched


def test_share_parts_total_without_filters_reads_none():
    selection = MetricQuerySpec(
        entity=SALES,
        metrics=("GP",),
        period=APRIL,
        filters={"CUSTOMER_TEAM_NAME": ("Rotterdam",)},
    )
    total = denominator_spec(selection, ["CUSTOMER_TEAM_NAME"])
    _, proof = share_parts(
        selection,
        MetricResult(entity=SALES, period=APRIL, values={"GP": 3.0}),
        total,
        MetricResult(entity=SALES, period=APRIL, values={"GP": 12.0}),
        SETTINGS,
        ["CUSTOMER_TEAM_NAME"],
    )
    assert proof[-4:] == [
        "Selection filters: CUSTOMER_TEAM_NAME IN (Rotterdam)",
        "Total filters: none",
        "Share of total: removed CUSTOMER_TEAM_NAME",
        "Metrics: 1 values",
    ]
    assert not any(line.startswith("Filters:") for line in proof)


def test_share_of_total_ratio_metrics_show_na_share():
    client = _ShareClient([{"GP": 20.0, "MARGIN": 20.0}, {"GP": 100.0, "MARGIN": 25.0}])
    res = run(
        _ctx(client, state=_ROTTERDAM),
        _args(metrics=["GP", "MARGIN"], share_of_total=["CUSTOMER_TEAM_NAME"]),
    )
    assert res.parts[0]["payload"]["rows"] == [
        ["Gross Profit", 20, 100, 20.0],
        ["Margin", 20.0, 25.0, "n/a"],
    ]


# ---------------------------------------------------------------------------
# formats hints on table parts (output-formatting F3/F4)
# ---------------------------------------------------------------------------


def test_column_format_maps_metrics():
    assert column_format("WIN_RATE") == "percent"
    assert column_format("MARGIN") is None
    assert column_format("GP") == "integer"
    assert column_format("VOLUME") == "integer"
    assert column_format("NUM_WON") == "integer"


def test_breakdown_table_formats_one_per_column_margin_is_none():
    parts, _ = format_parts(_BREAKDOWN_SPEC, _BREAKDOWN_RESULT, SETTINGS)

    assert parts[0]["payload"]["formats"] == [None, "integer", "integer", None]
    assert len(parts[0]["payload"]["formats"]) == len(parts[0]["payload"]["columns"])


def test_breakdown_table_win_rate_column_is_percent():
    spec = replace(_BREAKDOWN_SPEC, metrics=("WIN_RATE", "GP"))
    result = BreakdownResult(
        entity=SALES,
        group_by="CUST_NM",
        rows=[BreakdownRow(key="Northstar Lines", values={"WIN_RATE": 0.4567, "GP": 10.0})],
    )

    parts, _ = format_parts(spec, result, SETTINGS)

    assert parts[0]["payload"]["formats"] == [None, "percent", "integer"]
    assert parts[0]["payload"]["rows"] == [["Northstar Lines", 0.457, 10]]


def test_metric_value_table_has_no_formats():
    spec = MetricQuerySpec(entity=SALES, metrics=("GP",), period=APRIL, filters={})
    result = MetricResult(
        entity=SALES, period=PeriodRange(APRIL.start, APRIL.end), values={"GP": 5.0}
    )

    parts, _ = format_parts(spec, result, SETTINGS)

    assert "formats" not in parts[0]["payload"]


def test_compare_breakdown_formats_with_and_without_driver():
    prior = _result(_rows(A=(100.0, 10.0)))
    current = _result(_rows(A=(150.0, 10.0)))

    parts, _ = compare_breakdown_parts(
        _breakdown_spec(APRIL), current, _breakdown_spec(PRIOR_APRIL), prior, SETTINGS, 5
    )
    for part in parts:
        assert part["payload"]["formats"] == [None, "integer", "integer", "integer", None, None]

    spec_c = replace(_breakdown_spec(APRIL), metrics=("GP",))
    spec_p = replace(_breakdown_spec(PRIOR_APRIL), metrics=("GP",))
    parts, _ = compare_breakdown_parts(spec_c, current, spec_p, prior, SETTINGS, 5)
    assert parts[0]["payload"]["formats"] == [None, "integer", "integer", "integer", None]


def test_compare_breakdown_margin_columns_are_none_and_pct_stays_none():
    spec_c = replace(_breakdown_spec(APRIL), metrics=("MARGIN",))
    spec_p = replace(_breakdown_spec(PRIOR_APRIL), metrics=("MARGIN",))
    prior = _result([BreakdownRow(key="A", values={"MARGIN": 10.0})])
    current = _result([BreakdownRow(key="A", values={"MARGIN": 12.0})])

    parts, _ = compare_breakdown_parts(spec_c, current, spec_p, prior, SETTINGS, 5)

    assert parts[0]["payload"]["formats"] == [None, None, None, None, None]


def test_frame_breakdown_formats_with_bucket_keys_and_metrics():
    spec, result = _frame(
        ("LOC_NM", "MONTH"), [(("Rotterdam", "2025-01-01"), {"GP": 40.0, "VOLUME": 4.0})]
    )
    parts, _ = frame_breakdown_parts(spec, result, SETTINGS, order_by="GP", order="desc", top_n=2)

    assert parts[0]["payload"]["formats"] == [None, None, "integer", "integer"]


def test_frame_breakdown_formats_without_bucket_and_margin_is_none():
    spec = FrameQuerySpec(
        entity=SALES, metrics=("GP", "MARGIN"), period=_YEAR_2025, group_by=("LOC_NM", "CUST_NM")
    )
    result = FrameResult(
        entity=SALES,
        group_by=spec.group_by,
        rows=[FrameRow(("Rotterdam", "A"), {"GP": 40.0, "MARGIN": 3.0})],
    )
    parts, _ = frame_breakdown_parts(spec, result, SETTINGS, order_by="GP", order="desc", top_n=2)

    assert parts[0]["payload"]["formats"] == [None, None, "integer", None]


def test_change_format_and_row_format_map_metrics():
    assert change_format("WIN_RATE") == "points"
    assert change_format("GP") == "integer"
    assert change_format("MARGIN") is None
    assert row_format("WIN_RATE") == "percent"
    assert row_format("GP") is None
    assert row_format("MARGIN") is None


def test_compare_breakdown_win_rate_change_is_points():
    spec_c = replace(_breakdown_spec(APRIL), metrics=("WIN_RATE",))
    spec_p = replace(_breakdown_spec(PRIOR_APRIL), metrics=("WIN_RATE",))
    prior = _result([BreakdownRow(key="A", values={"WIN_RATE": 0.46})])
    current = _result([BreakdownRow(key="A", values={"WIN_RATE": 0.50})])

    parts, _ = compare_breakdown_parts(spec_c, current, spec_p, prior, SETTINGS, 5)

    assert parts[0]["payload"]["formats"] == [None, "percent", "percent", "points", None]
    assert parts[0]["payload"]["rows"] == [["A", 0.46, 0.5, 0.04, 8.7]]


def test_metric_value_table_row_formats_mark_win_rate_only():
    spec = MetricQuerySpec(
        entity=SALES, metrics=("GP", "WIN_RATE", "MARGIN"), period=APRIL, filters={}
    )
    result = MetricResult(
        entity=SALES,
        period=PeriodRange(APRIL.start, APRIL.end),
        values={"GP": 204000.4, "WIN_RATE": 0.4567, "MARGIN": 98.766},
    )

    parts, _ = format_parts(spec, result, SETTINGS)

    payload = parts[0]["payload"]
    assert payload["rows"] == [["Gross Profit", 204000], ["Win Rate", 0.457], ["Margin", 98.77]]
    assert payload["row_formats"] == [None, "percent", None]
    assert "formats" not in payload


def test_round_keeps_win_rate_at_three_places():
    assert _round("WIN_RATE", 0.4567) == 0.457
    assert _round("WIN_RATE", None) is None
    assert _round("MARGIN", 98.766) == 98.77
    assert _round("GP", 204000.4) == 204000


def test_compare_breakdown_win_rate_sub_half_point_change_survives():
    # 0.46 -> 0.4634 is +0.34 pt: at 2dp the Change cell was 0.0 ("flat").
    spec_c = replace(_breakdown_spec(APRIL), metrics=("WIN_RATE",))
    spec_p = replace(_breakdown_spec(PRIOR_APRIL), metrics=("WIN_RATE",))
    prior = _result([BreakdownRow(key="A", values={"WIN_RATE": 0.46})])
    current = _result([BreakdownRow(key="A", values={"WIN_RATE": 0.4634})])
    parts, _ = compare_breakdown_parts(spec_c, current, spec_p, prior, SETTINGS, 5)
    assert parts[0]["payload"]["rows"] == [["A", 0.46, 0.463, 0.003, 0.7]]


def test_metric_grid_win_rate_keeps_three_places():
    spec = replace(_METRIC_SPEC, metrics=("WIN_RATE",))
    result = MetricResult(entity=SALES, period=APRIL, values={"WIN_RATE": 0.4634})
    compare_result = MetricResult(entity=SALES, period=PRIOR_APRIL, values={"WIN_RATE": 0.4567})
    parts, _ = format_parts(
        spec, result, SETTINGS, compare_period=PRIOR_APRIL, compare_result=compare_result
    )
    (metric,) = parts[0]["payload"]["metrics"]
    assert (metric["a"], metric["b"]) == (0.463, 0.457)


def test_share_of_total_win_rate_row_is_percent_share_na():
    client = _ShareClient([{"GP": 20.0, "WIN_RATE": 0.5}, {"GP": 100.0, "WIN_RATE": 0.4}])
    args = _args(
        metrics=["GP", "WIN_RATE"],
        filters=[DimFilter(column="CUST_NM", values=["Northstar Lines"])],
        share_of_total=["CUSTOMER_TEAM_NAME"],
    )
    res = run(_ctx(client, state=_ROTTERDAM), args)

    assert res.ok is True
    (table,) = res.parts
    assert table["payload"]["rows"] == [
        ["Gross Profit", 20, 100, 20.0],
        ["Win Rate", 0.5, 0.4, "n/a"],
    ]
    assert table["payload"]["row_formats"] == [None, "percent"]
