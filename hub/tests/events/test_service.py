"""Service wiring for the event bus and the chronicle poller."""

from __future__ import annotations

from datetime import UTC, datetime

from events.support import WALL, hub_config

from aigod.contracts.ports import EventBus
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode
from aigod.core.testing import FixedClock
from aigod.events.service import PRIORITY, provide


def test_provide_registers_the_bus_and_the_poller(tmp_path) -> None:
    episode = Episode.create(tmp_path, "live", now=WALL)
    container = ServiceContainer()
    container.set("episode", episode)
    container.set("clock", FixedClock(datetime(2026, 1, 1, tzinfo=UTC)))
    container.set("bridge_port", object())
    assert PRIORITY > 10
    provide(container, hub_config(tmp_path))
    assert isinstance(container.get("event_bus"), EventBus)
    assert len(container.task_factories) == 1
