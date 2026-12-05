"""Tests for `aigod.studio.interviews.pick`."""

from __future__ import annotations

import random
from typing import Any

import pytest
from fakes.client import FakeBridgeClient
from fakes.fake_world import FakeWorld

from aigod.contracts.bridge import ActorDetail
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Event
from aigod.studio.interviews.pick import (
    EXCLUDED_EVENT_TYPES,
    QUERY_ACTORS_LIMIT,
    RECT_SIZE,
    IdlessUnit,
    pick_event,
    pick_unit,
)


def _event(**overrides: object) -> Event:
    data: dict[str, object] = {
        "seq": 1,
        "type": "king_killed",
        "source": "game",
        "year": 12,
        "game_time": 120.0,
        "wall_time": "2026-12-03T19:40:00Z",
        "x": 20,
        "y": 20,
        "text": "King Bob was killed",
        "params": {},
        "caused_by": None,
        "attribution": "none",
        "importance": 70,
    }
    data.update(overrides)
    return Event.model_validate(data)


def test_pick_event_by_seq_and_missing() -> None:
    events = [_event(seq=1, importance=10, x=None, y=None), _event(seq=2)]
    picked = pick_event(events, event_seq=1)
    assert picked.seq == 1

    with pytest.raises(HubError) as exc_info:
        pick_event(events, event_seq=999)
    assert exc_info.value.code == HubErrorCode.NOT_FOUND


def test_pick_event_newest_qualifying_in_last_50() -> None:
    events = [_event(seq=i, importance=39) for i in range(1, 55)]
    events.append(_event(seq=55, importance=80, x=None, y=20))
    events.append(_event(seq=56, importance=80, x=20, y=None))
    events.append(_event(seq=57, importance=60, x=15, y=25))
    for excluded in sorted(EXCLUDED_EVENT_TYPES):
        events.append(_event(seq=len(events) + 1, type=excluded, importance=90, x=10, y=10))

    picked = pick_event(events)
    assert picked.seq == 57


def test_pick_event_ignores_older_than_50() -> None:
    events = [_event(seq=1, importance=95, x=10, y=10)]
    events.extend(_event(seq=i, importance=10) for i in range(2, 53))

    with pytest.raises(HubError) as exc_info:
        pick_event(events)
    assert exc_info.value.code == HubErrorCode.NOT_FOUND
    assert "no recent event to ask about" in exc_info.value.message


@pytest.mark.asyncio
async def test_pick_unit_prefers_living_event_actors_and_skips_dead(
    bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    living = [actor for actor in fake_world.actors if actor.alive]
    dead = living[3]
    dead.alive = False
    candidates = [living[0], living[1], living[2]]
    event = _event(
        seq=42,
        actor_ids=[dead.id, 999999, candidates[0].id, candidates[1].id, candidates[2].id],
        x=1,
        y=1,
    )

    picked = await pick_unit(bridge, event)
    assert isinstance(picked, ActorDetail)
    expected = random.Random(42).choice(candidates)
    assert picked.id == expected.id


@pytest.mark.asyncio
async def test_pick_unit_fallback_rect_clamped_and_kingdom_preferred(
    fake_world: FakeWorld,
) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    class RecordingBridge:
        async def call(self, command: str, args: dict[str, Any]) -> dict[str, Any]:
            calls.append((command, args))
            if command == "query_actors":
                return {
                    "items": [
                        {
                            "name": "Wild Wolf",
                            "asset_id": "wolf",
                            "kingdom_id": None,
                            "x": 1,
                            "y": 2,
                        },
                        {"name": "Ada", "asset_id": "human", "kingdom_id": 1, "x": 2, "y": 3},
                        {"name": "Bram", "asset_id": "human", "kingdom_id": 2, "x": 4, "y": 5},
                    ]
                }
            raise AssertionError(f"unexpected bridge call: {command}")

    event = _event(seq=7, actor_ids=[], x=2, y=3)
    picked = await pick_unit(RecordingBridge(), event)

    assert isinstance(picked, IdlessUnit)
    assert picked.id is None
    assert picked.traits == []
    assert picked.kingdom_id in {1, 2}
    assert calls == [
        (
            "query_actors",
            {
                "in_rect": {"x": 0, "y": 0, "w": RECT_SIZE, "h": RECT_SIZE},
                "alive": True,
                "limit": QUERY_ACTORS_LIMIT,
            },
        )
    ]

    picked_again = await pick_unit(RecordingBridge(), event)
    assert picked_again == picked


@pytest.mark.asyncio
async def test_pick_unit_empty_area_raises_not_found(
    bridge: FakeBridgeClient, empty_world: FakeWorld
) -> None:
    del empty_world
    event = _event(seq=11, actor_ids=[], x=50, y=50)
    with pytest.raises(HubError) as exc_info:
        await pick_unit(bridge, event)
    assert exc_info.value.code == HubErrorCode.NOT_FOUND
    assert "nobody lives near there" in exc_info.value.message
