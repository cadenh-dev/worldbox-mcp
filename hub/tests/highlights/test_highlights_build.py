"""`Highlight` records: title, year and rec ranges, place, order, determinism."""

from __future__ import annotations

from highlights_support import make_event

from aigod.contracts.studio import Highlight
from aigod.highlights.build import (
    REC_PADDING_S,
    build_highlights,
    highlight_place,
    rec_range,
    top_event,
)


def _drama() -> list:
    """One cluster: fire, a king killed (top event) and a speech in the same area."""
    return [
        make_event(1, year=100, importance=40, rec_time=100.0, x=10, y=10, text="fire"),
        make_event(
            2,
            year=101,
            importance=70,
            rec_time=140.5,
            x=12,
            y=10,
            text="King Bob was killed",
            caused_by="mortis",
        ),
        make_event(
            3,
            year=102,
            importance=50,
            rec_time=200.0,
            type="god_spoke",
            text="Ash take him",
            caused_by="ignis",
        ),
    ]


def test_a_highlight_carries_the_contract_fields() -> None:
    (highlight,) = build_highlights(_drama())
    assert isinstance(highlight, Highlight)
    assert highlight.highlight_id == "hl-1"
    assert highlight.score == round(160 * (1 + 0.3 * 2) + 15.0, 2)
    assert highlight.title == "King Bob was killed"
    assert highlight.start_year == 100
    assert highlight.end_year == 102
    assert highlight.start_rec == 90.0
    assert highlight.end_rec == 210.0
    assert (highlight.x, highlight.y) == (12, 10)
    assert highlight.event_seqs == [1, 2, 3]
    assert highlight.gods == ["ignis", "mortis"]


def test_the_title_comes_from_the_most_important_event() -> None:
    events = [
        make_event(1, importance=40, text="small"),
        make_event(2, importance=90, text="big"),
        make_event(3, importance=70, text="medium"),
    ]
    assert top_event(events).seq == 2
    assert build_highlights(events)[0].title == "big"


def test_a_title_tie_takes_the_earliest_event() -> None:
    events = [
        make_event(1, importance=70, text="first"),
        make_event(2, importance=70, text="second"),
    ]
    assert build_highlights(events)[0].title == "first"


def test_rec_time_is_padded_around_the_cluster() -> None:
    assert REC_PADDING_S == 10.0
    events = [
        make_event(1, rec_time=100.0),
        make_event(2, rec_time=140.5),
        make_event(3),
    ]
    assert rec_range(events) == (90.0, 150.5)


def test_rec_time_never_starts_below_zero() -> None:
    assert rec_range([make_event(1, rec_time=5.0)]) == (0.0, 15.0)


def test_no_rec_time_gives_no_range() -> None:
    assert rec_range([make_event(1)]) == (None, None)
    (highlight,) = build_highlights([make_event(1)])
    assert (highlight.start_rec, highlight.end_rec) == (None, None)


def test_the_place_falls_back_to_the_first_tile() -> None:
    top = make_event(2, importance=70)
    events = [make_event(1, importance=10, x=30, y=40), top]
    assert highlight_place(events, top) == (30, 40)
    assert highlight_place([top], top) == (None, None)


def test_unknown_years_report_zero() -> None:
    (highlight,) = build_highlights([make_event(1, year=0, game_time=0.0)])
    assert (highlight.start_year, highlight.end_year) == (0, 0)


def test_highlights_sort_by_score_then_first_seq() -> None:
    low = make_event(1, year=200, importance=30)
    high = make_event(2, year=100, importance=80)
    tie = make_event(3, year=300, importance=30)
    ranked = build_highlights([low, high, tie])
    assert [item.title for item in ranked] == ["king_killed 2", "king_killed 1", "king_killed 3"]
    assert [item.event_seqs for item in ranked] == [[2], [1], [3]]


def test_an_empty_log_has_no_highlights() -> None:
    assert build_highlights([]) == []


def test_the_output_is_deterministic_for_any_input_order() -> None:
    events = _drama()
    forward = [item.model_dump(mode="json") for item in build_highlights(events)]
    backward = [item.model_dump(mode="json") for item in build_highlights(reversed(events))]
    assert forward == backward
    assert [item.model_dump(mode="json") for item in build_highlights(events)] == forward


def test_bookkeeping_keeps_god_credit_without_inflating_rank() -> None:
    actions = [make_event(i, type="god_action", caused_by="seer") for i in range(1, 21)]
    destruction = make_event(21, type="kingdom_destroyed", year=200, importance=90)
    change = make_event(22, type="mana_changed", year=200, caused_by="seer")
    first, second = build_highlights([*actions, destruction, change])
    assert first.event_seqs == [21, 22]
    assert first.score == 117
    assert second.event_seqs == list(range(1, 21))
    assert second.score == 0
    assert second.gods == ["seer"]
