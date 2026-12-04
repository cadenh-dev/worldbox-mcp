"""Tests for `aigod.overlay.ticker.core`."""

from __future__ import annotations

from aigod.contracts.events import Event
from aigod.overlay.ticker.core import TickerState, trim_ticker_text


def _event(**overrides: object) -> Event:
    data: dict[str, object] = {
        "seq": 1,
        "type": "king_killed",
        "source": "game",
        "year": 142,
        "game_time": 10.0,
        "wall_time": "2026-12-03T19:40:00Z",
        "text": "King Bob was killed by Grug",
        "params": {},
        "caused_by": "ignis",
        "attribution": "heuristic",
        "importance": 70,
    }
    data.update(overrides)
    return Event.model_validate(data)


def test_importance_filter() -> None:
    state = TickerState()

    assert state.add(_event(seq=1, importance=49)) is False
    assert state.add(_event(seq=2, importance=50)) is True
    assert state.add(_event(seq=3, importance=90)) is True

    items = state.message().items
    assert [item.importance for item in items] == [90, 50]


def test_newest_first_order() -> None:
    state = TickerState()

    assert state.add(_event(seq=10, text="First")) is True
    assert state.add(_event(seq=30, text="Third")) is True
    assert state.add(_event(seq=20, text="Second")) is True

    items = state.message().items
    assert [item.text for item in items] == ["Third", "Second", "First"]


def test_eight_item_cap() -> None:
    state = TickerState()

    for seq in range(1, 13):
        assert state.add(_event(seq=seq, text=f"Event {seq}")) is True

    items = state.message().items
    assert len(items) == 8
    assert [item.text for item in items] == [f"Event {seq}" for seq in range(12, 4, -1)]


def test_duplicate_seq_dropped() -> None:
    state = TickerState()

    assert state.add(_event(seq=5, text="Original")) is True
    assert state.add(_event(seq=5, text="Duplicate")) is False

    items = state.message().items
    assert len(items) == 1
    assert items[0].text == "Original"


def test_text_trimming_word_boundary() -> None:
    long_text = (
        "King Aldric of the Northern Citadel forged an iron pact with the mountain clans "
        "before winter arrived in the valley"
    )
    trimmed = trim_ticker_text(long_text, max_length=90)

    assert len(trimmed) <= 90
    assert trimmed.endswith("…")
    assert trimmed == (
        "King Aldric of the Northern Citadel forged an iron pact with the mountain clans before…"
    )

    exact = "A" * 90
    assert trim_ticker_text(exact, max_length=90) == exact
    assert trim_ticker_text("A" * 100, max_length=90) == ("A" * 89) + "…"


def test_year_zero_preserved() -> None:
    state = TickerState()

    assert state.add(_event(seq=1, year=0)) is True

    item = state.message().items[0]
    assert item.year == 0


def test_god_id_rules() -> None:
    state = TickerState()

    assert state.add(_event(seq=1, caused_by="ignis")) is True
    assert state.add(_event(seq=2, caused_by="nature")) is True
    assert state.add(_event(seq=3, caused_by=None)) is True

    items = state.message().items
    assert [item.god_id for item in items] == [None, None, "ignis"]
