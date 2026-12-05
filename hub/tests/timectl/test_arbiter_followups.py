"""x10 follow-ups for the h07 arbiter: a failed approval and silent expiry.

`resolve` dropped the request before it applied the change, so a bridge failure
lost it. `_prune_expired` dropped a stale request without a `time_changed`
event, so the dashboard never learned why it was gone.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from timectl_support import FULL_GODS, WALL, RecordingBus, container_with_clock

from aigod.contracts.config import TimectlConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.config import load_gods
from aigod.core.testing import FixedClock
from aigod.gods.registry import GodRegistry
from aigod.timectl.arbiter import REQUEST_TTL_S, TimeArbiter, TimeRequest

ENVIRON = {
    "H07_IGNIS_TOKEN": "t-ignis",
    "H07_MIRA_TOKEN": "t-mira",
    "H07_TERRA_TOKEN": "t-terra",
    "H07_BOSS_TOKEN": "t-boss",
    "H07_WATCHER_TOKEN": "t-watcher",
}


class TimeBridge:
    """`BridgePort` whose calls fail while `broken` is set."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.broken = False

    async def call(self, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        self.calls.append((name, dict(args or {})))
        if self.broken:
            raise HubError(HubErrorCode.GAME_REJECTED, "the game refused the time command")
        if name == "aigod_world_time":
            return {"year": 7, "game_time": 1.5}
        return {"ok": True}

    async def health(self) -> dict[str, Any]:
        return {}


def _arbiter(
    tmp_path: Path, bridge: TimeBridge, bus: RecordingBus
) -> tuple[TimeArbiter, FixedClock]:
    """An arbiter over `bridge` and `bus`, with a `FixedClock` it can advance."""
    path = tmp_path / "gods.toml"
    path.write_text(FULL_GODS, encoding="utf-8")
    registry = GodRegistry(load_gods(path), environ=ENVIRON)
    clock = FixedClock(WALL)
    container = container_with_clock(clock)
    container.set("bridge_port", bridge)
    container.set("event_bus", bus)
    return TimeArbiter(container, registry, TimectlConfig()), clock


def _pause(arbiter: TimeArbiter, god_id: str = "ignis") -> TimeRequest:
    return arbiter.new_request(god_id=god_id, action="pause", speed_id=None, reason="hold the line")


async def test_a_failed_approval_keeps_the_request_open(tmp_path: Path) -> None:
    bridge, bus = TimeBridge(), RecordingBus()
    arbiter, _clock = _arbiter(tmp_path, bridge, bus)
    request = _pause(arbiter)
    await arbiter.enqueue(request)
    bridge.broken = True

    with pytest.raises(HubError) as error:
        await arbiter.resolve(request.request_id, approve=True, by="boss")
    assert error.value.code == HubErrorCode.GAME_REJECTED
    assert arbiter.pending() == [request]

    bridge.broken = False
    await arbiter.resolve(request.request_id, approve=True, by="boss")
    assert arbiter.pending() == []
    assert ("pause", {}) in bridge.calls
    assert [event.params["state"] for event in bus.events] == ["requested", "approved"]


def _expired(bus: RecordingBus) -> list[Any]:
    return [event for event in bus.events if event.params["state"] == "expired"]


async def test_every_expired_request_publishes_one_event(tmp_path: Path) -> None:
    bridge, bus = TimeBridge(), RecordingBus()
    arbiter, clock = _arbiter(tmp_path, bridge, bus)
    ignis = _pause(arbiter)
    mira = arbiter.new_request(god_id="mira", action="set_speed", speed_id="x5", reason="faster")
    await arbiter.enqueue(ignis)
    await arbiter.enqueue(mira)
    clock.advance(REQUEST_TTL_S)
    assert arbiter.pending() == []

    terra = arbiter.new_request(god_id="terra", action="resume", speed_id=None, reason=None)
    await arbiter.enqueue(terra)

    expired = _expired(bus)
    assert [event.params["request_id"] for event in expired] == [
        ignis.request_id,
        mira.request_id,
    ]
    assert [event.params["requested_by"] for event in expired] == ["ignis", "mira"]
    assert [event.params["action"] for event in expired] == ["pause", "set_speed"]
    assert [event.params["speed_id"] for event in expired] == [None, "x5"]
    assert [event.params["reason"] for event in expired] == ["hold the line", "faster"]
    assert [event.caused_by for event in expired] == [None, None]
    assert [event.text for event in expired] == [
        "Time request expired: pause",
        "Time request expired: set_speed to x5",
    ]

    clock.advance(REQUEST_TTL_S)
    nike = arbiter.new_request(god_id="nike", action="pause", speed_id=None, reason=None)
    await arbiter.enqueue(nike)
    assert [event.params["requested_by"] for event in _expired(bus)] == [
        "ignis",
        "mira",
        "terra",
    ]

    # An expiry is published once: later async calls add nothing.
    clock.advance(1)
    await arbiter.resolve(nike.request_id, approve=False, by="boss")
    assert len(_expired(bus)) == 3
