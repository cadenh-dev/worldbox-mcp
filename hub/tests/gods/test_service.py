"""`gods/service.py` provides `god_registry` through the h01 service shape."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import pytest

from aigod.contracts.config import HubConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Attribution, Event, EventSource
from aigod.core.container import ServiceContainer
from aigod.gods import service
from aigod.gods.registry import GodRegistry
from aigod.gods.service import PRIORITY, provide

_GODS = """
[[god]]
id = "ignis"
role = "god"
token_env = "AIGOD_TOKEN_IGNIS"
persona = "persona"
patron_kingdom = "auto"
mana = { start = 10, max = 20, regen_per_year = 1 }
"""


def hub_config(tmp_path: Path) -> HubConfig:
    return HubConfig.model_validate(
        {
            "hub": {
                "host": "127.0.0.1",
                "port": 8730,
                "episodes_dir": str(tmp_path / "episodes"),
                "data_dir": str(tmp_path / "data"),
            },
            "bridge": {"url": "http://127.0.0.1:8723", "token_env": "WORLDBOX_MCP_TOKEN"},
            "game": {"dir": str(tmp_path / "game"), "stats_db": str(tmp_path / "stats.s3db")},
            "events": {"poll_interval_s": 1.0},
            "snapshots": {"every_years": 25, "keep": 12, "pre_destructive": True},
            "obs": {"enabled": False, "url": "ws://127.0.0.1:4455", "password_env": "OBS_PASSWORD"},
            "tts": {"engine": "kokoro", "live_playback": False},
            "images": {"backend": "local_file"},
        }
    )


def test_priority_is_an_int() -> None:
    assert isinstance(PRIORITY, int)


def test_provide_loads_gods_toml(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "gods.toml").write_text(_GODS, encoding="utf-8")
    monkeypatch.setenv("AIGOD_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("AIGOD_TOKEN_IGNIS", "service-token")
    monkeypatch.delenv("AIGOD_DASHBOARD_TOKEN", raising=False)

    container = ServiceContainer()
    provide(container, hub_config(tmp_path))

    registry = container.get("god_registry")
    assert isinstance(registry, GodRegistry)
    identity = registry.by_token("service-token")
    assert identity is not None
    assert identity.god_id == "ignis"
    assert "service-token" not in repr(registry)


def write_gods(directory: Path, text: str = _GODS) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "gods.toml").write_text(text, encoding="utf-8")
    return directory


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("AIGOD_CONFIG_DIR", "AIGOD_DASHBOARD_TOKEN", "AIGOD_TOKEN_IGNIS"):
        monkeypatch.delenv(name, raising=False)


def test_container_config_dir_wins_over_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    chosen = write_gods(tmp_path / "chosen")
    monkeypatch.setenv("AIGOD_CONFIG_DIR", str(tmp_path / "does-not-exist"))
    monkeypatch.setenv("AIGOD_TOKEN_IGNIS", "cli-token")
    monkeypatch.chdir(tmp_path)

    container = ServiceContainer()
    container.config_dir = chosen  # type: ignore[attr-defined]
    provide(container, hub_config(tmp_path))

    identity = container.get("god_registry").by_token("cli-token")
    assert identity is not None
    assert identity.god_id == "ignis"


def test_container_config_dir_is_not_searched_for_gods_elsewhere(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_gods(tmp_path / "from-env")
    empty = tmp_path / "chosen"
    empty.mkdir()
    monkeypatch.setenv("AIGOD_CONFIG_DIR", str(tmp_path / "from-env"))

    container = ServiceContainer()
    container.config_dir = empty  # type: ignore[attr-defined]
    with pytest.raises(HubError) as excinfo:
        provide(container, hub_config(tmp_path))
    assert excinfo.value.code == HubErrorCode.NOT_FOUND


def test_config_dir_none_falls_back_to_the_search(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AIGOD_CONFIG_DIR", str(write_gods(tmp_path / "env-config")))
    monkeypatch.setenv("AIGOD_TOKEN_IGNIS", "env-token")

    container = ServiceContainer()
    container.config_dir = None  # type: ignore[attr-defined]
    provide(container, hub_config(tmp_path))
    assert container.get("god_registry").by_token("env-token") is not None


def test_cwd_config_is_found_when_nothing_else_is_set(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_gods(tmp_path / "config")
    monkeypatch.chdir(tmp_path)
    container = ServiceContainer()
    provide(container, hub_config(tmp_path))
    assert len(container.get("god_registry")) == 1


def test_missing_config_directory_stops_startup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AIGOD_CONFIG_DIR", str(tmp_path / "nope"))
    container = ServiceContainer()
    with pytest.raises(HubError) as excinfo:
        provide(container, hub_config(tmp_path))
    assert excinfo.value.code == HubErrorCode.NOT_FOUND
    assert not container.contains("god_registry")


def test_no_config_directory_anywhere_stops_startup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    here = tmp_path / "a" / "b"
    here.mkdir(parents=True)
    monkeypatch.chdir(here)
    with pytest.raises(HubError) as excinfo:
        provide(ServiceContainer(), hub_config(tmp_path))
    assert excinfo.value.code == HubErrorCode.NOT_FOUND


def test_missing_gods_file_stops_startup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    monkeypatch.setenv("AIGOD_CONFIG_DIR", str(config_dir))
    container = ServiceContainer()
    with pytest.raises(HubError) as excinfo:
        provide(container, hub_config(tmp_path))
    assert excinfo.value.code == HubErrorCode.NOT_FOUND
    assert "gods.toml" in excinfo.value.message
    assert not container.contains("god_registry")
    assert container.task_factories == []


@pytest.mark.parametrize(
    "text",
    [
        "this is = not [valid toml",
        "",
        '[[god]]\nid = "ignis"\nrole = "wizard"\ntoken_env = "T"\npersona = "p"\n',
        '[[god]]\nid = "ignis"\nrole = "observer"\ntoken_env = "T"\npersona = "p"\n'
        '[[god]]\nid = "ignis"\nrole = "observer"\ntoken_env = "T"\npersona = "p"\n',
    ],
    ids=["bad-toml", "empty-file", "bad-role", "duplicate-id"],
)
def test_invalid_gods_file_stops_startup(tmp_path: Path, text: str) -> None:
    container = ServiceContainer()
    container.config_dir = write_gods(tmp_path / "config", text)  # type: ignore[attr-defined]
    with pytest.raises(HubError) as excinfo:
        provide(container, hub_config(tmp_path))
    assert excinfo.value.code == HubErrorCode.BAD_ARGS
    assert not container.contains("god_registry")


def test_registry_errors_stop_startup_without_leaking_tokens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="aigod.gods")
    text = _GODS + (
        '\n[[god]]\nid = "mira"\nrole = "observer"\ntoken_env = "AIGOD_TOKEN_MIRA"\npersona = "p"\n'
    )
    monkeypatch.setenv("AIGOD_TOKEN_IGNIS", "collide-token-value")
    monkeypatch.setenv("AIGOD_TOKEN_MIRA", "collide-token-value")
    container = ServiceContainer()
    container.config_dir = write_gods(tmp_path / "config", text)  # type: ignore[attr-defined]
    with pytest.raises(HubError) as excinfo:
        provide(container, hub_config(tmp_path))
    assert excinfo.value.code == HubErrorCode.BAD_ARGS
    assert "collide-token-value" not in f"{excinfo.value!r} {excinfo.value} {caplog.text}"


def test_provide_registers_one_background_task(tmp_path: Path) -> None:
    container = ServiceContainer()
    container.config_dir = write_gods(tmp_path / "config")  # type: ignore[attr-defined]
    provide(container, hub_config(tmp_path))
    assert len(container.task_factories) == 1


# Patron resolution task.


def run_task(container: ServiceContainer) -> asyncio.Task[None]:
    (factory,) = container.task_factories
    return asyncio.create_task(factory())  # type: ignore[arg-type]


def make_container(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, gods: str = _GODS):
    monkeypatch.setenv("AIGOD_TOKEN_IGNIS", "task-token")
    container = ServiceContainer()
    container.config_dir = write_gods(tmp_path / "config", gods)  # type: ignore[attr-defined]
    provide(container, hub_config(tmp_path))
    return container, container.get("god_registry")


@pytest.fixture
def fast_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service, "INITIAL_BACKOFF_S", 0.01)
    monkeypatch.setattr(service, "MAX_BACKOFF_S", 0.02)


async def until(predicate: Callable[[], bool], within_s: float = 5.0) -> None:
    deadline = asyncio.get_running_loop().time() + within_s
    while not predicate():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("condition not reached in time")
        await asyncio.sleep(0.005)


class FlakyBridge:
    """Fails with the given errors, then answers from `items`."""

    def __init__(self, failures: list[Exception], items: list[dict[str, Any]]) -> None:
        self.failures = list(failures)
        self.items = items
        self.calls = 0

    async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        self.calls += 1
        if self.failures:
            raise self.failures.pop(0)
        return {"items": self.items}

    async def health(self) -> dict[str, Any]:
        return {}


class FakeBus:
    """The CONTRACTS 7 EventBus: `publish`, and `subscribe(filter)` as an async generator."""

    def __init__(self) -> None:
        self.queues: list[asyncio.Queue[Event]] = []
        self.subscribed = 0
        self.closed = 0

    async def publish(self, event: Event) -> None:
        for queue in self.queues:
            queue.put_nowait(event)

    def subscribe(self, filter: Callable[[Event], bool] | None = None) -> AsyncIterator[Event]:
        return self._follow(filter)

    async def _follow(self, filter: Callable[[Event], bool] | None) -> AsyncIterator[Event]:
        queue: asyncio.Queue[Event] = asyncio.Queue()
        self.queues.append(queue)
        self.subscribed += 1
        try:
            while True:
                event = await queue.get()
                if filter is None or filter(event):
                    yield event
        finally:
            self.queues.remove(queue)
            self.closed += 1


_seq = 0


def make_event(event_type: str) -> Event:
    global _seq
    _seq += 1
    return Event(
        seq=_seq,
        type=event_type,
        source=EventSource.game,
        year=1,
        game_time=1.0,
        wall_time="2026-12-03T19:40:00Z",  # type: ignore[arg-type]
        text=event_type,
        params={},
        attribution=Attribution.none,
        importance=30,
    )


async def test_patrons_resolve_with_the_fake_bridge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bridge
) -> None:
    container, registry = make_container(tmp_path, monkeypatch)
    container.set("bridge_port", bridge)
    result = await bridge.call("list_kingdoms", {})
    largest = max(result["items"], key=lambda row: row["units_count"])["id"]

    task = run_task(container)
    await asyncio.wait_for(task, 5)  # no event_bus: resolves once, then ends

    assert registry.get("ignis").patron_kingdom_id == largest


async def test_task_waits_for_the_bridge_and_logs_each_kind_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    fast_backoff: None,
) -> None:
    container, registry = make_container(tmp_path, monkeypatch)
    down = HubError(HubErrorCode.BRIDGE_UNAVAILABLE, "bridge is down")
    rejected = HubError(HubErrorCode.GAME_REJECTED, "no world yet")
    flaky = FlakyBridge([down, down, down, rejected, rejected], [{"id": 3, "units_count": 10}])
    container.set("bridge_port", flaky)

    with caplog.at_level(logging.WARNING, logger="aigod.gods"):
        await asyncio.wait_for(run_task(container), 5)

    assert flaky.calls == 6
    assert registry.get("ignis").patron_kingdom_id == 3
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 2  # one per failure kind, not per attempt
    assert "BRIDGE_UNAVAILABLE" in warnings[0]
    assert "GAME_REJECTED" in warnings[1]
    assert "task-token" not in caplog.text


async def test_backoff_doubles_from_one_second_and_caps_at_thirty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    container, _registry = make_container(tmp_path, monkeypatch)
    down = HubError(HubErrorCode.BRIDGE_UNAVAILABLE, "down")
    container.set("bridge_port", FlakyBridge([down] * 8, [{"id": 1, "units_count": 1}]))
    delays: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        delays.append(seconds)
        await asyncio.sleep(0)

    monkeypatch.setattr(service, "_sleep", fake_sleep)
    await asyncio.wait_for(run_task(container), 5)
    assert delays == [1.0, 2.0, 4.0, 8.0, 16.0, 30.0, 30.0, 30.0]


async def test_backoff_resets_after_a_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    container, registry = make_container(tmp_path, monkeypatch)
    down = HubError(HubErrorCode.BRIDGE_UNAVAILABLE, "down")
    bridge = FlakyBridge([down, down], [{"id": 1, "units_count": 1}])
    container.set("bridge_port", bridge)
    bus = FakeBus()
    container.set("event_bus", bus)
    delays: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        delays.append(seconds)
        await asyncio.sleep(0)

    monkeypatch.setattr(service, "_sleep", fake_sleep)
    task = run_task(container)
    try:
        await until(lambda: registry.get("ignis").patron_kingdom_id == 1)
        bridge.failures = [down]
        await bus.publish(make_event("world_loaded"))
        await until(lambda: bridge.calls == 5)
        await until(lambda: len(delays) == 3)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert delays == [1.0, 2.0, 1.0]


async def test_task_reruns_after_world_loaded_events(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    container, registry = make_container(tmp_path, monkeypatch)
    bridge = FlakyBridge([], [{"id": 1, "units_count": 10}, {"id": 2, "units_count": 5}])
    bus = FakeBus()
    container.set("bridge_port", bridge)
    container.set("event_bus", bus)

    task = run_task(container)
    try:
        await until(lambda: registry.get("ignis").patron_kingdom_id == 1)
        assert bridge.calls == 1
        assert not task.done()  # with a bus the task keeps following

        await bus.publish(make_event("city_new"))  # not a world load
        await asyncio.sleep(0.05)
        assert bridge.calls == 1

        bridge.items = [{"id": 6, "units_count": 1}, {"id": 8, "units_count": 40}]
        await bus.publish(make_event("world_loaded"))
        await until(lambda: registry.get("ignis").patron_kingdom_id == 8)
        assert bridge.calls == 2

        bridge.items = [{"id": 9, "units_count": 3}]
        await bus.publish(make_event("world_loaded"))
        await until(lambda: registry.get("ignis").patron_kingdom_id == 9)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_only_the_world_loaded_event_type_counts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    container, registry = make_container(tmp_path, monkeypatch)
    bridge = FlakyBridge([], [{"id": 1, "units_count": 10}])
    bus = FakeBus()
    container.set("bridge_port", bridge)
    container.set("event_bus", bus)
    task = run_task(container)
    try:
        await until(lambda: registry.get("ignis").patron_kingdom_id == 1)
        # The raw bridge id is not a hub event type, in `type` or in `params`.
        raw = make_event("aigod_world_loaded")
        raw.params["asset_id"] = "aigod_world_loaded"
        tagged = make_event("city_new")
        tagged.params["asset_id"] = "aigod_world_loaded"
        await bus.publish(raw)
        await bus.publish(tagged)
        await asyncio.sleep(0.05)
        assert bridge.calls == 1
        await bus.publish(make_event("world_loaded"))
        await until(lambda: bridge.calls == 2)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_cancellation_is_clean_and_closes_the_subscription(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    container, registry = make_container(tmp_path, monkeypatch)
    bus = FakeBus()
    container.set("bridge_port", FlakyBridge([], [{"id": 1, "units_count": 1}]))
    container.set("event_bus", bus)

    task = run_task(container)
    await until(lambda: registry.get("ignis").patron_kingdom_id == 1)
    await until(lambda: bus.subscribed == 1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert bus.closed == 1
    assert bus.queues == []


async def test_cancellation_while_the_bridge_is_down(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    container, _registry = make_container(tmp_path, monkeypatch)
    down = HubError(HubErrorCode.BRIDGE_UNAVAILABLE, "down")
    container.set("bridge_port", FlakyBridge([down] * 1000, []))
    bus = FakeBus()
    container.set("event_bus", bus)

    task = run_task(container)
    await until(lambda: bus.subscribed == 1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert bus.closed == 1


async def test_a_failing_event_bus_does_not_stop_the_first_resolution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    class BrokenBus:
        async def publish(self, event: Event) -> None:
            return None

        def subscribe(self, filter: Callable[[Event], bool] | None = None) -> AsyncIterator[Event]:
            raise RuntimeError("bus is broken")

    container, registry = make_container(tmp_path, monkeypatch)
    container.set("bridge_port", FlakyBridge([], [{"id": 5, "units_count": 1}]))
    container.set("event_bus", BrokenBus())
    task = run_task(container)
    try:
        await until(lambda: registry.get("ignis").patron_kingdom_id == 5)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert "bus failed" in caplog.text


async def test_task_without_a_bridge_port_ends_with_a_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    container, registry = make_container(tmp_path, monkeypatch)
    with caplog.at_level(logging.ERROR, logger="aigod.gods"):
        await asyncio.wait_for(run_task(container), 5)
    assert "bridge_port" in caplog.text
    assert registry.get("ignis").patron_kingdom_id is None


# A world_loaded event can arrive before the world is playable.


@pytest.fixture
def short_world_wait(monkeypatch: pytest.MonkeyPatch, fast_backoff: None) -> None:
    monkeypatch.setattr(service, "WORLD_LOAD_WAIT_S", 0.3)


async def start_with_world(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bridge: FlakyBridge
) -> tuple[asyncio.Task[None], GodRegistry, FakeBus]:
    """Run the task until the first world's patron (kingdom 1) is set."""
    container, registry = make_container(tmp_path, monkeypatch)
    bus = FakeBus()
    container.set("bridge_port", bridge)
    container.set("event_bus", bus)
    task = run_task(container)
    await until(lambda: registry.get("ignis").patron_kingdom_id == 1)
    await until(lambda: bus.subscribed == 1)
    return task, registry, bus


async def stop(task: asyncio.Task[None]) -> None:
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


async def test_empty_kingdom_list_after_a_load_is_retried_until_the_world_is_playable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, short_world_wait: None
) -> None:
    bridge = FlakyBridge([], [{"id": 1, "units_count": 10}])
    task, registry, bus = await start_with_world(tmp_path, monkeypatch, bridge)
    try:
        bridge.items = []  # the new world is not playable yet
        calls = bridge.calls
        await bus.publish(make_event("world_loaded"))
        await until(lambda: bridge.calls >= calls + 3)
        assert registry.get("ignis").patron_kingdom_id == 1  # not touched while waiting

        bridge.items = [{"id": 4, "units_count": 2}, {"id": 5, "units_count": 9}]
        await until(lambda: registry.get("ignis").patron_kingdom_id == 5)
    finally:
        await stop(task)


async def test_game_rejected_after_a_load_is_retried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, short_world_wait: None
) -> None:
    bridge = FlakyBridge([], [{"id": 1, "units_count": 10}])
    task, registry, bus = await start_with_world(tmp_path, monkeypatch, bridge)
    try:
        rejected = HubError(HubErrorCode.GAME_REJECTED, "world is still loading")
        bridge.failures = [rejected] * 3
        bridge.items = [{"id": 8, "units_count": 3}]
        await bus.publish(make_event("world_loaded"))
        await until(lambda: registry.get("ignis").patron_kingdom_id == 8)
    finally:
        await stop(task)


async def test_world_that_never_becomes_playable_keeps_none_and_warns_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    short_world_wait: None,
    caplog: pytest.LogCaptureFixture,
) -> None:
    bridge = FlakyBridge([], [{"id": 1, "units_count": 10}])
    task, registry, bus = await start_with_world(tmp_path, monkeypatch, bridge)
    try:
        caplog.clear()
        bridge.items = []
        with caplog.at_level(logging.WARNING, logger="aigod.gods"):
            await bus.publish(make_event("world_loaded"))
            await until(lambda: registry.get("ignis").patron_kingdom_id is None)
            calls = bridge.calls
            await asyncio.sleep(0.1)
            assert bridge.calls == calls  # gave up: no more polling
        assert caplog.text.count("no playable world") == 1
        assert caplog.text.count("not resolved yet") == 1
        assert "task-token" not in caplog.text

        # The next world_loaded event starts again.
        bridge.items = [{"id": 2, "units_count": 5}]
        await bus.publish(make_event("world_loaded"))
        await until(lambda: registry.get("ignis").patron_kingdom_id == 2)
    finally:
        await stop(task)


async def test_game_rejected_for_the_whole_wait_clears_the_old_worlds_patron(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    short_world_wait: None,
    caplog: pytest.LogCaptureFixture,
) -> None:
    bridge = FlakyBridge([], [{"id": 1, "units_count": 10}])
    task, registry, bus = await start_with_world(tmp_path, monkeypatch, bridge)
    try:
        caplog.clear()
        rejected = HubError(HubErrorCode.GAME_REJECTED, "no world")
        bridge.failures = [rejected] * 10_000
        with caplog.at_level(logging.WARNING, logger="aigod.gods"):
            await bus.publish(make_event("world_loaded"))
            await until(lambda: registry.get("ignis").patron_kingdom_id is None)
        assert caplog.text.count("no playable world") == 1
    finally:
        await stop(task)


async def test_a_new_world_loaded_event_restarts_the_wait(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    short_world_wait: None,
    caplog: pytest.LogCaptureFixture,
) -> None:
    bridge = FlakyBridge([], [{"id": 1, "units_count": 10}])
    task, registry, bus = await start_with_world(tmp_path, monkeypatch, bridge)
    try:
        caplog.clear()
        bridge.items = []
        with caplog.at_level(logging.WARNING, logger="aigod.gods"):
            await bus.publish(make_event("world_loaded"))
            await asyncio.sleep(0.2)
            await bus.publish(make_event("world_loaded"))  # restarts the 0.3 s wait
            await asyncio.sleep(0.25)  # past the first deadline (0.3 s), before the second
            assert "no playable world" not in caplog.text
            assert registry.get("ignis").patron_kingdom_id == 1
            bridge.items = [{"id": 7, "units_count": 1}]
            await until(lambda: registry.get("ignis").patron_kingdom_id == 7)
        assert "no playable world" not in caplog.text
    finally:
        await stop(task)


async def test_bridge_outage_after_a_load_is_not_cut_off_by_the_world_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, short_world_wait: None
) -> None:
    bridge = FlakyBridge([], [{"id": 1, "units_count": 10}])
    task, registry, bus = await start_with_world(tmp_path, monkeypatch, bridge)
    try:
        down = HubError(HubErrorCode.BRIDGE_UNAVAILABLE, "down")
        bridge.failures = [down] * 60  # about 0.6 s of retries, twice the wait
        bridge.items = [{"id": 3, "units_count": 1}]
        await bus.publish(make_event("world_loaded"))
        await until(lambda: registry.get("ignis").patron_kingdom_id == 3, within_s=10)
    finally:
        await stop(task)


async def test_startup_accepts_an_empty_kingdom_list_at_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    container, registry = make_container(tmp_path, monkeypatch)
    bridge = FlakyBridge([], [])
    container.set("bridge_port", bridge)
    await asyncio.wait_for(run_task(container), 5)
    assert bridge.calls == 1
    assert registry.get("ignis").patron_kingdom_id is None


async def test_world_load_retry_with_the_fake_bridge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bridge, fast_backoff: None
) -> None:
    """The first call after the event is empty, a later call has the fake world's kingdoms."""
    container, registry = make_container(tmp_path, monkeypatch)
    bus = FakeBus()
    container.set("event_bus", bus)
    real_call = bridge.call
    answers: list[bool] = [True]  # startup: real answer; then the controller flips it

    class Empty:
        calls = 0

        async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
            if name == "list_kingdoms":
                self.calls += 1
                if not answers[0]:
                    return {"items": []}
            return await real_call(name, args)

        async def health(self) -> dict[str, Any]:
            return {}

    wrapper = Empty()
    container.set("bridge_port", wrapper)
    expected = max((await real_call("list_kingdoms", {}))["items"], key=lambda r: r["units_count"])
    task = run_task(container)
    try:
        await until(lambda: registry.get("ignis").patron_kingdom_id == expected["id"])
        await until(lambda: bus.subscribed == 1)
        registry.assign_patrons([])
        answers[0] = False
        await bus.publish(make_event("world_loaded"))
        await until(lambda: wrapper.calls >= 4)
        assert registry.get("ignis").patron_kingdom_id is None
        answers[0] = True
        await until(lambda: registry.get("ignis").patron_kingdom_id == expected["id"])
    finally:
        await stop(task)
