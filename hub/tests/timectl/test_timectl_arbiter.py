"""Unit tests for the TimeArbiter: director detection, queue, rate limit."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from timectl_support import FULL_GODS, GODS_ONLY, WALL, container_with_clock

from aigod.contracts.config import TimectlConfig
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


def test_request_queue(tmp_path):
    arbiter, _ = _arbiter(tmp_path)
    first = arbiter.new_request(god_id="ignis", action="pause", speed_id=None, reason=None)
    second = arbiter.new_request(god_id="mira", action="set_speed", speed_id="x5", reason="faster")
    assert (first.request_id, second.request_id) == ("req-1", "req-2")
    assert arbiter.pending() == []
    arbiter.enqueue(first)
    arbiter.enqueue(second)
    assert [r.request_id for r in arbiter.pending()] == ["req-1", "req-2"]
    assert first.wall_time == datetime(2026, 12, 4, 12, 0, tzinfo=UTC)


def test_auto_apply_rate_limit_with_fixed_clock(tmp_path):
    arbiter, clock = _arbiter(tmp_path, auto_apply_every_s=30.0)
    assert arbiter.auto_apply_due() is True
    assert arbiter.retry_after_s() == 0.0

    arbiter.mark_auto_applied()
    assert arbiter.auto_apply_due() is False
    assert arbiter.retry_after_s() == pytest.approx(30.0)

    clock.advance(29.9)
    assert arbiter.auto_apply_due() is False
    assert arbiter.retry_after_s() == pytest.approx(0.1)

    clock.advance(0.2)  # 30.1 s elapsed
    assert arbiter.auto_apply_due() is True
    assert arbiter.retry_after_s() == 0.0
    assert arbiter.auto_apply_every_s == 30.0


def test_rate_limit_window_restarts_on_each_apply(tmp_path):
    arbiter, clock = _arbiter(tmp_path, auto_apply_every_s=10.0)
    arbiter.mark_auto_applied()
    clock.advance(10)
    assert arbiter.auto_apply_due() is True
    arbiter.mark_auto_applied()
    clock.advance(5)
    assert arbiter.auto_apply_due() is False
