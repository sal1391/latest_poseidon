"""``table_part``'s optional ``formats`` and ``title`` hints (output-formatting F3/F4)."""

import pytest

from poseidon.core.skills.result import table_part


def test_table_part_without_hints_keeps_the_original_payload():
    part = table_part(columns=["A", "B"], rows=[["x", 1]])

    assert part == {"kind": "table", "payload": {"columns": ["A", "B"], "rows": [["x", 1]]}}


def test_table_part_with_formats_and_title_orders_keys_after_rows():
    part = table_part(
        columns=["A", "B"], rows=[["x", 1]], formats=[None, "percent"], title="Caption"
    )

    assert list(part["payload"]) == ["columns", "rows", "formats", "title"]
    assert part["payload"]["formats"] == [None, "percent"]
    assert part["payload"]["title"] == "Caption"


def test_table_part_with_only_formats_has_no_title_key():
    part = table_part(columns=["A"], rows=[], formats=["integer"])

    assert list(part["payload"]) == ["columns", "rows", "formats"]


def test_table_part_with_only_title_has_no_formats_key():
    part = table_part(columns=["A"], rows=[], title="T")

    assert list(part["payload"]) == ["columns", "rows", "title"]


def test_table_part_copies_formats():
    formats = ["integer"]
    part = table_part(columns=["A"], rows=[], formats=formats)
    formats.append("percent")

    assert part["payload"]["formats"] == ["integer"]


def test_table_part_formats_length_mismatch_raises():
    with pytest.raises(ValueError):
        table_part(columns=["A", "B"], rows=[], formats=["integer"])


def test_table_part_unknown_format_value_raises():
    with pytest.raises(ValueError):
        table_part(columns=["A"], rows=[], formats=["currency"])


def test_table_part_accepts_points_format():
    part = table_part(columns=["A"], rows=[], formats=["points"])

    assert part["payload"]["formats"] == ["points"]


def test_table_part_row_formats_order_and_copy():
    row_formats = ["percent", None]
    part = table_part(
        columns=["A", "B"],
        rows=[["x", 1], ["y", 2]],
        formats=[None, None],
        row_formats=row_formats,
        title="T",
    )
    row_formats.append("integer")

    assert list(part["payload"]) == ["columns", "rows", "formats", "row_formats", "title"]
    assert part["payload"]["row_formats"] == ["percent", None]


def test_table_part_row_formats_length_mismatch_raises():
    with pytest.raises(ValueError):
        table_part(columns=["A"], rows=[["x"], ["y"]], row_formats=["percent"])


def test_table_part_unknown_row_format_raises():
    with pytest.raises(ValueError):
        table_part(columns=["A"], rows=[["x"]], row_formats=["currency"])
