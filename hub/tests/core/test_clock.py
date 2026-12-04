"""Clocks."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from aigod.contracts.ports import Clock
from aigod.contracts.ports import ServiceContainer as ServiceContainerPort
from aigod.core.clock import SystemClock
from aigod.core.container import ServiceContainer
from aigod.core.testing import FixedClock


def test_system_clock_recording_starts_at_none() -> None:
    clock = SystemClock()
    assert isinstance(clock, Clock)
    assert clock.now_wall().tzinfo is UTC
    assert clock.rec_time() is None
    clock.start_recording(datetime.now(UTC) - timedelta(seconds=2))
    assert clock.rec_time() is not None
    assert clock.rec_time() >= 1


def test_fixed_clock() -> None:
    wall = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
    clock = FixedClock(wall, rec=None)
    assert isinstance(clock, Clock)
    assert clock.now_wall() == wall
    assert clock.rec_time() is None
    clock.start_recording(wall - timedelta(seconds=4))
    assert clock.rec_time() == 4
    clock.advance(1.5)
    assert clock.rec_time() == 5.5


def test_container_is_the_port() -> None:
    container = ServiceContainer()
    assert isinstance(container, ServiceContainerPort)
    container.set("clock", "ok")
    assert container.get("clock") == "ok"
    assert container.contains("clock")
    assert not container.contains("missing")
