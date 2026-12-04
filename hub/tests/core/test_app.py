"""Service discovery, /healthz, and the CLI commands."""

from __future__ import annotations

import asyncio
import logging
import os
import socket
import sys
import textwrap
from pathlib import Path

import httpx
import pytest

from aigod.contracts.api import EpisodeRecord
from aigod.contracts.config import HubConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.ports import BridgePort, Clock
from aigod.core import cli
from aigod.core.app import _http_app, build_app, load_services
from aigod.core.commands.livecheck import (
    ask,
    checks_directory,
    display_path,
    failed,
    load_check_module,
    load_selected_checks,
    run_checks,
)
from aigod.core.config import load_gods
from aigod.core.container import ServiceContainer
from aigod.core.testing import (
    TEST_DASHBOARD_TOKEN_ENV,
    TEST_GOD_TOKEN_ENV,
    make_test_config_dir,
)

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


def _drop_modules(prefix: str) -> None:
    for module_name in list(sys.modules):
        if module_name == prefix or module_name.startswith(prefix + "."):
            del sys.modules[module_name]


def _set_roster_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(TEST_GOD_TOKEN_ENV, "h01-test-god-token")
    monkeypatch.setenv(TEST_DASHBOARD_TOKEN_ENV, "h01-test-dashboard-token")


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
    try:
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
    finally:
        _drop_modules("h01_order")


async def test_build_app_health_and_ports(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(TOKEN_ENV, "h01-fixture-token-9f3a")
    _set_roster_env(monkeypatch)
    config_dir = make_test_config_dir(tmp_path)
    app = build_app(hub_config(tmp_path), episode_slug="demo", config_dir=config_dir)
    try:
        assert app.container.config_dir == config_dir
        bridge = app.container.get("bridge_port")
        assert isinstance(bridge, BridgePort)
        assert "h01-fixture-token-9f3a" not in repr(bridge)
        assert isinstance(app.container.get("clock"), Clock)
        episode = app.container.get("episode")
        assert episode.record.episode_id.endswith("-demo")
        assert episode.path.parent == tmp_path / "episodes"
        assert any(getattr(route, "path", None) == "/healthz" for route in app.http.routes)
        transport = httpx.ASGITransport(app=app.http)
        async with httpx.AsyncClient(transport=transport, base_url="http://hub") as http:
            response = await http.get("/healthz")
        assert response.status_code == 200
        assert response.json() == {"ok": True}
    finally:
        await app.container.get("bridge_port").aclose()

    try:
        _install_package(
            tmp_path,
            monkeypatch,
            "h01_routes",
            {
                "extra": """
                    PRIORITY = 1

                    def provide(container, config):
                        from starlette.applications import Starlette
                        from starlette.responses import JSONResponse
                        from starlette.routing import Mount, Route, WebSocketRoute

                        async def probe(request):
                            return JSONResponse({"from": "service"})

                        async def socket(websocket):
                            await websocket.close()

                        async def mounted(request):
                            return JSONResponse({"mounted": True})

                        container.set(
                            "http_routes",
                            [
                                Route("/from-service", probe, methods=["GET"]),
                                WebSocketRoute("/ws-probe", socket),
                                Mount(
                                    "/mounted",
                                    app=Starlette(routes=[Route("/x", mounted)]),
                                ),
                            ],
                        )
                """,
            },
        )
        routed = build_app(hub_config(tmp_path), package="h01_routes", config_dir=config_dir)
        transport = httpx.ASGITransport(app=routed.http)
        async with httpx.AsyncClient(transport=transport, base_url="http://hub") as http:
            health = await http.get("/healthz")
            extra = await http.get("/from-service")
        assert health.status_code == 200
        assert extra.status_code == 200
        assert extra.json() == {"from": "service"}
        assert any(getattr(route, "path", None) == "/healthz" for route in routed.http.routes)
        assert any(getattr(route, "path", None) == "/from-service" for route in routed.http.routes)
    finally:
        _drop_modules("h01_routes")


async def test_background_task_starts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    try:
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
        http = _http_app(container)
        async with http.router.lifespan_context(http):
            for _ in range(5):
                await asyncio.sleep(0)
                if marks:
                    break
            assert "ran" in marks
        assert "stopped" in marks
    finally:
        _drop_modules("h01_tasks")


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


def test_equal_priorities_follow_module_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    try:
        _install_package(
            tmp_path,
            monkeypatch,
            "h01_tie",
            {
                "z_late": (
                    "PRIORITY = 5\n\n"
                    "def provide(container, config):\n"
                    "    container.get('order').append('z')\n"
                ),
                "a_early": (
                    "PRIORITY = 5\n\n"
                    "def provide(container, config):\n"
                    "    container.get('order').append('a')\n"
                ),
            },
        )
        container = ServiceContainer()
        container.set("order", [])
        load_services(container, hub_config(tmp_path), package="h01_tie")
        assert container.get("order") == ["a", "z"]
    finally:
        _drop_modules("h01_tie")


@pytest.mark.parametrize(
    "source",
    [
        "def provide(container, config):\n    pass\n",
        "PRIORITY = 1\n",
        "PRIORITY = True\n\ndef provide(container, config):\n    pass\n",
    ],
)
def test_service_missing_priority_or_provide(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, source: str
) -> None:
    try:
        _install_package(tmp_path, monkeypatch, "h01_bad", {"bare": source})
        with pytest.raises(HubError) as exc:
            load_services(ServiceContainer(), hub_config(tmp_path), package="h01_bad")
    finally:
        _drop_modules("h01_bad")
    assert exc.value.code == HubErrorCode.INTERNAL
    assert exc.value.message.endswith(": service needs int PRIORITY and provide()")


def test_build_app_config_dir_defaults_to_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    try:
        _install_package(
            tmp_path,
            monkeypatch,
            "h01_cfg",
            {"marker": "PRIORITY = 1\n\ndef provide(container, config):\n    pass\n"},
        )
        bare = build_app(hub_config(tmp_path), package="h01_cfg")
        assert bare.container.config_dir is None
        marked = build_app(hub_config(tmp_path), package="h01_cfg", config_dir=tmp_path)
        assert marked.container.config_dir == tmp_path
    finally:
        _drop_modules("h01_cfg")


def test_make_test_config_dir_is_a_valid_roster(tmp_path: Path) -> None:
    directory = make_test_config_dir(tmp_path)
    loaded = load_gods(directory / "gods.toml", environ={})
    assert [god.id for god in loaded.god] == ["ignis"]
    assert loaded.god[0].token_env == TEST_GOD_TOKEN_ENV
    assert loaded.god[0].role == "god"


async def test_lifespan_closes_ports_with_async_aclose() -> None:
    closed: list[str] = []

    class Port:
        async def aclose(self) -> None:
            closed.append("bridge")

    container = ServiceContainer()
    container.set("bridge_port", Port())
    container.set("note", "plain")
    http = _http_app(container)
    async with http.router.lifespan_context(http):
        assert closed == []
    assert closed == ["bridge"]


async def test_shutdown_hooks_run_in_reverse_and_keep_going(
    caplog: pytest.LogCaptureFixture,
) -> None:
    order: list[str] = []

    def sync_hook() -> None:
        order.append("sync")

    async def async_hook() -> None:
        order.append("async")

    def failing() -> None:
        order.append("fail")
        raise RuntimeError("hook broke")

    container = ServiceContainer()
    container.add_shutdown_hook(sync_hook)
    container.add_shutdown_hook(async_hook)
    container.add_shutdown_hook(failing)
    assert container.shutdown_hooks == [sync_hook, async_hook, failing]
    http = _http_app(container)
    caplog.set_level(logging.ERROR)
    async with http.router.lifespan_context(http):
        pass
    assert order == ["fail", "async", "sync"]
    assert "hook broke" in caplog.text
    assert "shutdown hook failed" in caplog.text


async def test_background_task_crash_is_logged_and_the_app_stays_up(
    caplog: pytest.LogCaptureFixture,
) -> None:
    container = ServiceContainer()

    async def boom() -> None:
        raise RuntimeError("task boom")

    container.add_task(boom)
    http = _http_app(container)
    caplog.set_level(logging.ERROR)
    async with http.router.lifespan_context(http):
        for _ in range(10):
            await asyncio.sleep(0)
            if "task boom" in caplog.text:
                break
        assert "task boom" in caplog.text
        transport = httpx.ASGITransport(app=http)
        async with httpx.AsyncClient(transport=transport, base_url="http://hub") as client:
            response = await client.get("/healthz")
        assert response.status_code == 200
    assert "background task crashed" in caplog.text


async def test_build_app_starts_without_a_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(TOKEN_ENV, raising=False)
    monkeypatch.delenv("WORLDBOX_MCP_TOKEN", raising=False)
    _set_roster_env(monkeypatch)
    config_dir = make_test_config_dir(tmp_path)
    app = build_app(hub_config(tmp_path), episode_slug="quiet", config_dir=config_dir)
    try:
        transport = httpx.ASGITransport(app=app.http)
        async with httpx.AsyncClient(transport=transport, base_url="http://hub") as http:
            response = await http.get("/healthz")
        assert response.status_code == 200
    finally:
        await app.container.get("bridge_port").aclose()


def test_serve_rejects_both_episode_flags() -> None:
    assert cli.main(["serve", "--episode", "episodes/one", "--episode-slug", "demo"]) == 2


def test_serve_starts_without_a_token_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(TOKEN_ENV, raising=False)
    monkeypatch.delenv("WORLDBOX_MCP_TOKEN", raising=False)
    _set_roster_env(monkeypatch)
    repo = tmp_path / "repo"
    (repo / "hub").mkdir(parents=True)
    _write_repo_config(repo)
    config_dir = make_test_config_dir(repo)
    monkeypatch.setattr("uvicorn.run", lambda *_args, **_kwargs: None)
    assert cli.main(["serve", "--config-dir", str(config_dir), "--episode-slug", "quiet"]) == 0
    assert any(path.is_dir() for path in (repo / "episodes").iterdir())


def test_serve_passes_the_resolved_config_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    (repo / "hub").mkdir(parents=True)
    _write_repo_config(repo)
    seen: dict[str, Path | None] = {}

    def fake_run(
        _config: HubConfig,
        *,
        episode: object = None,
        episode_slug: str | None = None,
        config_dir: Path | None = None,
    ) -> None:
        del episode, episode_slug
        seen["config_dir"] = config_dir

    monkeypatch.setattr("aigod.core.commands.serve.run", fake_run)
    monkeypatch.chdir(repo)
    assert cli.main(["serve", "--config-dir", "config", "--episode-slug", "demo"]) == 0
    assert seen["config_dir"] == Path(os.path.abspath(repo / "config"))


async def test_uvicorn_lifespan_smoke(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import uvicorn

    monkeypatch.setenv(TOKEN_ENV, "h01-fixture-token-9f3a")
    _set_roster_env(monkeypatch)
    config_dir = make_test_config_dir(tmp_path)
    app = build_app(hub_config(tmp_path), episode_slug="smoke", config_dir=config_dir)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    server = uvicorn.Server(
        uvicorn.Config(app.http, host="127.0.0.1", port=port, log_level="error")
    )
    server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
    task = asyncio.create_task(server.serve())
    try:
        for _ in range(100):
            if server.started:
                break
            await asyncio.sleep(0.05)
        else:
            raise AssertionError("uvicorn did not start")
        async with httpx.AsyncClient() as http:
            response = await http.get(f"http://127.0.0.1:{port}/healthz")
        assert response.status_code == 200
        assert response.json() == {"ok": True}
    finally:
        server.should_exit = True
        await task


def test_ask_on_eof(monkeypatch: pytest.MonkeyPatch) -> None:
    def _eof(_prompt: str) -> str:
        raise EOFError

    monkeypatch.setattr("builtins.input", _eof)
    assert ask("continue?") is False


async def test_run_checks_records_a_crash_and_continues() -> None:
    class Boom:
        WP_ID = "boom"

        async def run(self, bridge: object, ask: object) -> list[tuple[str, bool, str]]:
            raise RuntimeError("exploded")

    class Ok:
        WP_ID = "ok"

        async def run(self, bridge: object, ask: object) -> list[tuple[str, bool, str]]:
            return [("ping", True, "up")]

    steps = await run_checks([Boom(), Ok()], object(), lambda _question: False)
    assert steps == [("boom", False, "exploded"), ("ping", True, "up")]


def test_failed_check_is_removed_from_sys_modules(tmp_path: Path) -> None:
    path = tmp_path / "bad_check.py"
    path.write_text("raise RuntimeError('nope')\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="nope"):
        load_check_module(path)
    assert "aigod_livecheck.bad_check" not in sys.modules


def test_loaded_check_is_registered(tmp_path: Path) -> None:
    path = tmp_path / "good_check.py"
    path.write_text("WP_ID = 'good_check'\n", encoding="utf-8")
    module = load_check_module(path)
    try:
        assert sys.modules["aigod_livecheck.good_check"] is module
    finally:
        sys.modules.pop("aigod_livecheck.good_check", None)


def test_load_selected_skips_unwanted_files_and_keeps_going(tmp_path: Path) -> None:
    (tmp_path / "good_one.py").write_text("WP_ID = 'good_one'\n", encoding="utf-8")
    (tmp_path / "bad_two.py").write_text("raise RuntimeError('blocked')\n", encoding="utf-8")
    (tmp_path / "other_three.py").write_text("WP_ID = 'other_three'\n", encoding="utf-8")
    try:
        loaded, failures = load_selected_checks(tmp_path, ["good_one"])
        assert failures == []
        assert [module.WP_ID for _path, module in loaded] == ["good_one"]
        assert "aigod_livecheck.bad_two" not in sys.modules
        loaded_all, failures_all = load_selected_checks(tmp_path, [])
        assert [module.WP_ID for _path, module in loaded_all] == ["good_one", "other_three"]
        assert len(failures_all) == 1
        assert failures_all[0][1] is False
        assert "blocked" in failures_all[0][2]
    finally:
        sys.modules.pop("aigod_livecheck.good_one", None)
        sys.modules.pop("aigod_livecheck.other_three", None)
        sys.modules.pop("aigod_livecheck.bad_two", None)
