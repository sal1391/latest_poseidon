"""Cell comparison rules between Poseidon and mom-comparison (Carlos, 2026-12-10)."""

from __future__ import annotations

import math
from dataclasses import dataclass

MOM_TO_POSEIDON = {
    "VOLUME": "VOLUME",
    "GP": "GP",
    "MARGIN": "MARGIN",
    "WON": "NUM_WON",
    "INQUIRIES": "NUM_INQUIRIES",
    "LOST": "NUM_LOST",
}
COUNT_METRICS = frozenset({"NUM_WON", "NUM_INQUIRIES", "NUM_LOST"})
_ABS_TOLERANCE = {"VOLUME": 0.01, "GP": 0.01, "MARGIN": 0.0001, "WIN_RATE": 0.0001}
MIN_INQUIRIES_FOR_WIN_RATE = 5
# Count columns are FLOAT in Snowflake: summing order leaves ~1e-9 noise (Carlos, 2026-12-14).
# Used for count equality and for the >= 5 Win Rate cutoff, so noise cannot straddle it.
COUNT_TOLERANCE = 1e-6


@dataclass(frozen=True)
class Mismatch:
    key: tuple
    metric: str
    poseidon: float | None
    mom: float | None
    rule: str


@dataclass(frozen=True)
class Boundary:
    """Poseidon WIN_RATE None where mom has a number and its inquiries sit on the cutoff.

    Regression guard since D89 (any case fails the run). The certified guard once ran
    ``HAVING SUM("#_INQUIRIES") >= 5`` on a FLOAT column, so a group of exactly 5 could sum to
    4.9999999999 and be dropped; D89 rounds the sum to 6 decimals, so the expected count is 0.
    """

    key: tuple
    mom: float
    mom_inquiries: float


def tolerance_ok(metric: str, a: float, b: float) -> bool:
    if metric in COUNT_METRICS:
        return abs(float(a) - float(b)) <= COUNT_TOLERANCE
    # round away float noise: 100.01 - 100.00 is 0.010000000000005 in binary
    return round(abs(a - b), 9) <= _ABS_TOLERANCE[metric]


def _norm(value: float | None) -> float | None:
    if value is None:
        return None
    value = float(value)
    return None if math.isnan(value) else value


def _mom_cells(raw: dict[str, float | None]) -> dict[str, float | None]:
    cells = {MOM_TO_POSEIDON[k]: _norm(v) for k, v in raw.items() if k in MOM_TO_POSEIDON}
    won, inq = cells.get("NUM_WON"), cells.get("NUM_INQUIRIES")
    if won is None or inq is None or inq < MIN_INQUIRIES_FOR_WIN_RATE - COUNT_TOLERANCE:
        cells["WIN_RATE"] = None
    else:
        cells["WIN_RATE"] = won / inq
    return cells


def _none_matches_zero(metric: str, mom_value: float | None, mom: dict) -> bool:
    if mom_value != 0.0:
        return False
    if metric == "MARGIN":
        return mom.get("VOLUME") == 0.0
    if metric == "WIN_RATE":
        inq = mom.get("NUM_INQUIRIES")
        return inq is not None and inq < MIN_INQUIRIES_FOR_WIN_RATE - COUNT_TOLERANCE
    return False


def compare_cells_full(
    poseidon: dict[tuple, dict[str, float | None]],
    mom: dict[tuple, dict[str, float | None]],
) -> tuple[list[Mismatch], dict[str, int], list[Boundary]]:
    """The mismatches, the boundary cases (not mismatches), and per Poseidon metric name how
    many (key, metric) pairs were compared.

    A pair is compared when it is in a Poseidon cell, or is a metric mom carries for a key only
    mom has; a key-set mismatch counts as compared too.
    """
    out: list[Mismatch] = []
    boundary: list[Boundary] = []
    checked: dict[str, int] = {}

    def count(metric: str) -> None:
        checked[metric] = checked.get(metric, 0) + 1

    for key, p_cells in poseidon.items():
        for metric in p_cells:
            count(metric)
        if key not in mom:
            out += [Mismatch(key, m, _norm(v), None, "key-set") for m, v in p_cells.items()]
            continue
        m_cells = _mom_cells(mom[key])
        for metric, p_raw in p_cells.items():
            p, m = _norm(p_raw), m_cells.get(metric)
            if p is None and m is None:
                continue
            if p is None:
                if _none_matches_zero(metric, m, m_cells):
                    continue
                inq = m_cells.get("NUM_INQUIRIES")
                if (
                    metric == "WIN_RATE"
                    and inq is not None
                    and abs(inq - MIN_INQUIRIES_FOR_WIN_RATE) <= COUNT_TOLERANCE
                ):
                    boundary.append(Boundary(key, m, inq))
                    continue
                out.append(Mismatch(key, metric, p, m, "none-vs-number"))
            elif m is None:
                out.append(Mismatch(key, metric, p, m, "number-vs-none"))
            elif not tolerance_ok(metric, p, m):
                bound = COUNT_TOLERANCE if metric in COUNT_METRICS else _ABS_TOLERANCE[metric]
                rule = f"abs<={bound}"
                out.append(Mismatch(key, metric, p, m, rule))
    for key, raw in mom.items():
        if key not in poseidon:
            cells = _mom_cells(raw)
            for m in MOM_TO_POSEIDON.values():
                if m in cells:
                    count(m)
                    out.append(Mismatch(key, m, None, cells[m], "key-set"))
    return out, checked, boundary


def compare_cells_counted(
    poseidon: dict[tuple, dict[str, float | None]],
    mom: dict[tuple, dict[str, float | None]],
) -> tuple[list[Mismatch], dict[str, int]]:
    return compare_cells_full(poseidon, mom)[:2]


def compare_cells(
    poseidon: dict[tuple, dict[str, float | None]],
    mom: dict[tuple, dict[str, float | None]],
) -> list[Mismatch]:
    return compare_cells_counted(poseidon, mom)[0]
