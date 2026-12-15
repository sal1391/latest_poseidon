"""Grid runner and CLI for the mom-comparison reconciliation.

Walks a fixed grid of months x groupings x filters, fetches Poseidon's side through
``SnowflakeDataClient`` and mom-comparison's side by running its own SQL shape through a
separate :class:`SessionAdapter`, and compares them with ``compare.py``. stdout carries counts
only; the mismatch detail (real values) goes to a CSV outside the repo.

pandas is imported lazily (the ``reconcile`` extra), never at module top.
"""

from __future__ import annotations

import argparse
import csv
import math
import os
import sys
import traceback
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from poseidon.core.data.client import PeriodRange
from poseidon.core.data.snowflake_client import (
    SnowflakeDataClient,
    _default_connect,
    assert_read_only,
    connect_kwargs,
)
from poseidon.core.data.specs import (
    BreakdownQuerySpec,
    FrameQuerySpec,
    MetricQuerySpec,
    PeriodWindow,
)
from poseidon.scripts.reconcile.baseline import render_mom_sql
from poseidon.scripts.reconcile.compare import (
    Boundary,
    Mismatch,
    compare_cells_counted,
    compare_cells_full,
)
from poseidon.scripts.reconcile.loader import MomFunctions

ENTITY = "MARINE_SALES_PLANNING_V"
TRADE_CUT = "DEAL_CLASSIFICATION_TRADE_CUT"
REPO_ROOT = Path(__file__).resolve().parents[4]

GROUPINGS: tuple[tuple[str, ...], ...] = (
    (),
    ("LOC_NM",),
    ("CUST_NM",),
    ("PRIMARY_BRKR_OFFICE",),
    (TRADE_CUT,),
    ("CUST_NM", "LOC_NM"),
)
SIX_METRICS = ("VOLUME", "GP", "MARGIN", "NUM_WON", "NUM_INQUIRIES", "NUM_LOST")
SUMMARY_METRICS = (*SIX_METRICS, "WIN_RATE")
BOUNDARY_ROW = "WIN_RATE at the 5-inquiry cutoff (regression guard)"
BOUNDARY_RULE = "win-rate-cutoff-boundary"
KPI_ROW = "compute_kpis re-check"
DUP_ROW = "duplicate keys"
_KPI_TO_MOM = (
    ("volume", "VOLUME"),
    ("gp", "GP"),
    ("margin", "MARGIN"),
    ("won", "WON"),
    ("inquiries", "INQUIRIES"),
    ("lost", "LOST"),
)
_MOM_TO_POSEIDON = {
    "VOLUME": "VOLUME",
    "GP": "GP",
    "MARGIN": "MARGIN",
    "WON": "NUM_WON",
    "INQUIRIES": "NUM_INQUIRIES",
    "LOST": "NUM_LOST",
}
_LABELS = {"WIN_RATE": "WIN_RATE (derived from mom-comparison counts)"}


# -- grid ---------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Cell:
    month: date  # first day of the month
    group_by: tuple[str, ...]
    deal_types: tuple[str, ...] | None  # None = unfiltered


def _shift_month(d: date, months: int) -> date:
    index = d.year * 12 + (d.month - 1) + months
    return date(index // 12, index % 12 + 1, 1)


def build_grid(
    periods: PeriodRange, deal_types: list[str], today: date | None = None
) -> list[Cell]:
    if not deal_types:
        raise ValueError("deal_types is empty: cannot build the filtered half of the grid")
    if periods.end is None:
        raise ValueError("the entity has no rows: nothing to reconcile")
    # The planning view runs into the future, so anchor on today when data runs ahead of it.
    anchor = min(periods.end.replace(day=1), (today or date.today()).replace(day=1))
    latest = _shift_month(anchor, -1)
    months = [latest, _shift_month(anchor, -2), _shift_month(anchor, -3), _shift_month(latest, -12)]
    filters: tuple[tuple[str, ...] | None, ...] = (None, (sorted(deal_types)[0],))
    return [Cell(m, g, f) for m in months for g in GROUPINGS for f in filters]


# -- report -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Found:
    cell: Cell
    mismatch: Mismatch
    source: str  # "frame" or "compute_kpis"
    mom_inquiries: float | None = None  # mom-side INQUIRIES for a WIN_RATE mismatch (local CSV)


@dataclass(frozen=True)
class BoundaryFound:
    cell: Cell
    boundary: Boundary


@dataclass
class Report:
    checked: dict[str, int] = field(default_factory=dict)
    mismatched: dict[str, int] = field(default_factory=dict)
    found: list[Found] = field(default_factory=list)
    boundary: list[BoundaryFound] = field(default_factory=list)

    def matched(self, bucket: str) -> int:
        n = self.checked.get(bucket, 0) - self.mismatched.get(bucket, 0)
        return n - len(self.boundary) if bucket == "WIN_RATE" else n

    def _add_checked(self, bucket: str, n: int = 1) -> None:
        self.checked[bucket] = self.checked.get(bucket, 0) + n

    def _add_found(
        self,
        cell: Cell,
        mismatch: Mismatch,
        source: str,
        mom_inquiries: float | None = None,
    ) -> None:
        if source == "compute_kpis":
            bucket = KPI_ROW
        elif mismatch.rule == "duplicate-key":
            bucket = DUP_ROW
        else:
            bucket = mismatch.metric
        self.mismatched[bucket] = self.mismatched.get(bucket, 0) + 1
        self.found.append(Found(cell, mismatch, source, mom_inquiries))


# -- sessions -----------------------------------------------------------------------------------


class _Result:
    def __init__(self, rows: list[tuple], columns: list[str]) -> None:
        self._rows, self._columns = rows, columns

    def to_pandas(self) -> Any:
        import pandas as pd  # lazy: the reconcile extra

        return pd.DataFrame(self._rows, columns=self._columns)


class SessionAdapter:
    """``.sql(q).to_pandas()`` over its OWN Snowflake connection.

    The app client deliberately has no raw-SQL method; the baseline SQL gets its path here only.
    """

    def __init__(self, settings: Any, connect: Callable[..., Any] = _default_connect) -> None:
        self._settings = settings
        self._connect = connect
        self._conn: Any = None

    def sql(self, q: str) -> _Result:
        assert_read_only(q)
        if self._conn is None:
            self._conn = self._connect(**connect_kwargs(self._settings))
        cursor = self._conn.cursor()
        try:
            cursor.execute(q)
            raw = cursor.fetchall()
            columns = [str(d[0]).upper() for d in cursor.description]
        finally:
            cursor.close()
        rows = [
            tuple(float(v) if isinstance(v, Decimal) else v for v in row) for row in raw
        ]
        return _Result(rows, columns)

    def close(self) -> None:
        conn, self._conn = self._conn, None
        if conn is not None:
            conn.close()


# -- frames to key dicts ------------------------------------------------------------------------


def _clean(value: Any) -> float | None:
    if value is None:
        return None
    value = float(value)
    return None if math.isnan(value) else value


def _mom_dict(df: Any, group_by: tuple[str, ...]) -> tuple[dict, list[tuple]]:
    cells: dict[tuple, dict[str, float | None]] = {}
    dups: list[tuple] = []
    for record in df.to_dict("records"):
        record = {str(k).upper(): v for k, v in record.items()}
        key = tuple(str(record[c]) for c in group_by)
        if key in cells:
            dups.append(key)
            continue
        cells[key] = {m: _clean(record[m]) for m in _MOM_TO_POSEIDON if m in record}
    if not group_by and not cells:
        cells[()] = {}  # a month with no rows: Poseidon's totals are all None, so None meets None
    return cells, dups


def _filters(cell: Cell) -> dict[str, tuple[str, ...]]:
    return {TRADE_CUT: cell.deal_types} if cell.deal_types else {}


def _window(month: date) -> PeriodWindow:
    return PeriodWindow(month, _shift_month(month, 1))


def _totals(client: Any, cell: Cell, cache: dict) -> dict[str, float | None]:
    """Seven-metric totals in TWO calls: the certified builder's HAVING on WIN_RATE would blank
    every metric of a small cell if the seven were asked together."""
    cache_key = (cell.month, cell.deal_types)
    if cache_key not in cache:
        window, filters = _window(cell.month), _filters(cell)
        values = dict(
            client.run_metric_query(
                MetricQuerySpec(ENTITY, SIX_METRICS, window, filters=filters)
            ).values
        )
        values.update(
            client.run_metric_query(
                MetricQuerySpec(ENTITY, ("WIN_RATE",), window, filters=filters)
            ).values
        )
        cache[cache_key] = values
    return cache[cache_key]


def _poseidon_grouped(
    client: Any, cell: Cell
) -> tuple[dict[tuple, dict[str, float | None]], list[tuple], list[Mismatch]]:
    window, filters = _window(cell.month), _filters(cell)
    frame = client.run_frame_query(
        FrameQuerySpec(ENTITY, SIX_METRICS, window, cell.group_by, filters=filters)
    )
    cells: dict[tuple, dict[str, float | None]] = {}
    dups: list[tuple] = []
    for row in frame.rows:
        key = tuple(str(k) for k in row.keys)
        if key in cells:
            dups.append(key)
            continue
        cells[key] = dict(row.values)
    orphans: list[Mismatch] = []
    if len(cell.group_by) == 1:
        breakdown = client.run_breakdown_query(
            BreakdownQuerySpec(
                ENTITY,
                ("WIN_RATE",),
                window,
                cell.group_by[0],
                "WIN_RATE",
                top_n=100000,
                filters=filters,
            )
        )
        win_rates = {(str(r.key),): r.values.get("WIN_RATE") for r in breakdown.rows}
        for key, p_cells in cells.items():
            p_cells["WIN_RATE"] = win_rates.get(key)  # absent: HAVING dropped it, None
        orphans = [
            Mismatch(key, "WIN_RATE", _clean(value), None, "key-set")
            for key, value in win_rates.items()
            if key not in cells
        ]
    return cells, dups, orphans


# -- reconcile ----------------------------------------------------------------------------------


def _mom_inquiries(mismatch: Mismatch, mom_cells: dict) -> float | None:
    if mismatch.metric != "WIN_RATE":
        return None
    return mom_cells.get(mismatch.key, {}).get("INQUIRIES")


def reconcile(
    client: Any, mom: MomFunctions, session_adapter: Any, cells: Sequence[Cell]
) -> Report:
    report = Report()
    totals_cache: dict = {}
    for cell in cells:
        mom_df = mom.execute_query(
            session_adapter, render_mom_sql(cell.month, cell.group_by, cell.deal_types)
        )
        mom_cells, mom_dups = _mom_dict(mom_df, cell.group_by)
        totals = _totals(client, cell, totals_cache)
        orphans: list[Mismatch] = []
        if cell.group_by:
            p_cells, p_dups, orphans = _poseidon_grouped(client, cell)
        else:
            p_cells, p_dups = {(): dict(totals)}, []

        report._add_checked(DUP_ROW, 2)
        for key in [*p_dups, *mom_dups]:
            report._add_found(cell, Mismatch(key, "*", None, None, "duplicate-key"), "frame")
        for orphan in orphans:
            report._add_checked("WIN_RATE")
            report._add_found(cell, orphan, "frame", _mom_inquiries(orphan, mom_cells))

        mismatches, checked, boundary = compare_cells_full(p_cells, mom_cells)
        report.boundary += [BoundaryFound(cell, b) for b in boundary]
        for metric, n in checked.items():
            report._add_checked(metric, n)
        for mismatch in mismatches:
            report._add_found(cell, mismatch, "frame", _mom_inquiries(mismatch, mom_cells))

        if cell.group_by and len(mom_df) > 0:
            kpis = mom.compute_kpis(mom_df, mom_df)
            mom_totals = {mom_name: kpis[k]["month_a"] for k, mom_name in _KPI_TO_MOM}
            p_totals = {m: totals[m] for m in SIX_METRICS}
            kpi_mismatches, kpi_checked = compare_cells_counted({(): p_totals}, {(): mom_totals})
            report._add_checked(KPI_ROW, sum(kpi_checked.values()))
            for mismatch in kpi_mismatches:
                report._add_found(
                    cell, mismatch, "compute_kpis", _mom_inquiries(mismatch, {(): mom_totals})
                )
    return report


# -- CLI ----------------------------------------------------------------------------------------


class SetupError(Exception):
    """One-line setup problem; the message never carries a SNOWFLAKE_* value."""


def _filter_label(deal_types: tuple[str, ...] | None) -> str:
    return "all" if deal_types is None else "deal-type"


def _default_out_dir() -> Path:
    local = os.environ.get("LOCALAPPDATA")
    base = Path(local) if local else Path.home() / ".local" / "share"
    return base / "poseidon" / "reconcile"


def _resolve_out_dir(arg: str | None) -> Path:
    out = (Path(arg).expanduser() if arg else _default_out_dir()).resolve()
    if out.is_relative_to(REPO_ROOT.resolve()):
        raise SetupError("--out-dir is inside the repo: real values must never enter it")
    return out


def _check_mom_path() -> Path:
    raw = os.environ.get("MOM_COMPARISON_PATH")
    if not raw:
        raise SetupError("MOM_COMPARISON_PATH is not set (the mom-comparison export folder)")
    path = Path(raw)
    if not (path.is_dir() and (path / "app" / "agent.py").is_file()):
        raise SetupError("MOM_COMPARISON_PATH must be a folder containing app/agent.py")
    return path


def _write_detail(report: Report, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"reconcile-{datetime.now():%Y%m%d-%H%M%S}.csv"
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(
            [
                "month",
                "filter",
                "grouping",
                "key",
                "metric",
                "poseidon",
                "mom",
                "rule",
                "mom_inquiries",
            ]
        )
        for f in report.found:
            m = f.mismatch
            rule = m.rule if f.source == "frame" else f"{f.source}: {m.rule}"
            writer.writerow(
                [
                    f.cell.month.strftime("%Y-%m"),
                    "all" if f.cell.deal_types is None else ",".join(f.cell.deal_types),
                    "+".join(f.cell.group_by) or "TOTAL",
                    " | ".join(m.key),
                    m.metric,
                    "" if m.poseidon is None else m.poseidon,
                    "" if m.mom is None else m.mom,
                    rule,
                    "" if f.mom_inquiries is None else f.mom_inquiries,
                ]
            )
        for b in report.boundary:
            writer.writerow(
                [
                    b.cell.month.strftime("%Y-%m"),
                    "all" if b.cell.deal_types is None else ",".join(b.cell.deal_types),
                    "+".join(b.cell.group_by) or "TOTAL",
                    " | ".join(b.boundary.key),
                    "WIN_RATE",
                    "",
                    b.boundary.mom,
                    BOUNDARY_RULE,
                    b.boundary.mom_inquiries,
                ]
            )
    return path


def _write_error(exc: BaseException, out_dir: Path) -> Path:
    """Full message and traceback (may quote SQL or values) go to a file, never to a stream."""
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"reconcile-error-{datetime.now():%Y%m%d-%H%M%S}.txt"
    text = "".join(traceback.format_exception(exc))
    path.write_text(text, encoding="utf-8")
    return path


def _print_summary(report: Report) -> None:
    rows = []
    for m in SUMMARY_METRICS:
        rows.append((_LABELS.get(m, m), m))
        if m == "WIN_RATE":
            rows.append((BOUNDARY_ROW, BOUNDARY_ROW))
    rows += [(KPI_ROW, KPI_ROW), (DUP_ROW, DUP_ROW)]
    width = max(len(label) for label, _ in rows)
    print(f"{'metric':<{width}}  {'checked':>8}  {'matched':>8}  {'mismatched':>10}")
    for label, bucket in rows:
        if bucket == BOUNDARY_ROW:
            print(f"{label:<{width}}  {len(report.boundary):>8}  {'':>8}  {'':>10}".rstrip())
            continue
        print(
            f"{label:<{width}}  {report.checked.get(bucket, 0):>8}  "
            f"{report.matched(bucket):>8}  {report.mismatched.get(bucket, 0):>10}"
        )


def _close_quietly(resource: Any) -> None:
    try:
        resource.close()
    except Exception:  # a dead session may fail to close; it is dropped either way
        pass


def cli(
    argv: Sequence[str] | None = None,
    *,
    settings_factory: Callable[[], Any] | None = None,
    client_factory: Callable[[Any], Any] | None = None,
    adapter_factory: Callable[[Any], Any] | None = None,
    mom_loader: Callable[[Path], MomFunctions] | None = None,
    today: date | None = None,
) -> int:
    parser = argparse.ArgumentParser(prog="reconcile_mom_comparison")
    parser.add_argument("--out-dir", default=None, help="where the mismatch detail CSV goes")
    args = parser.parse_args(argv)

    try:
        mom_path = _check_mom_path()
        if settings_factory is None:
            from poseidon.core.config import Settings

            settings_factory = Settings
        try:
            settings = settings_factory()
        except Exception as exc:  # the message may quote env values: name the type only
            raise SetupError(f"cannot build Settings ({type(exc).__name__})") from None
        if getattr(settings, "data_backend", None) != "snowflake":
            raise SetupError("DATA_BACKEND must be 'snowflake' (e.g. in backend/.env)")
        out_dir = _resolve_out_dir(args.out_dir)
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise SetupError(f"--out-dir cannot be created ({type(exc).__name__})") from None
        if mom_loader is None:
            from poseidon.scripts.reconcile.loader import load_mom

            mom_loader = load_mom
        try:
            mom = mom_loader(mom_path)
        except Exception as exc:  # a refreshed export can fail in many ways
            reason = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
            raise SetupError(f"cannot load mom-comparison: {reason}") from None
    except SetupError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    client = (client_factory or SnowflakeDataClient)(settings)
    adapter = (adapter_factory or SessionAdapter)(settings)
    try:
        periods = client.available_periods(ENTITY)
        deal_types = client.list_dimension_values(ENTITY, TRADE_CUT)
        cells = build_grid(periods, deal_types, today=today)
        months = sorted({c.month for c in cells}, reverse=True)
        print("months: " + ", ".join(m.strftime("%Y-%m") for m in months))
        print("filters: " + ", ".join(sorted({_filter_label(c.deal_types) for c in cells})))
        print(f"cells: {len(cells)}")
        print("note: a browser sign-in tab may open (one per connection)")
        report = reconcile(client, mom, adapter, cells)
    except Exception as exc:  # R20: nothing after setup may escape as a traceback
        errno = getattr(exc, "errno", None)
        label = type(exc).__name__ + ("" if errno is None else f" errno {errno}")
        try:
            detail = f"detail in {_write_error(exc, out_dir)}"
        except Exception:  # a failure here must not chain the original (value-bearing) traceback
            detail = "detail file not written"
        # not raised from inside the handler's scope: no chained traceback
        error_line = f"RESULT: ERROR ({label}, {detail})"
    else:
        error_line = None
    finally:
        _close_quietly(adapter)
        _close_quietly(client)
    if error_line is not None:
        print(error_line, file=sys.stderr)
        return 2

    _print_summary(report)
    if not report.found and not report.boundary:
        print("RESULT: PASS")
        return 0
    detail = _write_detail(report, out_dir)
    cutoff = f", {len(report.boundary)} at the Win Rate cutoff" if report.boundary else ""
    print(f"RESULT: FAIL ({len(report.found)} mismatches{cutoff}, detail in {detail})")
    return 1
