"""The shaping helpers on their own: paging, truncation, rounding, nulls."""

from __future__ import annotations

from aigod.tools._shaping import compact, drop_nulls, page, round_floats, truncate


def test_drop_nulls_leaves_lists_alone() -> None:
    data = {"a": None, "b": {"c": None, "d": 1}, "e": [None, {"f": None, "g": 2}]}
    assert drop_nulls(data) == {"b": {"d": 1}, "e": [None, {"g": 2}]}


def test_drop_nulls_keeps_false_and_zero() -> None:
    assert drop_nulls({"paused": False, "kills": 0, "traits": []}) == {
        "paused": False,
        "kills": 0,
        "traits": [],
    }


def test_drop_nulls_passes_scalars_through() -> None:
    assert drop_nulls(5) == 5
    assert drop_nulls("Aletalda") == "Aletalda"
    assert drop_nulls(None) is None


def test_round_floats_makes_whole_numbers_integers() -> None:
    assert round_floats({"zoom": 270.0, "eta_s": 2.04, "x": 47.54}) == {
        "zoom": 270,
        "eta_s": 2,
        "x": 47.5,
    }
    assert isinstance(round_floats({"zoom": 270.0})["zoom"], int)


def test_round_floats_leaves_bools_and_ints_alone() -> None:
    assert round_floats({"moving": True, "width": 96}) == {"moving": True, "width": 96}
    assert round_floats({"moving": True})["moving"] is True


def test_round_floats_walks_lists() -> None:
    assert round_floats([0.30000000000000004, {"v": 1.25}], 2) == [0.3, {"v": 1.25}]


def test_compact_does_both() -> None:
    assert compact({"a": None, "b": 1.0, "c": [{"d": None, "e": 2.5}]}) == {
        "b": 1,
        "c": [{"e": 2.5}],
    }


def test_page_windows_and_reports_has_more() -> None:
    items = list(range(5))
    assert page(items, 2) == ([0, 1], True)
    assert page(items, 2, 2) == ([2, 3], True)
    assert page(items, 2, 4) == ([4], False)
    assert page(items, 2, 5) == ([], False)
    assert page(items, 10) == (items, False)


def test_page_handles_an_empty_list() -> None:
    assert page([], 5) == ([], False)


def test_truncate_counts_what_it_left_out() -> None:
    items = list(range(5))
    assert truncate(items, 2) == ([0, 1], 3)
    assert truncate(items, 5) == (items, 0)
    assert truncate(items, 10) == (items, 0)
    assert truncate([], 3) == ([], 0)
