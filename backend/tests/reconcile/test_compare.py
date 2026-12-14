import math

from poseidon.scripts.reconcile.compare import Mismatch, compare_cells, tolerance_ok

K = ("PORT A",)


def test_tolerances():
    assert tolerance_ok("GP", 100.00, 100.01)
    assert not tolerance_ok("GP", 100.00, 100.02)
    assert tolerance_ok("VOLUME", 5.0, 5.01)
    assert tolerance_ok("NUM_WON", 3, 3.0)
    assert not tolerance_ok("NUM_WON", 3, 3.5)
    # exactly 0.0001 apart is inside "<= 0.0001"; the brief listed 1.23466 as failing, which
    # contradicts its own rule, so the failing case here is 1.23467
    assert tolerance_ok("MARGIN", 1.23456, 1.23466)
    assert not tolerance_ok("MARGIN", 1.23456, 1.23467)
    assert tolerance_ok("MARGIN", 1.23456, 1.23460)
    assert tolerance_ok("WIN_RATE", 0.5, 0.50009)


def test_name_mapping_and_match():
    p = {K: {"VOLUME": 10.0, "NUM_WON": 3, "NUM_INQUIRIES": 8, "NUM_LOST": 5}}
    m = {K: {"VOLUME": 10.0, "WON": 3.0, "INQUIRIES": 8.0, "LOST": 5.0}}
    assert compare_cells(p, m) == []
    m[K]["LOST"] = 6.0
    assert compare_cells(p, m) == [Mismatch(K, "NUM_LOST", 5, 6.0, "abs<=1e-06")]


def test_none_vs_zero_rules():
    # MARGIN None vs 0.0 ok only where mom VOLUME is 0
    ok = compare_cells({K: {"MARGIN": None}}, {K: {"MARGIN": 0.0, "VOLUME": 0.0}})
    assert ok == []
    bad = compare_cells({K: {"MARGIN": None}}, {K: {"MARGIN": 0.0, "VOLUME": 4.0}})
    assert [x.metric for x in bad] == ["MARGIN"]
    # other metrics never match None to 0.0
    assert compare_cells({K: {"GP": None}}, {K: {"GP": 0.0}})
    # number vs None is a mismatch; None vs None and NaN match
    assert compare_cells({K: {"GP": 1.0}}, {K: {"GP": None}})
    assert compare_cells({K: {"GP": None}}, {K: {"GP": math.nan}}) == []
    assert compare_cells({K: {"GP": None}}, {K: {"GP": None}}) == []
    assert compare_cells({K: {"GP": 1.0}}, {K: {"GP": math.nan}})


def test_key_only_on_one_side_is_a_mismatch():
    out = compare_cells({K: {"GP": 1.0, "VOLUME": 2.0}}, {})
    assert [(x.metric, x.mom, x.rule) for x in out] == [
        ("GP", None, "key-set"),
        ("VOLUME", None, "key-set"),
    ]
    out = compare_cells({}, {K: {"GP": 1.0, "WON": 2.0}})
    assert [(x.metric, x.poseidon, x.mom, x.rule) for x in out] == [
        ("GP", None, 1.0, "key-set"),
        ("NUM_WON", None, 2.0, "key-set"),
    ]


def test_win_rate_derived_with_guard():
    mom = {K: {"WON": 2.0, "INQUIRIES": 8.0}}
    assert compare_cells({K: {"WIN_RATE": 0.25}}, mom) == []
    assert compare_cells({K: {"WIN_RATE": 0.30}}, mom)[0].metric == "WIN_RATE"
    # INQUIRIES < 5: mom rate is None, Poseidon None matches
    small = {K: {"WON": 1.0, "INQUIRIES": 4.0}}
    assert compare_cells({K: {"WIN_RATE": None}}, small) == []
    assert compare_cells({K: {"WIN_RATE": 0.25}}, small)
    # no WIN_RATE entry in the Poseidon dict means not checked
    assert compare_cells({K: {"NUM_WON": 1}}, small) == []


def test_counted_reports_pairs_compared_alongside_mismatches():
    from poseidon.scripts.reconcile.compare import compare_cells_counted

    k2, k3 = ("PORT B",), ("PORT C",)
    p = {
        K: {"VOLUME": 10.0, "NUM_WON": 3, "WIN_RATE": None},
        k2: {"VOLUME": 1.0},  # key only Poseidon has
    }
    m = {
        K: {"VOLUME": 10.5, "WON": 3.0, "INQUIRIES": 2.0},
        k3: {"VOLUME": 4.0, "GP": 1.0},  # key only mom has: the metrics it carries
    }
    mismatches, checked = compare_cells_counted(p, m)
    assert checked == {"VOLUME": 3, "NUM_WON": 1, "WIN_RATE": 1, "GP": 1}
    assert mismatches == compare_cells(p, m)
    # every mismatch is a compared pair
    assert len(mismatches) <= sum(checked.values())


def test_counts_absorb_float_noise_but_catch_real_miscounts():
    for metric in ("NUM_WON", "NUM_INQUIRIES", "NUM_LOST"):
        assert tolerance_ok(metric, 12.000000000001, 11.999999999999)
        assert tolerance_ok(metric, 3, 3.0)
        assert tolerance_ok(metric, 3, 3.0000009)
        assert not tolerance_ok(metric, 3, 3.000002)
        assert not tolerance_ok(metric, 3, 3.5)


def test_derived_win_rate_cutoff_tolerates_noise_around_five():
    # inquiries 4.9999999999 is within 1e-6 of 5: treated as 5, so WIN_RATE is derived and compared
    near = {K: {"WON": 2.5, "INQUIRIES": 4.9999999999}}
    assert compare_cells({K: {"WIN_RATE": 0.5}}, near) == []
    # Poseidon None on the cutoff is the known boundary case, reported separately (Carlos)
    assert compare_cells({K: {"WIN_RATE": None}}, near) == []
    # a genuinely small denominator still derives None
    below = {K: {"WON": 2.5, "INQUIRIES": 4.99}}
    assert compare_cells({K: {"WIN_RATE": None}}, below) == []
    assert [m.rule for m in compare_cells({K: {"WIN_RATE": 0.5}}, below)] == ["number-vs-none"]


def test_poseidon_none_at_the_five_inquiry_cutoff_is_boundary_not_mismatch():
    from poseidon.scripts.reconcile.compare import Boundary, compare_cells_full

    near = {K: {"WON": 2.0, "INQUIRIES": 4.9999999999}}
    mismatches, checked, boundary = compare_cells_full({K: {"WIN_RATE": None}}, near)
    assert mismatches == []
    assert checked == {"WIN_RATE": 1}
    assert len(boundary) == 1
    assert boundary[0] == Boundary(K, boundary[0].mom, 4.9999999999)
    assert abs(boundary[0].mom - 0.4) < 1e-9


def test_poseidon_none_with_plenty_of_inquiries_is_still_a_mismatch():
    from poseidon.scripts.reconcile.compare import compare_cells_full

    mismatches, _, boundary = compare_cells_full(
        {K: {"WIN_RATE": None}}, {K: {"WON": 2.0, "INQUIRIES": 7.0}}
    )
    assert [m.rule for m in mismatches] == ["none-vs-number"]
    assert boundary == []


def test_poseidon_number_vs_mom_none_is_still_a_mismatch_at_the_cutoff():
    from poseidon.scripts.reconcile.compare import compare_cells_full

    mismatches, _, boundary = compare_cells_full(
        {K: {"WIN_RATE": 0.4}}, {K: {"WON": 2.0, "INQUIRIES": 4.99}}
    )
    assert [m.rule for m in mismatches] == ["number-vs-none"]
    assert boundary == []
