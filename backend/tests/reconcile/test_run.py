"""Grid runner and CLI, against a fake client and a fake adapter (no Snowflake, no real mom)."""

import csv
import re
import subprocess
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("pandas")

import pandas as pd  # noqa: E402

from poseidon.core.data.client import (  # noqa: E402
    BreakdownResult,
    BreakdownRow,
    FrameResult,
    FrameRow,
    MetricResult,
    PeriodRange,
)
from poseidon.core.data.snowflake_client import SnowflakeDataError  # noqa: E402
from poseidon.scripts.reconcile import run  # noqa: E402
from poseidon.scripts.reconcile.compare import Mismatch  # noqa: E402
from poseidon.scripts.reconcile.loader import MomFunctions  # noqa: E402

FAKE_MOM_DIR = Path(__file__).parent / "fake_mom"
REPO_ROOT = Path(__file__).resolve().parents[3]
TRADE_CUT = "DEAL_CLASSIFICATION_TRADE_CUT"
PERIODS = PeriodRange(date(2025, 1, 1), date(2026, 12, 9))
TODAY = date(2026, 12, 14)
SECRET_VOLUME = "12345.678"  # a distinctive scripted value: must never reach stdout

# deal atoms: (loc, cust, office, trade_cut, volume, gp, won, inquiries)
ATOMS = [
    ("SINGAPORE", "ACME BUNKERS", "OFFICE ONE", "A", 12345.678, 2500.25, 3, 9),
    ("SINGAPORE", "BETA MARINE", "OFFICE TWO", "B", 800.5, 90.75, 1, 2),
    ("ROTTERDAM", "ACME BUNKERS", "OFFICE ONE", "B", 4300.0, 610.5, 2, 6),
    ("ROTTERDAM", "GAMMA SHIPPING", "OFFICE TWO", "A", 999.9, 120.0, 4, 8),
]
GROUP_INDEX = {"LOC_NM": 0, "CUST_NM": 1, "PRIMARY_BRKR_OFFICE": 2, TRADE_CUT: 3}


class World:
    """One canonical set of deals; both fake sides answer from it."""

    def __init__(self, empty=False, mom_tweak=None):
        self.empty = empty
        self.mom_tweak = mom_tweak  # callable(month, group_by, deal_types, rows) -> rows
        self.metric_specs = []
        self.frame_specs = []
        self.breakdown_specs = []

    def truth(self, month, group_by, deal_types):
        if self.empty:
            return {}
        groups = {}
        for atom in ATOMS:
            if deal_types and atom[3] not in deal_types:
                continue
            key = tuple(atom[GROUP_INDEX[c]] for c in group_by)
            vol, gp, won, inq = atom[4] + month.month, atom[5], atom[6], atom[7]
            g = groups.setdefault(key, [0.0, 0.0, 0, 0])
            g[0] += vol
            g[1] += gp
            g[2] += won
            g[3] += inq
        return {
            k: {
                "VOLUME": v[0],
                "GP": v[1],
                "MARGIN": v[1] / v[0],
                "NUM_WON": v[2],
                "NUM_INQUIRIES": v[3],
                "NUM_LOST": v[3] - v[2],
                "WIN_RATE": (v[2] / v[3]) if v[3] >= 5 else None,
            }
            for k, v in groups.items()
        }


class FakeClient:
    def __init__(self, world, deal_types=("B", "A")):
        self.world = world
        self.deal_types = list(deal_types)
        self.closed = False

    def available_periods(self, entity):
        return PERIODS

    def list_dimension_values(self, entity, column, search=None):
        assert column == TRADE_CUT
        return self.deal_types

    @staticmethod
    def _deal_types(spec):
        return spec.filters.get(TRADE_CUT) or None

    def run_metric_query(self, spec):
        self.world.metric_specs.append(spec)
        month = spec.period.start
        truth = self.world.truth(month, (), self._deal_types(spec)).get((), {})
        values = {m: truth.get(m) for m in spec.metrics}
        if "WIN_RATE" in spec.metrics and len(spec.metrics) > 1:
            values = dict.fromkeys(spec.metrics)  # the certified HAVING blanks the whole row
        return MetricResult(spec.entity, spec.period, values)

    def run_frame_query(self, spec):
        self.world.frame_specs.append(spec)
        truth = self.world.truth(spec.period.start, spec.group_by, self._deal_types(spec))
        rows = [FrameRow(k, {m: v[m] for m in spec.metrics}) for k, v in truth.items()]
        return FrameResult(spec.entity, spec.group_by, rows)

    def run_breakdown_query(self, spec):
        self.world.breakdown_specs.append(spec)
        truth = self.world.truth(spec.period.start, (spec.group_by,), self._deal_types(spec))
        rows = [
            BreakdownRow(k[0], {"WIN_RATE": v["WIN_RATE"]})
            for k, v in truth.items()
            if v["WIN_RATE"] is not None  # HAVING inquiries >= 5
        ]
        return BreakdownResult(spec.entity, spec.group_by, rows)

    def close(self):
        self.closed = True


_MONTH_RE = re.compile(r"= '(\d{4})-(\d{2})-01'")
_GROUP_RE = re.compile(r"COALESCE\((\w+), 'Unknown'\) AS \w+")
_IN_RE = re.compile(r"IN \((.*?)\)")


class FakeAdapter:
    def __init__(self, world):
        self.world = world
        self.closed = False
        self.queries = []

    def sql(self, q):
        self.queries.append(q)
        month = date(*map(int, _MONTH_RE.search(q).groups()), 1)
        group_by = tuple(_GROUP_RE.findall(q.split("FROM")[0]))
        in_match = _IN_RE.search(q)
        deal_types = None
        if in_match:
            deal_types = tuple(x.strip("' ") for x in in_match.group(1).split(","))
        truth = self.world.truth(month, group_by, deal_types)
        rows = []
        for key, v in truth.items():
            row = dict(zip(group_by, key, strict=True))
            row.update(
                VOLUME=v["VOLUME"],
                GP=v["GP"],
                MARGIN=v["MARGIN"],
                WON=float(v["NUM_WON"]),
                INQUIRIES=float(v["NUM_INQUIRIES"]),
                LOST=float(v["NUM_LOST"]),
            )
            rows.append(row)
        if self.world.mom_tweak:
            rows = self.world.mom_tweak(month, group_by, deal_types, rows)
        columns = [*group_by, "VOLUME", "GP", "MARGIN", "WON", "INQUIRIES", "LOST"]
        frame = pd.DataFrame(rows, columns=columns)
        return SimpleNamespace(to_pandas=lambda: frame)

    def close(self):
        self.closed = True


def _fake_compute_kpis(df_a, df_b):
    def total(df, col):
        return float(df[col].sum()) if col in df.columns else 0.0

    def kpi(df):
        vol, gp = total(df, "VOLUME"), total(df, "GP")
        return {
            "volume": vol,
            "gp": gp,
            "margin": gp / vol if vol else 0.0,
            "won": total(df, "WON"),
            "inquiries": total(df, "INQUIRIES"),
            "lost": total(df, "LOST"),
        }

    a, b = kpi(df_a), kpi(df_b)
    return {k: {"month_a": a[k], "month_b": b[k]} for k in a}


def _mom(world=None):
    return MomFunctions(
        compute_kpis=_fake_compute_kpis,
        execute_query=lambda adapter, q: adapter.sql(q).to_pandas(),
    )


def _cells(deal_types=("A", "B")):
    return run.build_grid(PERIODS, list(deal_types), today=TODAY)


# -- grid ---------------------------------------------------------------------------------------


def test_grid_has_48_cells_and_expected_months():
    cells = _cells()
    assert len(cells) == 48
    months = []
    for c in cells:
        if c.month not in months:
            months.append(c.month)
    assert months == [date(2026, 11, 1), date(2026, 10, 1), date(2026, 9, 1), date(2025, 11, 1)]
    assert {c.group_by for c in cells} == {
        (),
        ("LOC_NM",),
        ("CUST_NM",),
        ("PRIMARY_BRKR_OFFICE",),
        (TRADE_CUT,),
        ("CUST_NM", "LOC_NM"),
    }
    assert {c.deal_types for c in cells} == {None, ("A",)}
    # order: months, then groupings, then filters None before the deal-type tuple
    assert [(c.group_by, c.deal_types) for c in cells[:3]] == [
        ((), None),
        ((), ("A",)),
        (("LOC_NM",), None),
    ]


def test_grid_anchors_on_today_when_data_runs_ahead():
    cells = run.build_grid(
        PeriodRange(date(2025, 1, 1), date(2027, 6, 30)), ["A"], today=date(2026, 12, 14)
    )
    assert sorted({c.month for c in cells}, reverse=True) == [
        date(2026, 11, 1),
        date(2026, 10, 1),
        date(2026, 9, 1),
        date(2025, 11, 1),
    ]


def test_grid_uses_sorted_first_deal_type_and_refuses_none():
    assert {c.deal_types for c in run.build_grid(PERIODS, ["B", "A"], today=TODAY)} == {
        None,
        ("A",),
    }
    with pytest.raises(ValueError):
        run.build_grid(PERIODS, [], today=TODAY)


def test_grid_year_boundary():
    cells = run.build_grid(PeriodRange(date(2025, 1, 1), date(2026, 2, 3)), ["A"], today=TODAY)
    assert sorted({c.month for c in cells}, reverse=True) == [
        date(2026, 1, 1),
        date(2025, 12, 1),
        date(2025, 11, 1),
        date(2025, 1, 1),
    ]


# -- reconcile ----------------------------------------------------------------------------------


def _reconcile(world, cells=None):
    client, adapter = FakeClient(world), FakeAdapter(world)
    report = run.reconcile(client, _mom(), adapter, cells or _cells())
    return report, client, adapter


def test_matching_data_passes():
    world = World()
    report, _, adapter = _reconcile(world)
    assert report.found == []
    for metric in run.SUMMARY_METRICS:
        assert report.checked[metric] > 0, metric
        assert report.mismatched.get(metric, 0) == 0
    assert report.checked[run.KPI_ROW] > 0
    assert len(adapter.queries) == 48
    # WIN_RATE breakdown only for single-column groupings
    assert {s.group_by for s in world.breakdown_specs} == {
        "LOC_NM",
        "CUST_NM",
        "PRIMARY_BRKR_OFFICE",
        TRADE_CUT,
    }
    assert all(
        s.metrics == ("WIN_RATE",) and s.order_by_metric == "WIN_RATE" and s.top_n == 100000
        for s in world.breakdown_specs
    )
    # frames carry the six non-WIN_RATE metrics, never WIN_RATE
    assert world.frame_specs and all("WIN_RATE" not in s.metrics for s in world.frame_specs)


def test_empty_month_matches():
    world = World(empty=True)
    report, _, _ = _reconcile(world)
    assert report.found == []
    assert all(report.mismatched.get(k, 0) == 0 for k in report.checked)
    assert report.checked["VOLUME"] > 0


def test_totals_never_mix_win_rate_with_other_metrics():
    world = World()
    _reconcile(world)
    for spec in world.metric_specs:
        assert not ("WIN_RATE" in spec.metrics and len(spec.metrics) > 1), spec.metrics
    kinds = [s.metrics for s in world.metric_specs]
    assert kinds.count(("WIN_RATE",)) == 8  # 4 months x 2 filters, cached across groupings
    assert len(kinds) == 16
    six = {"VOLUME", "GP", "MARGIN", "NUM_WON", "NUM_INQUIRIES", "NUM_LOST"}
    assert all(set(m) == six for m in kinds if m != ("WIN_RATE",))


def test_gp_off_by_cent_pair_detected_in_frame_and_kpi_recheck():
    def tweak(month, group_by, deal_types, rows):
        if month == date(2026, 11, 1) and group_by == ("LOC_NM",) and deal_types is None:
            rows[0]["GP"] += 0.02
        return rows

    report, _, _ = _reconcile(World(mom_tweak=tweak))
    rules = sorted((f.mismatch.metric, f.mismatch.rule, f.source) for f in report.found)
    assert rules == [("GP", "abs<=0.01", "compute_kpis"), ("GP", "abs<=0.01", "frame")]
    assert report.mismatched["GP"] == 1
    assert report.mismatched[run.KPI_ROW] == 1


def test_within_tolerance_difference_passes():
    def tweak(month, group_by, deal_types, rows):
        if group_by == ("LOC_NM",):
            rows[0]["GP"] += 0.004
        return rows

    report, _, _ = _reconcile(World(mom_tweak=tweak))
    assert report.found == []


def test_duplicate_key_is_a_mismatch_not_an_overwrite():
    def tweak(month, group_by, deal_types, rows):
        if month == date(2026, 11, 1) and group_by == ("CUST_NM",) and deal_types is None:
            rows = [*rows, dict(rows[0])]
        return rows

    report, _, _ = _reconcile(World(mom_tweak=tweak))
    dups = [f.mismatch for f in report.found if f.mismatch.rule == "duplicate-key"]
    assert len(dups) == 1 and dups[0].metric == "*" and dups[0].key == ("ACME BUNKERS",)


def test_win_rate_breakdown_key_missing_from_frame_is_key_set():
    class DriftClient(FakeClient):
        def run_breakdown_query(self, spec):
            result = super().run_breakdown_query(spec)
            if spec.group_by == "LOC_NM" and spec.period.start == date(2026, 11, 1):
                result.rows.append(BreakdownRow("GHOST PORT", {"WIN_RATE": 0.5}))
            return result

    world = World()
    report = run.reconcile(DriftClient(world), _mom(), FakeAdapter(world), _cells())
    found = [f.mismatch for f in report.found]
    assert Mismatch(("GHOST PORT",), "WIN_RATE", 0.5, None, "key-set") in found


def test_win_rate_absent_from_breakdown_but_mom_has_enough_inquiries_fails():
    class DropsAll(FakeClient):
        def run_breakdown_query(self, spec):
            return BreakdownResult(spec.entity, spec.group_by, [])

    world = World()
    report = run.reconcile(DropsAll(world), _mom(), FakeAdapter(world), _cells())
    assert report.mismatched["WIN_RATE"] > 0
    assert {f.mismatch.rule for f in report.found if f.mismatch.metric == "WIN_RATE"} == {
        "none-vs-number"
    }


# -- SessionAdapter -----------------------------------------------------------------------------


class _Cursor:
    description = [("loc_nm",), ("volume",)]

    def __init__(self, log):
        self.log = log

    def execute(self, q):
        self.log.append(q)

    def fetchall(self):
        return [("SINGAPORE", Decimal("12.50")), ("ROTTERDAM", Decimal("3"))]

    def close(self):
        pass


class _Conn:
    def __init__(self, log):
        self.log = log
        self.closed = False

    def cursor(self):
        return _Cursor(self.log)

    def close(self):
        self.closed = True


def _settings_ns():
    return SimpleNamespace(
        snowflake_authenticator="externalbrowser",
        snowflake_account="acct",
        snowflake_warehouse="wh",
        snowflake_user=None,
        snowflake_role=None,
        snowflake_host=None,
        snowflake_statement_timeout_seconds=60,
    )


def test_session_adapter_builds_frame_lazily_and_reuses_connection():
    log, connects = [], []

    def connect(**kwargs):
        connects.append(kwargs)
        return _Conn(log)

    adapter = run.SessionAdapter(_settings_ns(), connect=connect)
    assert connects == []  # lazy
    df = adapter.sql("SELECT 1").to_pandas()
    adapter.sql("SELECT 2").to_pandas()
    assert len(connects) == 1
    assert list(df.columns) == ["LOC_NM", "VOLUME"]
    assert df["VOLUME"].tolist() == [12.5, 3.0]
    assert all(isinstance(v, float) for v in df["VOLUME"])
    adapter.close()
    assert adapter._conn is None


def test_session_adapter_refuses_non_select_before_connecting():
    connects = []
    adapter = run.SessionAdapter(_settings_ns(), connect=lambda **k: connects.append(k))
    with pytest.raises(SnowflakeDataError):
        adapter.sql("DELETE FROM T")
    assert connects == []


# -- CLI ----------------------------------------------------------------------------------------


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("MOM_COMPARISON_PATH", str(FAKE_MOM_DIR))
    monkeypatch.delenv("DEPLOY_MODE", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    return tmp_path


def _cli(argv, world=None, settings=None, loader=None):
    world = world or World()
    client, adapter = FakeClient(world), FakeAdapter(world)
    code = run.cli(
        argv,
        settings_factory=lambda: settings or SimpleNamespace(data_backend="snowflake"),
        client_factory=lambda s: client,
        adapter_factory=lambda s: adapter,
        mom_loader=loader or (lambda path: _mom()),
        today=TODAY,
    )
    return code, client, adapter


def test_cli_pass(env, capsys):
    code, client, adapter = _cli(["--out-dir", str(env / "out")])
    out = capsys.readouterr().out
    assert code == 0
    assert "RESULT: PASS" in out
    assert "WIN_RATE (derived from mom-comparison counts)" in out
    assert "compute_kpis" in out
    assert "2026-11" in out and "2025-11" in out
    assert client.closed and adapter.closed
    assert not (env / "out").exists() or not list((env / "out").iterdir())


def test_one_gp_off_by_0_02_fails_with_detail_file_outside_repo(env, capsys):
    def tweak(month, group_by, deal_types, rows):
        if month == date(2026, 11, 1) and group_by == ("LOC_NM",) and deal_types is None:
            rows[0]["GP"] += 0.02
        return rows

    out_dir = env / "out"
    code, client, adapter = _cli(["--out-dir", str(out_dir)], world=World(mom_tweak=tweak))
    out = capsys.readouterr().out
    assert code == 1
    files = list(out_dir.glob("reconcile-*.csv"))
    assert len(files) == 1
    assert re.fullmatch(r"reconcile-\d{8}-\d{6}\.csv", files[0].name)
    assert f"RESULT: FAIL (2 mismatches, detail in {files[0]})" in out
    assert REPO_ROOT not in files[0].resolve().parents
    rows = list(csv.DictReader(files[0].open(newline="")))
    assert [r["metric"] for r in rows] == ["GP", "GP"]
    assert list(rows[0]) == [
        "month", "filter", "grouping", "key", "metric", "poseidon", "mom", "rule", "mom_inquiries",
    ]  # fmt: skip
    assert {r["rule"] for r in rows} == {"abs<=0.01", "compute_kpis: abs<=0.01"}
    assert rows[0]["key"] == "SINGAPORE" or rows[1]["key"] == "SINGAPORE"
    assert client.closed and adapter.closed


def test_default_out_dir_is_localappdata(env, capsys):
    def tweak(month, group_by, deal_types, rows):
        if group_by == ("LOC_NM",):
            rows[0]["GP"] += 1.0
        return rows

    code, _, _ = _cli([], world=World(mom_tweak=tweak))
    assert code == 1
    assert list((env / "localappdata" / "poseidon" / "reconcile").glob("reconcile-*.csv"))


def test_out_dir_inside_repo_is_refused(env, capsys):
    target = REPO_ROOT / "backend" / "reconcile-out-should-not-exist"
    code, client, _ = _cli(["--out-dir", str(target)])
    captured = capsys.readouterr()
    assert code == 2
    assert "out-dir" in captured.err
    assert not target.exists()
    assert not client.closed  # refused before any client is built


def test_stdout_has_no_metric_values_or_key_values(env, capsys):
    def tweak(month, group_by, deal_types, rows):
        if group_by == ("CUST_NM",):
            rows[0]["VOLUME"] += 50.0  # force a FAIL so the detail path is printed too
        return rows

    code, _, _ = _cli(["--out-dir", str(env / "out")], world=World(mom_tweak=tweak))
    out = capsys.readouterr().out
    assert code == 1
    # the detail path holds a timestamp that could contain "12345"; judge only what precedes it
    out = out.split("detail in ")[0]
    assert SECRET_VOLUME not in out
    for fragment in ("12345", "2500.25", "800.5", "4300", "610.5", "999.9"):
        assert fragment not in out
    for name in ("ACME", "BETA MARINE", "GAMMA", "SINGAPORE", "ROTTERDAM", "OFFICE ONE"):
        assert name not in out


def test_missing_pandas_message(monkeypatch, capsys):
    from poseidon.scripts import reconcile_mom_comparison

    monkeypatch.setitem(sys.modules, "pandas", None)
    code = reconcile_mom_comparison.main([])
    captured = capsys.readouterr()
    assert code == 2
    expected = 'install the reconcile extra: uv pip install -e "backend[reconcile]"'
    assert captured.err.strip() == expected
    assert captured.out == ""


def test_run_module_does_not_import_pandas_at_top():
    code = (
        "import sys; sys.modules['pandas'] = None; "
        "import poseidon.scripts.reconcile.run, poseidon.scripts.reconcile_mom_comparison"
    )
    result = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    ("setup", "expect"),
    [
        ("no_path", "MOM_COMPARISON_PATH"),
        ("bad_path", "MOM_COMPARISON_PATH"),
        ("synthetic", "DATA_BACKEND"),
    ],
)
def test_setup_errors_exit_2_with_one_line(env, monkeypatch, capsys, setup, expect):
    settings = None
    if setup == "no_path":
        monkeypatch.delenv("MOM_COMPARISON_PATH")
    elif setup == "bad_path":
        monkeypatch.setenv("MOM_COMPARISON_PATH", str(env))
    else:
        settings = SimpleNamespace(data_backend="synthetic")
    monkeypatch.setenv("SNOWFLAKE_ACCOUNT", "SECRET-ACCOUNT-VALUE")
    code, client, _ = _cli(["--out-dir", str(env / "out")], settings=settings)
    captured = capsys.readouterr()
    assert code == 2
    assert expect in captured.err
    assert len(captured.err.strip().splitlines()) == 1
    assert "SECRET-ACCOUNT-VALUE" not in captured.err + captured.out
    assert not client.closed


# -- errors after setup (R20) -------------------------------------------------------------------

LEAK = "98765.4321"


class _RaisingAdapter(FakeAdapter):
    def sql(self, q):
        raise RuntimeError(f"SQL compilation error near {LEAK} in: {q[:20]}")


def _run_error_cli(env, adapter=None, mom=None):
    world = World()
    client = FakeClient(world)
    adapter = adapter or FakeAdapter(world)
    code = run.cli(
        ["--out-dir", str(env / "out")],
        settings_factory=lambda: SimpleNamespace(data_backend="snowflake"),
        client_factory=lambda s: client,
        adapter_factory=lambda s: adapter,
        mom_loader=lambda path: mom or _mom(),
        today=TODAY,
    )
    return code, client, adapter


def test_adapter_error_exits_2_value_safe_with_error_file(env, capsys):
    code, client, adapter = _run_error_cli(env, adapter=_RaisingAdapter(World()))
    captured = capsys.readouterr()
    assert code == 2
    assert LEAK not in captured.out + captured.err
    assert captured.err.startswith("RESULT: ERROR (RuntimeError, detail in ")
    assert len(captured.err.strip().splitlines()) == 1
    files = list((env / "out").glob("reconcile-error-*.txt"))
    assert len(files) == 1
    assert re.fullmatch(r"reconcile-error-\d{8}-\d{6}\.txt", files[0].name)
    assert LEAK in files[0].read_text(encoding="utf-8")
    assert str(files[0]) in captured.err
    assert client.closed


def test_error_line_carries_errno_when_present(env, capsys):
    class WithErrno(RuntimeError):
        errno = 2003

    class Boom(FakeAdapter):
        def sql(self, q):
            raise WithErrno(LEAK)

    code, _, _ = _run_error_cli(env, adapter=Boom(World()))
    err = capsys.readouterr().err
    assert code == 2
    assert "RESULT: ERROR (WithErrno errno 2003, detail in " in err
    assert LEAK not in err


def test_compute_kpis_keyerror_exits_2_value_safe(env, capsys):
    def bad_kpis(a, b):
        raise KeyError(LEAK)

    mom = MomFunctions(
        compute_kpis=bad_kpis, execute_query=lambda adapter, q: adapter.sql(q).to_pandas()
    )
    code, _, _ = _run_error_cli(env, mom=mom)
    captured = capsys.readouterr()
    assert code == 2
    assert LEAK not in captured.out + captured.err
    assert "RESULT: ERROR (KeyError, detail in " in captured.err
    files = list((env / "out").glob("reconcile-error-*.txt"))
    assert len(files) == 1 and LEAK in files[0].read_text(encoding="utf-8")


# -- the real rendered SQL through the live guards ----------------------------------------------


def test_every_grid_shape_of_rendered_sql_passes_both_guards(monkeypatch):
    monkeypatch.delenv("DEPLOY_MODE", raising=False)
    from poseidon.core.data.snowflake_client import assert_read_only
    from poseidon.scripts.reconcile.baseline import render_mom_sql
    from poseidon.scripts.reconcile.loader import load_mom

    fixture_guard = load_mom(FAKE_MOM_DIR).execute_query

    session = FakeAdapter(World())
    shapes = 0
    for group_by in run.GROUPINGS:
        for deal_types in (None, ("O'BRIEN & SONS",)):
            sql = render_mom_sql(date(2026, 11, 1), group_by, deal_types)
            assert_read_only(sql)
            fixture_guard(session, sql)
            shapes += 1
    assert shapes == 12


# -- final-review fixes -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "exc", [ImportError("x"), AttributeError("_compute_kpis"), SyntaxError("y")]
)
def test_loader_failures_of_any_type_are_setup_errors(env, capsys, exc):
    def loader(path):
        raise exc

    code, client, _ = _cli(["--out-dir", str(env / "out")], loader=loader)
    captured = capsys.readouterr()
    assert code == 2
    assert len(captured.err.strip().splitlines()) == 1
    assert type(exc).__name__ in captured.err
    assert not client.closed


def test_out_dir_that_is_a_file_is_a_setup_error(env, capsys):
    target = env / "afile"
    target.write_text("x")
    code, client, _ = _cli(["--out-dir", str(target)])
    captured = capsys.readouterr()
    assert code == 2
    assert len(captured.err.strip().splitlines()) == 1
    assert "out-dir" in captured.err
    assert not client.closed


def test_error_file_write_failure_leaks_nothing(env, capsys, monkeypatch):
    def broken(exc, out_dir):
        raise OSError("disk full")

    monkeypatch.setattr(run, "_write_error", broken)
    code, _, _ = _run_error_cli(env, adapter=_RaisingAdapter(World()))
    captured = capsys.readouterr()
    assert code == 2
    assert LEAK not in captured.out + captured.err
    assert captured.err.strip() == "RESULT: ERROR (RuntimeError, detail file not written)"


def test_failing_close_does_not_lose_the_summary(env, capsys):
    world = World()
    client, adapter = FakeClient(world), FakeAdapter(world)

    def boom():
        raise RuntimeError(LEAK)

    client.close = adapter.close = boom
    code = run.cli(
        ["--out-dir", str(env / "out")],
        settings_factory=lambda: SimpleNamespace(data_backend="snowflake"),
        client_factory=lambda s: client,
        adapter_factory=lambda s: adapter,
        mom_loader=lambda path: _mom(),
        today=TODAY,
    )
    captured = capsys.readouterr()
    assert code == 0
    assert "RESULT: PASS" in captured.out
    assert LEAK not in captured.out + captured.err


def test_cli_end_to_end_through_default_loader_on_fixture(env, capsys, monkeypatch):
    monkeypatch.delenv("DEPLOY_MODE", raising=False)
    world = World()
    client = FakeClient(world)
    adapter = FakeAdapter(world)
    code = run.cli(
        ["--out-dir", str(env / "out")],
        settings_factory=lambda: SimpleNamespace(data_backend="snowflake"),
        client_factory=lambda s: client,
        adapter_factory=lambda s: adapter,
        today=TODAY,
    )
    out = capsys.readouterr().out
    assert code == 0, out
    assert "RESULT: PASS" in out
    assert len(adapter.queries) == 48


def test_real_session_adapter_through_cli_with_fake_connect(env, capsys, monkeypatch):
    monkeypatch.delenv("DEPLOY_MODE", raising=False)
    connects = []

    class Cur:
        description = [("VOLUME",), ("GP",), ("MARGIN",), ("WON",), ("INQUIRIES",), ("LOST",)]

        def execute(self, q):
            pass

        def fetchall(self):
            return []

        def close(self):
            pass

    class Conn:
        def cursor(self):
            return Cur()

        def close(self):
            pass

    adapter = run.SessionAdapter(_settings_ns(), connect=lambda **k: connects.append(k) or Conn())
    world = World(empty=True)
    code = run.cli(
        ["--out-dir", str(env / "out")],
        settings_factory=lambda: SimpleNamespace(data_backend="snowflake"),
        client_factory=lambda s: FakeClient(world),
        adapter_factory=lambda s: adapter,
        today=TODAY,
    )
    assert code == 0, capsys.readouterr().out
    assert len(connects) == 1


def test_detail_csv_win_rate_rows_carry_mom_inquiries(env, capsys):
    class DropsAll(FakeClient):
        def run_breakdown_query(self, spec):
            return BreakdownResult(spec.entity, spec.group_by, [])

    world = World()
    out_dir = env / "out"
    code = run.cli(
        ["--out-dir", str(out_dir)],
        settings_factory=lambda: SimpleNamespace(data_backend="snowflake"),
        client_factory=lambda s: DropsAll(world),
        adapter_factory=lambda s: FakeAdapter(world),
        mom_loader=lambda path: _mom(),
        today=TODAY,
    )
    out = capsys.readouterr().out
    assert code == 1
    (path,) = out_dir.glob("reconcile-*.csv")
    rows = list(csv.DictReader(path.open(newline="")))
    assert "mom_inquiries" in rows[0]
    win = [r for r in rows if r["metric"] == "WIN_RATE"]
    assert win and all(r["mom_inquiries"] != "" and float(r["mom_inquiries"]) >= 5 for r in win)
    assert all(r["mom_inquiries"] == "" for r in rows if r["metric"] != "WIN_RATE")
    assert "mom_inquiries" not in out


# -- Win Rate cutoff-boundary row ---------------------------------------------------------------


@pytest.fixture
def exactly_five(monkeypatch):
    """BETA MARINE gets exactly 5 inquiries, so its per-customer Win Rate sits on the cutoff."""
    atoms = [(*a[:7], 5) if a[1] == "BETA MARINE" else a for a in ATOMS]
    monkeypatch.setattr(sys.modules[__name__], "ATOMS", atoms)


class _CutoffClient(FakeClient):
    """Drops BETA MARINE from the Win Rate breakdown.

    Like the pre-D89 certified HAVING on FLOAT noise.
    """

    def run_breakdown_query(self, spec):
        result = super().run_breakdown_query(spec)
        result.rows[:] = [r for r in result.rows if r.key != "BETA MARINE"]
        return result


def _cutoff_cli(env):
    world = World()
    return run.cli(
        ["--out-dir", str(env / "out")],
        settings_factory=lambda: SimpleNamespace(data_backend="snowflake"),
        client_factory=lambda s: _CutoffClient(world),
        adapter_factory=lambda s: FakeAdapter(world),
        mom_loader=lambda path: _mom(),
        today=TODAY,
    )


def test_cli_boundary_only_fails_with_row_and_detail(env, capsys, exactly_five):
    code = _cutoff_cli(env)
    out = capsys.readouterr().out
    assert code == 1, out
    label = "WIN_RATE at the 5-inquiry cutoff (regression guard)"
    lines = out.splitlines()
    i = next(n for n, line in enumerate(lines) if line.startswith("WIN_RATE (derived"))
    assert lines[i + 1].startswith(label)
    # 4 months, CUST_NM grouping, unfiltered (BETA MARINE is deal type B)
    assert lines[i + 1].split()[-1] == "4"
    checked, matched, mismatched = lines[i].split()[-3:]
    assert int(checked) == int(matched) + 4 and mismatched == "0"
    (path,) = (env / "out").glob("reconcile-*.csv")
    assert lines[-1] == f"RESULT: FAIL (0 mismatches, 4 at the Win Rate cutoff, detail in {path})"
    assert "boundary detail in" not in out
    for fragment in ("12345", "2500.25", "800.5", "BETA MARINE", "ACME", "SINGAPORE"):
        assert fragment not in out
    rows = list(csv.DictReader(path.open(newline="")))
    assert len(rows) == 4
    assert {r["rule"] for r in rows} == {"win-rate-cutoff-boundary"}
    assert {r["key"] for r in rows} == {"BETA MARINE"}
    assert all(float(r["mom_inquiries"]) == 5.0 and r["poseidon"] == "" for r in rows)


def test_cli_without_boundary_has_zero_row_and_no_detail_line(env, capsys):
    code, _, _ = _cli(["--out-dir", str(env / "out")])
    out = capsys.readouterr().out
    assert code == 0
    assert "boundary detail in" not in out
    lines = out.splitlines()
    prefix = "WIN_RATE at the 5-inquiry cutoff (regression guard)"
    row = next(ln for ln in lines if ln.startswith(prefix))
    assert row.split()[-1] == "0"
    assert lines[-1] == "RESULT: PASS"
