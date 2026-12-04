"""Unit tests for the TimeArbiter: director detection, queue, rate limit."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from timectl_support import FULL_GODS, GODS_ONLY, WALL, container_with_clock

from aigod.contracts.config import TimectlConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.config import load_gods
from aigod.core.testing import FixedClock
from aigod.gods.registry import GodRegistry
from aigod.timectl.arbiter import TimeArbiter

ENVIRON = {
    "H07_IGNIS_TOKEN": "t-ignis",
    "H07_MIRA_TOKEN": "t-mira",
    "H07_TERRA_TOKEN": "t-terra",
    "H07_BOSS_TOKEN": "t-boss",
    "H07_WATCHER_TOKEN": "t-watcher",
}


def _registry(gods_toml: str, tmp_path: Path) -> GodRegistry:
    path = tmp_path / "gods.toml"
    path.write_text(gods_toml, encoding="utf-8")
    return GodRegistry(load_gods(path), environ=ENVIRON)


def _arbiter(
    tmp_path: Path, gods_toml: str = FULL_GODS, **overrides
) -> tuple[TimeArbiter, FixedClock]:
    clock = FixedClock(WALL)
    config = TimectlConfig(**overrides)
    return TimeArbiter(container_with_clock(clock), _registry(gods_toml, tmp_path), config), clock


def test_director_detection(tmp_path):
    arbiter, _ = _arbiter(tmp_path, FULL_GODS)
    assert arbiter.director_id() == "boss"
    arbiter._registry.disable("boss")
    assert arbiter.director_id() is None  # a disabled director does not count
    arbiter2, _ = _arbiter(tmp_path, GODS_ONLY)
    assert arbiter2.director_id() is None


async def test_request_queue(tmp_path):
    arbiter, _ = _arbiter(tmp_path)
    first = arbiter.new_request(god_id="ignis", action="pause", speed_id=None, reason=None)
    second = arbiter.new_request(god_id="mira", action="set_speed", speed_id="x5", reason="faster")
    assert first.request_id != second.request_id
    assert arbiter.pending() == []
    await arbiter.enqueue(first)
    await arbiter.enqueue(second)
    assert arbiter.pending() == [first, second]
    assert first.wall_time == datetime(2026, 12, 4, 12, 0, tzinfo=UTC)


def test_request_ids_differ_across_hub_restarts(tmp_path):
    first, _ = _arbiter(tmp_path)
    restarted, _ = _arbiter(tmp_path)

    assert _pause_request(first).request_id != _pause_request(restarted).request_id


def _pause_request(arbiter, god_id="ignis"):
    return arbiter.new_request(god_id=god_id, action="pause", speed_id=None, reason=None)


async def test_request_expires_at_five_minutes(tmp_path):
    arbiter, clock = _arbiter(tmp_path)
    request = _pause_request(arbiter)
    await arbiter.enqueue(request)
    clock.advance(299)
    assert arbiter.pending() == [request]

    clock.advance(1)
    with pytest.raises(HubError) as exc:
        await arbiter.resolve(request.request_id, approve=True, by="boss")
    assert exc.value.code == HubErrorCode.NOT_FOUND
    assert arbiter.pending() == []


async def test_full_queue_allows_replacements_and_prunes_before_admission(tmp_path):
    arbiter, clock = _arbiter(tmp_path)
    requests = [_pause_request(arbiter, f"god-{i}") for i in range(20)]
    for request in requests:
        await arbiter.enqueue(request)
    clock.advance(1)

    extra = _pause_request(arbiter, "new-god")
    with pytest.raises(HubError) as exc:
        await arbiter.enqueue(extra)
    assert exc.value.code == HubErrorCode.RATE_LIMITED
    assert arbiter.pending() == requests

    replacement = _pause_request(arbiter, "god-0")
    await arbiter.enqueue(replacement)
    assert arbiter.pending() == [*requests[1:], replacement]

    clock.advance(299)
    await arbiter.enqueue(extra)
    assert arbiter.pending() == [replacement, extra]
