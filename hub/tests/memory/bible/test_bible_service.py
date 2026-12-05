"""Tests for `aigod.memory.bible.service` and the history event logger."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path

import pytest
from bible_support import FakeBus, make_episode, make_event, make_hub_config

import aigod.memory.bible.store as store_mod
from aigod.contracts.config import HubConfig
from aigod.core.app import build_app, discover_service_modules
from aigod.core.container import ServiceContainer
from aigod.core.testing import write_test_importance
from aigod.memory.bible import BibleStore
from aigod.memory.bible.service import (
    MAX_LINES_PER_EPISODE,
    MIN_IMPORTANCE,
    PRIORITY,
    follow_important_events,
    provide,
    run_bible_history,
)

EPISODE_WALL = datetime(2026, 12, 4, 10, 0, 0, tzinfo=UTC)


def _episode(tmp_path: Path, slug: str = "bible-ep"):
    return make_episode(Path(make_hub_config(tmp_path).hub.episodes_dir), slug, EPISODE_WALL)


async def _run_logger(bus: FakeBus, store: BibleStore, episode, **kwargs) -> asyncio.Task:
    task = asyncio.create_task(follow_important_events(bus, store, episode, **kwargs))
    await asyncio.sleep(0.05)  # let the task subscribe before publishing
    return task


async def _stop(task: asyncio.Task) -> None:
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def _wait_for(predicate, timeout_s: float = 5.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout_s
    while asyncio.get_running_loop().time() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("condition not reached within timeout")


def _bullets(store: BibleStore) -> list[str]:
    return [line for line in store.read_section("history").split("\n") if line.startswith("- ")]


def test_bible_service_priority_and_discovery() -> None:
    from aigod.mcp_server import service as mcp_service
    from aigod.memory.journal import service as journal_service

    assert journal_service.PRIORITY < PRIORITY < mcp_service.PRIORITY
    assert PRIORITY == 27
    names = [mod.__name__ for mod in discover_service_modules()]
    assert "aigod.memory.bible.service" in names


def test_provide_sets_bible_store_and_task(tmp_path: Path) -> None:
    config = make_hub_config(tmp_path)
    container = ServiceContainer()
    provide(container, config)
    assert isinstance(container.get("bible_store"), BibleStore)
    assert len(container.task_factories) == 1


async def test_run_bible_history_without_event_bus_returns(tmp_path: Path) -> None:
    config = make_hub_config(tmp_path)
    container = ServiceContainer()
    container.set("episode", _episode(tmp_path))
    provide(container, config)
    await run_bible_history(container)  # no event_bus -> returns immediately


async def test_run_bible_history_logs_when_ports_exist(tmp_path: Path) -> None:
    config = make_hub_config(tmp_path)
    episode = _episode(tmp_path)
    container = ServiceContainer()
    container.set("episode", episode)
    provide(container, config)
    bus = FakeBus()
    container.set("event_bus", bus)

    task = asyncio.create_task(run_bible_history(container))
    await asyncio.sleep(0.05)
    await bus.publish(make_event(1, "kingdom_destroyed", "A kingdom fell", year=9, importance=90))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    store: BibleStore = container.get("bible_store")
    assert store.read_section("history") == (
        f"# History\n\n## Episode {episode.record.episode_id}\n\n- Y9: A kingdom fell\n"
    )


async def test_important_events_appended_once_with_single_episode_heading(tmp_path: Path) -> None:
    config = make_hub_config(tmp_path)
    episode = _episode(tmp_path)
    store = BibleStore(config.hub.data_dir)
    bus = FakeBus()

    task = await _run_logger(bus, store, episode)
    await bus.publish(make_event(1, "king_killed", "King slain", year=3, importance=70))  # below 80
    await bus.publish(make_event(2, "total_war_started", "Total war began", year=4, importance=80))
    await bus.publish(make_event(3, "kingdom_destroyed", "Kingdom fell", year=5, importance=95))
    await bus.publish(make_event(4, "god_spoke", "   ", year=6, importance=99))  # no text
    await asyncio.sleep(0.05)
    await _stop(task)

    content = store.read_section("history")
    assert content.count(f"## Episode {episode.record.episode_id}") == 1
    assert content == (
        f"# History\n\n## Episode {episode.record.episode_id}\n\n"
        "- Y4: Total war began\n"
        "- Y5: Kingdom fell\n"
    )
    assert MIN_IMPORTANCE == 80


async def test_seq_dedupe_after_restart(tmp_path: Path) -> None:
    config = make_hub_config(tmp_path)
    episode = _episode(tmp_path)
    store = BibleStore(config.hub.data_dir)

    bus1 = FakeBus()
    task = await _run_logger(bus1, store, episode)
    await bus1.publish(make_event(1, "king_killed", "King slain", year=3, importance=90))
    await bus1.publish(make_event(2, "city_destroyed", "City burned", year=4, importance=85))
    await asyncio.sleep(0.05)
    await _stop(task)

    # Simulate a restart: a fresh logger over the same store replays the same seqs.
    bus2 = FakeBus()
    task = await _run_logger(bus2, store, episode)
    await bus2.publish(make_event(1, "king_killed", "King slain", year=3, importance=90))
    await bus2.publish(make_event(2, "city_destroyed", "City burned", year=4, importance=85))
    await bus2.publish(make_event(3, "kingdom_destroyed", "Kingdom fell", year=6, importance=99))
    await asyncio.sleep(0.05)
    await _stop(task)

    content = store.read_section("history")
    assert content == (
        f"# History\n\n## Episode {episode.record.episode_id}\n\n"
        "- Y3: King slain\n"
        "- Y4: City burned\n"
        "- Y6: Kingdom fell\n"
    )


async def test_same_text_events_with_distinct_seqs_are_logged(tmp_path: Path) -> None:
    store = BibleStore(tmp_path / "data")
    bus = FakeBus()
    task = await _run_logger(bus, store, _episode(tmp_path))
    first = make_event(1, "king_killed", "King slain", importance=90)
    second = make_event(2, "king_killed", "King slain", importance=90)
    try:
        for event in (first, second, first):
            await bus.publish(event)
        await bus.publish(make_event(3, "city_destroyed", "City burned", importance=90))
        await _wait_for(lambda: "- Y10: City burned" in _bullets(store))
    finally:
        await _stop(task)

    assert _bullets(store) == ["- Y10: King slain", "- Y10: King slain", "- Y10: City burned"]


async def test_restart_consumes_each_existing_copy_once(tmp_path: Path) -> None:
    store = BibleStore(tmp_path / "data")
    episode = _episode(tmp_path)
    line = "- Y10: King slain"
    for _ in range(2):
        await store.append_history_line(episode.record.episode_id, line)

    bus = FakeBus()
    task = await _run_logger(bus, store, episode)
    try:
        for seq in (1, 1, 2, 3):
            await bus.publish(make_event(seq, "king_killed", "King slain", importance=90))
        await bus.publish(make_event(4, "city_destroyed", "City burned", importance=90))
        await _wait_for(lambda: "- Y10: City burned" in _bullets(store))
    finally:
        await _stop(task)

    assert _bullets(store) == [line, line, line, "- Y10: City burned"]


async def test_oversized_event_is_truncated_and_logger_continues(tmp_path: Path) -> None:
    store = BibleStore(tmp_path / "data")
    bus = FakeBus()
    task = await _run_logger(bus, store, _episode(tmp_path))
    try:
        long_text = "#\n\t" + "x" * 1497
        await bus.publish(make_event(1, "king_killed", long_text, importance=90))
        await bus.publish(make_event(2, "city_destroyed", "City burned", importance=90))
        await _wait_for(lambda: task.done() or len(_bullets(store)) == 2)
    finally:
        await _stop(task)

    assert _bullets(store) == ["- Y10: \\# " + "x" * 996 + "…", "- Y10: City burned"]


async def test_cancelling_history_closes_subscription(tmp_path: Path) -> None:
    store = BibleStore(tmp_path / "data")
    bus = FakeBus()
    task = await _run_logger(bus, store, _episode(tmp_path))
    assert bus.subscriber_count == 1
    await _stop(task)
    assert bus.subscriber_count == 0


async def test_restart_line_cap_excludes_accepted_proposals(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    store = BibleStore(tmp_path / "data")
    episode = _episode(tmp_path)
    await store.append_history_line(episode.record.episode_id, "- Y4: City founded")
    await store.append_line("history", "- Local lore _(ignis, year 4)_")

    bus = FakeBus()
    task = await _run_logger(bus, store, episode, max_lines_per_episode=2)
    try:
        for seq, body in enumerate(("City founded", "City burned", "King slain"), start=1):
            await bus.publish(make_event(seq, "world_log", body, year=seq + 3, importance=90))
        await _wait_for(lambda: any("line cap" in record.message for record in caplog.records))
    finally:
        await _stop(task)

    assert _bullets(store) == [
        "- Y4: City founded",
        "- Local lore _(ignis, year 4)_",
        "- Y5: City burned",
    ]


async def test_line_cap_per_episode_stops_logging(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    config = make_hub_config(tmp_path)
    episode = _episode(tmp_path)
    store = BibleStore(config.hub.data_dir)
    bus = FakeBus()

    task = await _run_logger(bus, store, episode, max_lines_per_episode=3)
    for seq in range(1, 7):
        await bus.publish(
            make_event(seq, "king_killed", f"King {seq} slain", year=seq, importance=90)
        )
    await asyncio.sleep(0.1)
    await _stop(task)

    content = store.read_section("history")
    bullets = [line for line in content.split("\n") if line.startswith("- ")]
    assert len(bullets) == 3
    assert "- Y3: King 3 slain" in bullets
    assert "- Y4: King 4 slain" not in bullets
    assert any("line cap" in record.message for record in caplog.records)


async def test_default_cap_is_200_lines(tmp_path: Path) -> None:
    config = make_hub_config(tmp_path)
    episode = _episode(tmp_path)
    store = BibleStore(config.hub.data_dir)
    bus = FakeBus()

    task = await _run_logger(bus, store, episode)
    for seq in range(1, MAX_LINES_PER_EPISODE + 6):
        await bus.publish(
            make_event(
                seq,
                "king_killed",
                f"King {seq}",
                year=seq % 100,
                importance=90,
                wall_time=datetime(2026, 12, 1, tzinfo=UTC),
            )
        )
    await _wait_for(lambda: len(_bullets(store)) >= MAX_LINES_PER_EPISODE)
    await asyncio.sleep(0.1)
    await _stop(task)

    assert MAX_LINES_PER_EPISODE == 200
    assert len(_bullets(store)) == 200


async def test_section_full_stops_and_logs_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    config = make_hub_config(tmp_path)
    episode = _episode(tmp_path)
    store = BibleStore(config.hub.data_dir)
    monkeypatch.setattr(store_mod, "SECTION_CAP", 80)
    bus = FakeBus()

    import logging

    with caplog.at_level(logging.WARNING, logger="aigod.memory.bible.service"):
        task = await _run_logger(bus, store, episode)
        for seq in range(1, 5):
            await bus.publish(
                make_event(seq, "king_killed", f"King {seq} was slain", year=seq, importance=90)
            )
        await asyncio.sleep(0.1)
        await _stop(task)

    content = store.read_section("history")
    bullets = [line for line in content.split("\n") if line.startswith("- ")]
    assert len(bullets) == 1  # the second append exceeded the cap and stopped the logger
    warnings = [r for r in caplog.records if "section full" in r.message]
    assert len(warnings) == 1


async def test_text_is_cleaned_in_history_lines(tmp_path: Path) -> None:
    config = make_hub_config(tmp_path)
    episode = _episode(tmp_path)
    store = BibleStore(config.hub.data_dir)
    bus = FakeBus()

    task = await _run_logger(bus, store, episode)
    await bus.publish(
        make_event(1, "king_killed", "  King\nBob\twas   slain  ", year=8, importance=90)
    )
    await asyncio.sleep(0.05)
    await _stop(task)

    assert "- Y8: King Bob was slain\n" in store.read_section("history")


async def test_bible_service_in_full_app_lifespan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    (cfg_dir / "gods.toml").write_text(
        '[[god]]\nid = "ignis"\nrole = "god"\ntoken_env = "C06_APP_IGNIS"\npersona = "p"\n',
        encoding="utf-8",
    )
    write_test_importance(cfg_dir)
    monkeypatch.setenv("C06_APP_IGNIS", "tok-app-ignis")
    monkeypatch.setenv("AIGOD_DASHBOARD_TOKEN", "tok-dash")

    config = make_hub_config(tmp_path)
    app = build_app(config, episode_slug="bible-app-ep", config_dir=cfg_dir)
    async with app.http.router.lifespan_context(app.http):
        bus = app.container.get("event_bus")
        await bus.publish(
            make_event(1, "kingdom_destroyed", "A kingdom fell", year=12, importance=99)
        )
        await asyncio.sleep(0.2)

    store: BibleStore = app.container.get("bible_store")
    content = store.read_section("history")
    assert "## Episode " in content
    assert "- Y12: A kingdom fell" in content


def test_hub_config_dataclass_used(tmp_path: Path) -> None:
    config: HubConfig = make_hub_config(tmp_path)
    assert Path(config.hub.data_dir).name == "data"
