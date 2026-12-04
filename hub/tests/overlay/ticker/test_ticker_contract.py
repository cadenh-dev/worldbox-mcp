"""Contract compatibility tests for `TickerItem` and `TickerMessage`."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from aigod.contracts.overlay import OverlayMessage, TickerItem, TickerMessage


def test_ticker_legacy_without_optional_fields_validates() -> None:
    msg = OverlayMessage.model_validate(
        {
            "type": "ticker",
            "items": [{"text": "King Bob died", "importance": 70}],
        }
    )
    assert isinstance(msg.root, TickerMessage)
    item = msg.root.items[0]
    assert item.year is None
    assert item.god_id is None


def test_ticker_with_year_and_god_id_validates() -> None:
    item = TickerItem.model_validate(
        {
            "text": "King Bob died",
            "importance": 70,
            "year": 0,
            "god_id": "ignis",
        }
    )
    assert item.year == 0
    assert item.god_id == "ignis"


def test_ticker_negative_year_rejected() -> None:
    with pytest.raises(ValidationError):
        TickerItem.model_validate({"text": "King Bob died", "importance": 70, "year": -1})
