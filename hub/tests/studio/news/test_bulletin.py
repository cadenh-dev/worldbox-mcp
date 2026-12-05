"""Tests for `aigod.studio.news.bulletin`."""

from __future__ import annotations

import logging

import pytest

from aigod.contracts.events import Event
from aigod.studio.news.bulletin import (
    EXCLUDED_EVENT_TYPES,
    MAX_LINE_CHARS,
    TemplateNewsWriter,
    build_bulletin_lines,
    pick_headlines,
)


def _event(**overrides: object) -> Event:
    data: dict[str, object] = {
        "seq": 1,
        "type": "king_killed",
        "source": "game",
        "year": 10,
        "game_time": 100.0,
        "wall_time": "2026-12-03T19:40:00Z",
        "text": "King Bob of Aletalda was killed",
        "params": {},
        "caused_by": "ignis",
        "attribution": "heuristic",
        "importance": 70,
    }
    data.update(overrides)
    return Event.model_validate(data)


def test_pick_headlines_filters_importance_and_excluded_types() -> None:
    events = [
        _event(seq=1, importance=49, text="Too minor"),
        _event(seq=2, importance=50, text="Boundary importance"),
        *[
            _event(seq=10 + i, type=excluded, importance=90, text=f"Excluded {excluded}")
            for i, excluded in enumerate(sorted(EXCLUDED_EVENT_TYPES))
        ],
    ]
    picked = pick_headlines(events)
    assert [e.seq for e in picked] == [2]


def test_pick_headlines_orders_by_importance_then_seq_and_dedupes() -> None:
    events = [
        _event(seq=1, type="king_killed", kingdom_ids=[1], importance=70, text="Older k1"),
        _event(seq=2, type="king_killed", kingdom_ids=[1], importance=70, text="Newer k1"),
        _event(seq=3, type="king_killed", kingdom_ids=[2], importance=70, text="Kingdom 2"),
        _event(seq=4, type="age_changed", kingdom_ids=[], importance=90, text="Age of Hope"),
        _event(seq=5, type="city_destroyed", kingdom_ids=[], importance=80, text="City fell"),
        _event(seq=6, type="kingdom_new", kingdom_ids=[3], importance=60, text="Fourth item"),
    ]
    picked = pick_headlines(events)
    assert [e.seq for e in picked] == [4, 5, 3]
    assert len(picked) == 3

    all_deduped = pick_headlines(events, max=10)
    assert [e.seq for e in all_deduped] == [4, 5, 3, 2, 6]


def test_template_news_writer_exact_lines_and_empty() -> None:
    writer = TemplateNewsWriter()
    assert writer.write(10, []) == []

    headlines = [
        _event(seq=1, text="  King Bob   fell in battle  "),
        _event(seq=2, text="The Age of Chaos began."),
    ]
    lines = writer.write(10, headlines)
    assert lines == [
        "This is WorldBox Nightly News for year 10.",
        "King Bob fell in battle.",
        "The Age of Chaos began.",
        "Back to you, gods.",
    ]


def test_bulletin_lines_respect_280_char_bound() -> None:
    long_text = " ".join(["calamity"] * 60)
    headlines = [_event(seq=1, text=long_text)]
    lines = build_bulletin_lines(20, headlines)
    assert len(lines) == 3
    assert all(1 <= len(line) <= MAX_LINE_CHARS for line in lines)
    assert lines[1].endswith("….")

    class OverlongWriter:
        def write(self, year: int, headlines: list[Event]) -> list[str]:
            return ["word " * 100]

    custom = build_bulletin_lines(20, headlines, writer=OverlongWriter())
    assert len(custom) == 1
    assert len(custom[0]) <= MAX_LINE_CHARS


def test_build_bulletin_lines_falls_back_on_raising_or_empty_writer(
    caplog: pytest.LogCaptureFixture,
) -> None:
    headlines = [_event(seq=1, text="A dragon appeared")]
    expected = TemplateNewsWriter().write(30, headlines)

    class RaisingWriter:
        def write(self, year: int, headlines: list[Event]) -> list[str]:
            raise RuntimeError("boom")

    class EmptyWriter:
        def write(self, year: int, headlines: list[Event]) -> list[str]:
            return ["   ", ""]

    with caplog.at_level(logging.WARNING):
        assert build_bulletin_lines(30, headlines, writer=RaisingWriter()) == expected
        assert build_bulletin_lines(30, headlines, writer=EmptyWriter()) == expected
