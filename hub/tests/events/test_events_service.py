"""Service wiring for the event bus and the chronicle poller."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from events_support import WALL, hub_config
from fakes.client import FakeBridgeClient
from fakes.fake_bridge import make_app

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Event, EventSource
from aigod.contracts.ports import EventBus
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode, JsonlReader
from aigod.core.testing import FixedClock
from aigod.events.poller import ChroniclePoller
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


def test_a_set_config_dir_without_importance_toml_raises(tmp_path) -> None:
    episode = Episode.create(tmp_path, "live", now=WALL)
    container = ServiceContainer()
    container.set("episode", episode)
    container.set("bridge_port", object())
    container.config_dir = tmp_path / "missing-config"
    container.config_dir.mkdir()
    with pytest.raises(HubError) as exc:
        provide(container, hub_config(tmp_path))
    assert exc.value.code == HubErrorCode.NOT_FOUND
    assert not container.contains("event_bus")
    assert container.task_factories == []


def test_config_dir_importance_is_loaded(tmp_path) -> None:
    """A config_dir file wins over the search path, including [power_categories]."""
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "importance.toml").write_text(
        "\n".join(
            [
                "[importance]",
                "king_killed = 70",
                "",
                "[attribution]",
                'disaster = ["city_destroyed"]',
                "",
                "[power_categories]",
                '"meteorite*" = "disaster"',
                "",
            ]
        ),
        encoding="utf-8",
    )
    episode = Episode.create(tmp_path, "live", now=WALL)
    container = ServiceContainer()
    container.set("episode", episode)
    container.set("bridge_port", object())
    container.config_dir = config_dir
    provide(container, hub_config(tmp_path))
    bus = container.get("event_bus")
    assert bus._importance.importance["king_killed"] == 70
    assert bus._importance.power_categories["meteorite*"] == "disaster"


async def test_a_clock_replaced_after_provide_stamps_new_events(tmp_path, fake_world) -> None:
    episode = Episode.create(tmp_path, "live", now=WALL)
    early = FixedClock(datetime(2026, 1, 1, tzinfo=UTC), rec=None)
    later = FixedClock(datetime(2026, 6, 1, tzinfo=UTC), rec=4.5)
    container = ServiceContainer()
    container.set("episode", episode)
    container.set("clock", early)
    client = FakeBridgeClient(make_app(fake_world))
    container.set("bridge_port", client)
    try:
        provide(container, hub_config(tmp_path))
        bus = container.get("event_bus")
        before = await bus.publish_hub("god_spoke", text="before recording")
        assert before.rec_time is None
        assert before.wall_time == early.now_wall()

        container.set("clock", later)
        after = await bus.publish_hub("god_spoke", text="while recording")
        assert after.rec_time == 4.5
        assert after.wall_time == later.now_wall()

        poller = container.task_factories[0].__self__
        assert isinstance(poller, ChroniclePoller)
        await poller.poll_once()
        game = [
            row
            for row in JsonlReader(episode.path / "events.jsonl", Event)
            if row.source == EventSource.game
        ]
        assert game
        assert all(row.rec_time == 4.5 for row in game)
        assert all(row.wall_time == later.now_wall() for row in game)
    finally:
        await client.aclose()
