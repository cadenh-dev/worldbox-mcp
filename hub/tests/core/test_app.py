"""Service discovery, /healthz, and the CLI commands."""

from __future__ import annotations

import asyncio
import sys
import textwrap
from pathlib import Path

import httpx
import pytest

from aigod.contracts.api import EpisodeRecord
from aigod.contracts.config import HubConfig
from aigod.contracts.ports import BridgePort, Clock
from aigod.core import cli
from aigod.core.app import build_app, load_services
from aigod.core.commands.livecheck import (
    checks_directory,
    display_path,
    failed,
    load_check_module,
    run_checks,
)
from aigod.core.container import ServiceContainer

TOKEN_ENV = "AIGOD_H01_TOKEN"


def hub_config(tmp_path: Path) -> HubConfig:
    return HubConfig.model_validate(
        {
            "hub": {
                "host": "127.0.0.1",
                "port": 8730,
                "episodes_dir": str(tmp_path / "episodes"),
                "data_dir": str(tmp_path / "data"),
            },
            "bridge": {"url": "http://127.0.0.1:8723", "token_env": TOKEN_ENV},
            "game": {"dir": str(tmp_path / "game"), "stats_db": str(tmp_path / "stats.s3db")},
            "events": {"poll_interval_s": 1.0},
            "snapshots": {"every_years": 25, "keep": 12, "pre_destructive": True},
            "obs": {"enabled": False, "url": "ws://127.0.0.1:4455", "password_env": "OBS_PASSWORD"},
            "tts": {"engine": "kokoro", "live_playback": False},
            "images": {"backend": "local_file"},
        }
    )


def _install_package(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    modules: dict[str, str],
) -> None:
    root = tmp_path / "pkgs"
    package = root / name
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    for module_name, source in modules.items():
        folder = package / module_name
        folder.mkdir()
        (folder / "__init__.py").write_text("", encoding="utf-8")
        (folder / "service.py").write_text(textwrap.dedent(source), encoding="utf-8")
    monkeypatch.syspath_prepend(str(root))


def test_services_run_in_priority_order(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _install_package(
        tmp_path,
        monkeypatch,
        "h01_order",
        {
            "a_early": (
                "PRIORITY = 9\n\n"
                "def provide(container, config):\n"
                "    container.get('order').append('high')\n"
            ),
            "z_late": (
                "PRIORITY = 1\n\n"
                "def provide(container, config):\n"
                "    container.get('order').append('low')\n"
            ),
        },
    )
    container = ServiceContainer()
    container.set("order", [])
    load_services(container, hub_config(tmp_path), package="h01_order")
    assert container.get("order") == ["low", "high"]
    for module_name in list(sys.modules):
        if module_name == "h01_order" or module_name.startswith("h01_order."):
            del sys.modules[module_name]


async def test_build_app_health_and_ports(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(TOKEN_ENV, "h01-fixture-token-9f3a")
    app = build_app(hub_config(tmp_path), episode_slug="demo")
    try:
        bridge = app.container.get("bridge_port")
        assert isinstance(bridge, BridgePort)
        assert "h01-fixture-token-9f3a" not in repr(bridge)
        assert isinstance(app.container.get("clock"), Clock)
        # h01 creates the list. Later services (the overlay server) append routes.
        assert isinstance(app.container.get("http_routes"), list)
        episode = app.container.get("episode")
        assert episode.record.episode_id.endswith("-demo")
        assert episode.path.parent == tmp_path / "episodes"
        transport = httpx.ASGITransport(app=app.http)
        async with httpx.AsyncClient(transport=transport, base_url="http://hub") as http:
            response = await http.get("/healthz")
        assert response.status_code == 200
        assert response.json() == {"ok": True}
    finally:
        await app.container.get("bridge_port").aclose()


async def test_background_task_starts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _install_package(
        tmp_path,
        monkeypatch,
        "h01_tasks",
        {
            "worker": """
                PRIORITY = 1

                def provide(container, config):
                    async def worker():
                        container.get("marks").append("ran")
                        try:
                            await __import__("asyncio").sleep(3600)
                        except __import__("asyncio").CancelledError:
                            container.get("marks").append("stopped")
                            raise
                    container.add_task(worker)
            """,
        },
    )
    marks: list[str] = []
    container = ServiceContainer()
    container.set("marks", marks)
    load_services(container, hub_config(tmp_path), package="h01_tasks")
    from aigod.core.app import _http_app

    http = _http_app(container)
    async with http.router.lifespan_context(http):
        for _ in range(5):
            await asyncio.sleep(0)
            if marks:
                break
        assert "ran" in marks
    assert "stopped" in marks
    for module_name in list(sys.modules):
        if module_name == "h01_tasks" or module_name.startswith("h01_tasks."):
            del sys.modules[module_name]


def _write_repo_config(repo: Path) -> None:
    config_dir = repo / "config"
    config_dir.mkdir(parents=True)
    (config_dir / "hub.toml").write_text(
        "\n".join(
            [
                "[hub]",
                'host = "127.0.0.1"',
                "port = 8730",
                'episodes_dir = "episodes"',
                'data_dir = "data"',
                "",
                "[bridge]",
                'url = "http://127.0.0.1:8723"',
                'token_env = "AIGOD_H01_TOKEN"',
                "",
                "[game]",
                'dir = "C:/Games/worldbox"',
                'stats_db = "C:/stats.s3db"',
                "",
                "[events]",
                "poll_interval_s = 1.0",
                "",
                "[snapshots]",
                "every_years = 25",
                "keep = 12",
                "pre_destructive = true",
                "",
                "[obs]",
                "enabled = false",
                'url = "ws://127.0.0.1:4455"',
                'password_env = "OBS_PASSWORD"',
                "",
                "[tts]",
                'engine = "kokoro"',
                "live_playback = false",
                "",
                "[images]",
                'backend = "local_file"',
                "",
            ]
        ),
        encoding="utf-8",
    )


def test_episode_new_from_hub_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "repo"
    hub = repo / "hub"
    hub.mkdir(parents=True)
    _write_repo_config(repo)
    monkeypatch.chdir(hub)
    monkeypatch.delenv("AIGOD_CONFIG_DIR", raising=False)
    assert cli.main(["episode", "new", "--slug", "test"]) == 0
    episodes = list((repo / "episodes").iterdir())
    assert len(episodes) == 1
    assert episodes[0].parent == repo / "episodes"
    text = (episodes[0] / "episode.json").read_text(encoding="utf-8")
    record = EpisodeRecord.model_validate_json(text)
    assert record.episode_id.endswith("-test")
    assert cli.main(["episode", "list"]) == 0
    assert record.episode_id in capsys.readouterr().out
    assert cli.main(["episode", "show", record.episode_id]) == 0
    shown = EpisodeRecord.model_validate_json(capsys.readouterr().out)
    assert shown.episode_id == record.episode_id


def test_livecheck_list_includes_f04(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["livecheck", "--list"]) == 0
    output = capsys.readouterr().out
    assert "hub/livecheck/checks/f04_ping.py" in output
    module = load_check_module(checks_directory() / "f04_ping.py")
    assert module.WP_ID == "f04"
    assert display_path(checks_directory() / "f04_ping.py") == "hub/livecheck/checks/f04_ping.py"


async def test_run_checks_exit_flag() -> None:
    class Check:
        WP_ID = "x"

        async def run(self, bridge: object, ask: object) -> list[tuple[str, bool, str]]:
            return [("ping", False, "down")]

    steps = await run_checks([Check()], object(), lambda _question: False)
    assert failed(steps)
    assert steps == [("ping", False, "down")]


def test_episode_new_bad_slug(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tmp_path / "repo"
    (repo / "hub").mkdir(parents=True)
    _write_repo_config(repo)
    monkeypatch.chdir(repo / "hub")
    monkeypatch.delenv("AIGOD_CONFIG_DIR", raising=False)
    assert cli.main(["episode", "new", "--slug", "Nope"]) == 1
