"""Tests for o09 patron_religion on god_state and replay fixture."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from aigod.contracts.overlay import GodStateMessage, OverlayMessage, _PatronReligion
from aigod.overlay.state import build_god_state
from aigod.religion import service as religion_service
from aigod.religion.manager import ReligionRef


def _identity(god_id: str) -> SimpleNamespace:
    return SimpleNamespace(
        god_id=god_id,
        role="god",
        name=god_id.title(),
        color_hex="#E8572A" if god_id == "ignis" else "#44AAFF",
        config=SimpleNamespace(mana=SimpleNamespace(max=300)),
    )


class _StubRegistry:
    def __init__(self, identities: list[SimpleNamespace]) -> None:
        self._items = identities

    def identities(self) -> list[SimpleNamespace]:
        return list(self._items)

    def is_enabled(self, _god_id: str) -> bool:
        return True


class _StubLedger:
    async def balance(self, _god_id: str) -> int:
        return 100


@pytest.mark.asyncio
async def test_god_state_patron_religion_set_and_null(monkeypatch: pytest.MonkeyPatch) -> None:
    religions = {
        "ignis": ReligionRef(id=1, name="Solar Flame", color_hex="#FF6B2B"),
        "mira": None,
    }
    monkeypatch.setattr(religion_service, "current", lambda god_id: religions.get(god_id))

    registry = _StubRegistry([_identity("ignis"), _identity("mira")])
    msg = await build_god_state(registry, _StubLedger())
    assert isinstance(msg.root, GodStateMessage)
    by_id = {god.god_id: god for god in msg.root.gods}

    assert by_id["ignis"].patron_religion == _PatronReligion(
        id=1,
        name="Solar Flame",
        color_hex="#FF6B2B",
    )
    assert by_id["mira"].patron_religion is None


@pytest.mark.asyncio
async def test_god_state_patron_religion_change(monkeypatch: pytest.MonkeyPatch) -> None:
    religions: dict[str, ReligionRef | None] = {
        "ignis": ReligionRef(id=1, name="Solar Flame", color_hex="#FF6B2B"),
    }
    monkeypatch.setattr(religion_service, "current", lambda god_id: religions.get(god_id))
    registry = _StubRegistry([_identity("ignis")])
    ledger = _StubLedger()

    first = await build_god_state(registry, ledger)
    assert isinstance(first.root, GodStateMessage)
    assert first.root.gods[0].patron_religion == _PatronReligion(
        id=1,
        name="Solar Flame",
        color_hex="#FF6B2B",
    )

    religions["ignis"] = ReligionRef(id=2, name="Ashen Creed", color_hex="#9B5DE5")
    second = await build_god_state(registry, ledger)
    assert isinstance(second.root, GodStateMessage)
    assert second.root.gods[0].patron_religion == _PatronReligion(
        id=2,
        name="Ashen Creed",
        color_hex="#9B5DE5",
    )

    religions["ignis"] = None
    third = await build_god_state(registry, ledger)
    assert isinstance(third.root, GodStateMessage)
    assert third.root.gods[0].patron_religion is None


@pytest.mark.asyncio
async def test_god_state_religion_feature_off_returns_null(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(religion_service, "_manager", None)
    msg = await build_god_state(_StubRegistry([_identity("ignis")]), _StubLedger())
    assert isinstance(msg.root, GodStateMessage)
    assert msg.root.gods[0].patron_religion is None


@pytest.mark.asyncio
async def test_god_state_invalid_religion_color_falls_back_to_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        religion_service,
        "current",
        lambda _god_id: ReligionRef(id=7, name="Grey Order", color_hex="not-a-color"),
    )
    msg = await build_god_state(_StubRegistry([_identity("ignis")]), _StubLedger())
    assert isinstance(msg.root, GodStateMessage)
    assert msg.root.gods[0].patron_religion == _PatronReligion(
        id=7,
        name="Grey Order",
        color_hex=None,
    )


def test_old_god_state_payload_without_patron_religion_still_validates() -> None:
    payload = {
        "type": "god_state",
        "gods": [
            {
                "god_id": "ignis",
                "role": "god",
                "name": "Ignis",
                "color_hex": "#E8572A",
                "mana": 100,
                "mana_max": 300,
                "portrait_urls": {},
            }
        ],
    }
    parsed = OverlayMessage.model_validate(payload)
    assert isinstance(parsed.root, GodStateMessage)
    assert parsed.root.gods[0].patron_religion is None


def test_two_gods_fixture_includes_religion_change() -> None:
    fixture = Path(__file__).resolve().parents[1] / "fixtures" / "overlay" / "two_gods.jsonl"
    god_states = [
        json.loads(line)
        for line in fixture.read_text(encoding="utf-8").splitlines()
        if line.strip() and json.loads(line).get("type") == "god_state"
    ]
    assert len(god_states) >= 2
    for state in god_states:
        OverlayMessage.model_validate({"type": "god_state", "gods": state["gods"]})

    first_ignis = next(g for g in god_states[0]["gods"] if g["god_id"] == "ignis")
    second_ignis = next(g for g in god_states[1]["gods"] if g["god_id"] == "ignis")
    assert first_ignis["patron_religion"]["id"] != second_ignis["patron_religion"]["id"]
