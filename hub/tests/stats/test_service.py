"""The stats service: the `stats_reader` port and its priority."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from aigod.contracts.config import HubConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core import service as core_service
from aigod.core.container import ServiceContainer
from aigod.stats import service as stats_service
from aigod.stats.reader import StatsReader

TOKEN_ENV = "AIGOD_H12_TOKEN"


def hub_config(tmp_path: Path, stats_db: Path) -> HubConfig:
    return HubConfig.model_validate(
        {
            "hub": {
                "host": "127.0.0.1",
                "port": 8730,
                "episodes_dir": str(tmp_path / "episodes"),
                "data_dir": str(tmp_path / "data"),
            },
            "bridge": {"url": "http://127.0.0.1:8723", "token_env": TOKEN_ENV},
            "game": {"dir": str(tmp_path / "game"), "stats_db": str(stats_db)},
            "events": {"poll_interval_s": 1.0},
            "snapshots": {"every_years": 25, "keep": 12, "pre_destructive": True},
            "obs": {"enabled": False, "url": "ws://127.0.0.1:4455", "password_env": "OBS_PASSWORD"},
            "tts": {"engine": "kokoro", "live_playback": False},
            "images": {"backend": "local_file"},
        }
    )


def test_provides_a_working_stats_reader(fixture_db: Path) -> None:
    container = ServiceContainer()
    stats_service.provide(container, hub_config(fixture_db.parent, fixture_db))
    reader = container.get("stats_reader")
    assert isinstance(reader, StatsReader)
    assert "KingdomYearly1" in reader.tables()


def test_missing_database_fails_on_use_not_at_startup(tmp_path: Path) -> None:
    missing = tmp_path / "missing.s3db"
    container = ServiceContainer()
    stats_service.provide(container, hub_config(tmp_path, missing))
    reader = container.get("stats_reader")
    assert isinstance(reader, StatsReader)
    with pytest.raises(HubError) as info:
        reader.latest("Kingdom", 1)
    assert info.value.code == HubErrorCode.NOT_FOUND
    assert str(missing) in info.value.message


def test_stats_service_runs_after_the_core_services() -> None:
    assert stats_service.PRIORITY > core_service.PRIORITY


def test_close_is_registered_via_atexit(monkeypatch: pytest.MonkeyPatch, fixture_db: Path) -> None:
    registered: list[object] = []
    monkeypatch.setattr(stats_service.atexit, "register", registered.append)

    class HooklessContainer:
        """A container without add_shutdown_hook, so the atexit fallback runs."""

        def __init__(self) -> None:
            self.ports: dict[str, object] = {}

        def set(self, port_name: str, impl: object) -> None:
            self.ports[port_name] = impl

    container = HooklessContainer()
    stats_service.provide(container, hub_config(fixture_db.parent, fixture_db))  # type: ignore[arg-type]
    reader = container.ports["stats_reader"]
    assert registered == [reader.close]


def test_close_uses_the_real_container_shutdown_hook(fixture_db: Path) -> None:
    container = ServiceContainer()
    stats_service.provide(container, hub_config(fixture_db.parent, fixture_db))
    reader = container.get("stats_reader")
    assert container.shutdown_hooks == [reader.close]


def test_close_uses_the_container_shutdown_hook_when_h01_provides_one(
    fixture_db: Path,
) -> None:
    class HookedContainer:
        def __init__(self) -> None:
            self.ports: dict[str, object] = {}
            self.hooks: list[object] = []

        def set(self, port_name: str, impl: object) -> None:
            self.ports[port_name] = impl

        def add_shutdown_hook(self, hook: object) -> None:
            self.hooks.append(hook)

    container = HookedContainer()
    stats_service.provide(container, hub_config(fixture_db.parent, fixture_db))  # type: ignore[arg-type]
    reader = container.ports["stats_reader"]
    assert isinstance(reader, StatsReader)
    assert container.hooks == [reader.close]


def test_the_shutdown_hook_may_run_on_the_event_loop_and_twice(fixture_db: Path) -> None:
    hooks: list[object] = []

    class HookedContainer:
        def __init__(self) -> None:
            self.ports: dict[str, object] = {}

        def set(self, port_name: str, impl: object) -> None:
            self.ports[port_name] = impl

        def add_shutdown_hook(self, hook: object) -> None:
            hooks.append(hook)

    container = HookedContainer()
    stats_service.provide(container, hub_config(fixture_db.parent, fixture_db))  # type: ignore[arg-type]
    reader = container.ports["stats_reader"]
    assert isinstance(reader, StatsReader)
    assert reader.tables()

    async def shutdown() -> None:
        for hook in hooks:  # the container calls sync hooks on the loop thread
            assert callable(hook)
            hook()
            hook()  # idempotent

    asyncio.run(shutdown())
