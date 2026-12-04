"""The fake bridge speaks the upstream protocol and the hub contracts.

Covers: auth, envelopes and HTTP codes, handler discovery (including a package
built at test time), pagination, the `BridgePort` client and its error mapping,
the `aigod_*` meta results, and fixture determinism.
"""

from __future__ import annotations

import json
import sys
import textwrap
from pathlib import Path
from typing import Any

import httpx
import pytest
from fakes.client import FakeBridgeClient, hub_error_code
from fakes.fake_bridge import (
    DEFAULT_TOKEN,
    STATUS_BY_CODE,
    DuplicateCommandError,
    FakeBridgeError,
    discover_handlers,
    levenshtein,
    make_app,
    suggest,
)
from fakes.fake_world import FakeWorld
from fakes.world_fixture import make_world
from starlette.applications import Starlette

from aigod.contracts.bridge import PingResult, WorldTimeResult
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.ports import BridgePort


async def post(
    app: Starlette,
    name: str,
    args: dict[str, Any] | None = None,
    *,
    token: str | None = DEFAULT_TOKEN,
    header: str = "authorization",
) -> tuple[int, dict[str, Any]]:
    """One `POST /cmd` through the ASGI app. Returns (status, body)."""
    headers: dict[str, str] = {}
    if token is not None:
        headers[header] = f"Bearer {token}" if header == "authorization" else token
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://fake") as client:
        response = await client.post(
            "/cmd", json={"name": name, "args": args or {}}, headers=headers
        )
    return response.status_code, response.json()


async def get(
    app: Starlette, path: str, *, token: str | None = DEFAULT_TOKEN
) -> tuple[int, dict[str, Any]]:
    """One `GET` through the ASGI app. Returns (status, body)."""
    headers = {"Authorization": f"Bearer {token}"} if token is not None else {}
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://fake") as client:
        response = await client.get(path, headers=headers)
    return response.status_code, response.json()


@pytest.fixture
def app(fake_world: FakeWorld) -> Starlette:
    """The fake bridge over the fixture world, with the default token."""
    return make_app(fake_world)


# Auth.


@pytest.mark.parametrize("token", [None, "wrong-token", ""])
async def test_wrong_token_is_401(app: Starlette, token: str | None) -> None:
    status, body = await post(app, "get_world_state", token=token)
    assert status == 401
    assert body["ok"] is False
    assert body["error"]["code"] == "UNAUTHORIZED"


async def test_health_and_capabilities_need_a_token(app: Starlette) -> None:
    assert (await get(app, "/health", token="nope"))[0] == 401
    assert (await get(app, "/capabilities", token=None))[0] == 401


async def test_legacy_x_wb_token_header_is_accepted(app: Starlette) -> None:
    status, body = await post(app, "get_world_state", token=DEFAULT_TOKEN, header="x-wb-token")
    assert status == 200
    assert body["ok"] is True


async def test_health_reports_versions_and_tick(app: Starlette, fake_world: FakeWorld) -> None:
    status, body = await get(app, "/health")
    assert status == 200
    assert body["ok"] is True
    assert body["mod_version"] == "0.6.0"
    assert body["worldbox_version"] == "0.51.2"
    assert body["tick"] == fake_world.tick
    assert body["enabled"] is True


async def test_capabilities_lists_every_handler(app: Starlette) -> None:
    status, body = await get(app, "/capabilities")
    assert status == 200
    names = {command["name"] for command in body["commands"]}
    assert {
        "get_world_state",
        "list_kingdoms",
        "list_cities",
        "query_actors",
        "get_tile",
        "screenshot",
        "invoke_power",
        "spawn",
        "paint_tile",
        "pause",
        "resume",
        "set_speed",
        "save_world",
        "load_world",
        "list_powers",
        "list_actors",
        "list_tiles",
        "list_speeds",
        "get_ui_state",
        "dismiss_window",
        "aigod_ping",
        "aigod_world_time",
    } <= names
    for command in body["commands"]:
        assert set(command) == {
            "name",
            "category",
            "description",
            "requires_main_thread",
            "schema",
        }
        assert command["schema"]["type"] == "object"


# Envelopes and error codes.


async def test_success_envelope(app: Starlette) -> None:
    status, body = await post(app, "get_world_state")
    assert status == 200
    assert set(body) == {"ok", "result", "tick"}
    assert body["ok"] is True
    assert body["result"]["width"] == 96
    assert body["result"]["height"] == 96


async def test_unknown_command_is_404(app: Starlette) -> None:
    status, body = await post(app, "no_such_command")
    assert status == 404
    assert body["error"]["code"] == "UNKNOWN_COMMAND"
    assert body["error"]["command"] == "no_such_command"


async def test_bad_power_id_is_400_with_suggestions(app: Starlette) -> None:
    status, body = await post(app, "invoke_power", {"power_id": "meteorit", "x": 10, "y": 10})
    assert status == 400
    error = body["error"]
    assert error["code"] == "UNKNOWN_ASSET"
    assert "meteorite" in error["did_you_mean"]
    assert len(error["did_you_mean"]) <= 5
    assert error["command"] == "invoke_power"
    assert error["args"] == {"power_id": "meteorit", "x": 10, "y": 10}


async def test_out_of_bounds_is_400(app: Starlette) -> None:
    status, body = await post(app, "get_tile", {"x": 96, "y": 0})
    assert status == 400
    assert body["error"]["code"] == "OUT_OF_BOUNDS"


async def test_bad_args_is_400(app: Starlette) -> None:
    status, body = await post(app, "get_tile", {"y": 1})
    assert status == 400
    assert body["error"]["code"] == "BAD_ARGS"


async def test_integral_float_is_an_integer(app: Starlette) -> None:
    status, body = await post(app, "get_tile", {"x": 5.0, "y": 5})
    assert status == 200
    assert body["result"]["x"] == 5


async def test_fractional_float_is_bad_args(app: Starlette) -> None:
    status, body = await post(app, "get_tile", {"x": 5.5, "y": 5})
    assert status == 400
    assert body["error"]["code"] == "BAD_ARGS"


async def test_error_without_a_world_is_game_rejected(
    app: Starlette, fake_world: FakeWorld
) -> None:
    fake_world.world_loaded = False
    status, body = await post(app, "aigod_world_time")
    assert status == 422
    assert body["error"]["code"] == "GAME_REJECTED"
    assert body["error"]["message"] == "no world loaded"


async def test_missing_world_rejects_state_commands(app: Starlette, fake_world: FakeWorld) -> None:
    fake_world.world_loaded = False
    for name in ("get_world_state", "list_kingdoms", "aigod_world_time"):
        status, body = await post(app, name)
        assert (status, body["error"]["code"]) == (422, "GAME_REJECTED"), name


async def test_status_table_matches_protocol() -> None:
    assert STATUS_BY_CODE["UNAUTHORIZED"] == 401
    assert STATUS_BY_CODE["UNKNOWN_COMMAND"] == 404
    assert STATUS_BY_CODE["UNKNOWN_ASSET"] == 400
    assert STATUS_BY_CODE["OUT_OF_BOUNDS"] == 400
    assert STATUS_BY_CODE["BAD_ARGS"] == 400
    assert STATUS_BY_CODE["GAME_REJECTED"] == 422
    assert STATUS_BY_CODE["GAME_CRASH"] == 500


async def test_unexpected_handler_exception_is_game_crash(tmp_path: Path) -> None:
    package = tmp_path / "crash_handlers"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "crash.py").write_text(
        textwrap.dedent(
            """
            def explode(world, args):
                raise RuntimeError("boom")

            HANDLERS = {"explode": explode}
            """
        ),
        encoding="utf-8",
    )
    crash_app = make_app(make_world(), package=package)
    status, body = await post(crash_app, "explode")
    assert status == 500
    assert body["error"]["code"] == "GAME_CRASH"
    assert body["error"]["exception"]["type"] == "RuntimeError"


# Discovery.


def test_discovery_imports_the_real_package() -> None:
    found = discover_handlers()
    assert "get_world_state" in found.handlers
    assert "aigod_ping" in found.handlers
    assert found.schemas["query_actors"]["properties"]["limit"]["maximum"] == 5000
    assert found.modules == sorted(found.modules)
    assert all(module.startswith("fakes.handlers.") for module in found.modules)


async def test_discovery_reads_a_folder_path(tmp_path: Path) -> None:
    """A handler module created at test time is discovered by explicit path."""
    package = tmp_path / "probe_handlers"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "shiny.py").write_text(
        textwrap.dedent(
            """
            def handle(world, args):
                world.ext["shiny"] = True
                return {"shiny": True}

            HANDLERS = {"shiny_command": handle}
            SCHEMAS = {"shiny_command": {"type": "object", "properties": {}}}
            """
        ),
        encoding="utf-8",
    )
    (package / "_private.py").write_text("HANDLERS = {'hidden': None}", encoding="utf-8")

    found = discover_handlers(package)
    assert list(found.handlers) == ["shiny_command"]
    assert found.schemas["shiny_command"] == {"type": "object", "properties": {}}

    world = make_world()
    app = make_app(world, package=package)
    status, body = await post(app, "shiny_command")
    assert status == 200
    assert body["result"] == {"shiny": True}
    assert world.ext["shiny"] is True
    _, capabilities = await get(app, "/capabilities")
    assert [command["name"] for command in capabilities["commands"]] == ["shiny_command"]


def test_discovery_reads_a_dotted_package(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    package = tmp_path / "dotted_handlers"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "only.py").write_text(
        "HANDLERS = {'only_command': lambda world, args: {'ok': True}}\n",
        encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    try:
        found = discover_handlers("dotted_handlers")
        assert list(found.handlers) == ["only_command"]
    finally:
        import sys

        for name in [key for key in sys.modules if key.startswith("dotted_handlers")]:
            del sys.modules[name]


def test_a_new_module_in_the_real_package_needs_no_edit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Later WPs drop a file into `fakes/handlers/`; discovery must find it.

    Instead of writing into the source tree, this puts an extra folder on the
    package `__path__`, which is exactly what a new file there would do.
    """
    from fakes import handlers as handlers_package

    (tmp_path / "g_test_only.py").write_text(
        textwrap.dedent(
            """
            def handle(world, args):
                return {"from_dropped_module": True}

            HANDLERS = {"dropped_command": handle}
            COMMANDS = {"dropped_command": {"category": "meta"}}
            """
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(handlers_package, "__path__", [str(tmp_path), *handlers_package.__path__])

    found = discover_handlers()
    assert "dropped_command" in found.handlers
    # The real modules are still merged in, so one drop-in does not hide the rest.
    assert "get_world_state" in found.handlers
    assert found.commands["dropped_command"]["category"] == "meta"

    app = make_app(make_world())
    assert app is not None
    for name in [key for key in sys.modules if key.startswith("fakes.handlers.g_test_only")]:
        del sys.modules[name]


def test_duplicate_command_names_raise_at_startup(tmp_path: Path) -> None:
    package = tmp_path / "dup_handlers"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    for name in ("first", "second"):
        (package / f"{name}.py").write_text(
            "HANDLERS = {'shared_command': lambda world, args: {}}\n", encoding="utf-8"
        )
    with pytest.raises(DuplicateCommandError, match="shared_command"):
        discover_handlers(package)
    with pytest.raises(DuplicateCommandError):
        make_app(make_world(), package=package)


def test_schema_without_a_handler_raises(tmp_path: Path) -> None:
    package = tmp_path / "orphan_handlers"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "orphan.py").write_text(
        "HANDLERS = {}\nSCHEMAS = {'ghost_command': {'type': 'object'}}\n",
        encoding="utf-8",
    )
    with pytest.raises(DuplicateCommandError, match="ghost_command"):
        discover_handlers(package)


def test_module_metadata_may_describe_another_modules_command(tmp_path: Path) -> None:
    """A shared module may carry schemas for commands other modules register."""
    package = tmp_path / "shared_schema_handlers"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "one.py").write_text(
        "HANDLERS = {'first_command': lambda world, args: {}}\n", encoding="utf-8"
    )
    (package / "shared.py").write_text(
        "SCHEMAS = {'first_command': {'type': 'object'}}\n", encoding="utf-8"
    )
    found = discover_handlers(package)
    assert found.handlers["first_command"] is not None
    assert found.schemas["first_command"] == {"type": "object"}


def test_a_module_without_handlers_is_skipped(tmp_path: Path) -> None:
    """Helper modules with no HANDLERS do not stop discovery."""
    package = tmp_path / "helper_handlers"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "helpers.py").write_text("def tidy(value):\n    return value\n", encoding="utf-8")
    (package / "real.py").write_text(
        "HANDLERS = {'real_command': lambda world, args: {}}\n", encoding="utf-8"
    )
    found = discover_handlers(package)
    assert list(found.handlers) == ["real_command"]


def test_suggest_and_levenshtein() -> None:
    assert levenshtein("meteorit", "meteorite") == 1
    assert levenshtein("", "abc") == 3
    candidates = ["fire", "finger", "bomb", "meteorite", "bless"]
    hints = suggest("fier", candidates)
    assert hints[0] in {"fire", "finger"}
    assert len(hints) == 5
    assert suggest("fire", candidates)[:2] == ["fire", "finger"]


# Read handlers.


async def test_query_actors_pagination(app: Starlette) -> None:
    status, first = await post(app, "query_actors", {"limit": 10, "offset": 0})
    assert status == 200
    assert first["result"]["matched"] == 40
    assert first["result"]["returned"] == 10
    assert first["result"]["has_more"] is True

    status, last = await post(app, "query_actors", {"limit": 10, "offset": 30})
    assert status == 200
    assert last["result"]["returned"] == 10
    assert last["result"]["has_more"] is False

    status, past_end = await post(app, "query_actors", {"limit": 10, "offset": 40})
    assert past_end["result"]["returned"] == 0
    assert past_end["result"]["has_more"] is False

    status, exact = await post(app, "query_actors", {"limit": 40, "offset": 0})
    assert exact["result"]["returned"] == 40
    assert exact["result"]["has_more"] is False


async def test_query_actors_filters(app: Starlette) -> None:
    _, by_kingdom = await post(app, "query_actors", {"kingdom_id": 1})
    assert by_kingdom["result"]["matched"] == 10
    assert {item["kingdom_id"] for item in by_kingdom["result"]["items"]} == {1}

    _, by_race = await post(app, "query_actors", {"race": "elf"})
    assert by_race["result"]["matched"] == 10

    _, rect = await post(app, "query_actors", {"in_rect": {"x1": 0, "y1": 0, "x2": 20, "y2": 20}})
    assert all(item["x"] <= 20 and item["y"] <= 20 for item in rect["result"]["items"])


async def test_list_kingdoms_and_cities(app: Starlette) -> None:
    _, kingdoms = await post(app, "list_kingdoms")
    assert kingdoms["result"]["count"] == 4
    names = {item["name"] for item in kingdoms["result"]["items"]}
    assert len(names) == 4
    assert all(item["king_name"] for item in kingdoms["result"]["items"])

    _, cities = await post(app, "list_cities", {"kingdom_id": 2})
    assert cities["result"]["count"] == 2
    assert {item["kingdom_id"] for item in cities["result"]["items"]} == {2}


async def test_get_tile_and_actors_on_it(app: Starlette, fake_world: FakeWorld) -> None:
    actor = fake_world.actors[0]
    status, body = await post(app, "get_tile", {"x": actor.x, "y": actor.y})
    assert status == 200
    assert body["result"]["actor_count"] >= 1
    assert actor.name in body["result"]["actors"]


async def test_screenshot_shape(app: Starlette) -> None:
    status, body = await post(app, "screenshot", {"max_dimension": 64, "format": "png"})
    assert status == 200
    result = body["result"]
    assert set(result) == {
        "format",
        "width",
        "height",
        "source_width",
        "source_height",
        "quality",
        "base64",
        "bytes",
    }
    assert result["format"] == "png"
    assert result["width"] == 64
    assert result["height"] == 64
    assert result["quality"] is None
    assert result["bytes"] > 0
    assert len(result["base64"]) > 0


# Action handlers.


async def test_invoke_power_logs_and_returns_click_shape(
    app: Starlette, fake_world: FakeWorld
) -> None:
    status, body = await post(app, "invoke_power", {"power_id": "bless", "x": 12, "y": 13})
    assert status == 200
    assert body["result"]["accepted"] is True
    assert body["result"]["via"] == "click_action"
    assert fake_world.power_log[-1]["name"] == "invoke_power"
    assert fake_world.power_log[-1]["args"] == {"power_id": "bless", "x": 12, "y": 13}


async def test_invoke_power_with_radius_and_pulses(app: Starlette) -> None:
    _, brushed = await post(
        app, "invoke_power", {"power_id": "rain", "x": 20, "y": 20, "radius": 4}
    )
    assert brushed["result"]["via"] == "click_brush_action"
    assert brushed["result"]["radius"] == 4
    assert brushed["result"]["brush"]

    _, pulsed = await post(
        app, "invoke_power", {"power_id": "rain", "x": 20, "y": 20, "pulses": 30}
    )
    assert pulsed["result"]["pulses"] == 30
    assert pulsed["result"]["pulses_applied"] == 30
    assert "accepted" not in pulsed["result"]


async def test_invoke_power_rejects_radius_on_a_plain_power(app: Starlette) -> None:
    status, body = await post(
        app, "invoke_power", {"power_id": "bomb", "x": 20, "y": 20, "radius": 3}
    )
    assert status == 422
    assert body["error"]["code"] == "GAME_REJECTED"


async def test_spawn_and_water_refusal(app: Starlette, fake_world: FakeWorld) -> None:
    before = len(fake_world.actors)
    status, body = await post(app, "spawn", {"entity_id": "dragon", "x": 40, "y": 40, "count": 3})
    assert status == 200
    assert body["result"]["spawned"] == 3
    assert len(fake_world.actors) == before + 3
    assert fake_world.power_log[-1]["name"] == "spawn"

    status, refused = await post(app, "spawn", {"entity_id": "human", "x": 0, "y": 0})
    assert status == 200
    assert refused["result"]["failed"] == 1
    assert refused["result"]["spawned"] == 0


async def test_paint_tile_paints_a_disc(app: Starlette, fake_world: FakeWorld) -> None:
    status, body = await post(
        app, "paint_tile", {"x": 30, "y": 30, "tile_id": "lava0", "radius": 2}
    )
    assert status == 200
    assert body["result"]["painted"] == 13
    assert body["result"]["skipped"] == 0
    assert fake_world.tile_at(30, 30)["tile_id"] == "lava0"
    assert fake_world.tile_at(32, 30)["tile_id"] == "lava0"
    assert fake_world.tile_at(33, 30)["tile_id"] != "lava0"


async def test_paint_tile_needs_a_tile_id(app: Starlette) -> None:
    status, body = await post(app, "paint_tile", {"x": 30, "y": 30})
    assert status == 400
    assert body["error"]["code"] == "BAD_ARGS"


# Control handlers.


async def test_pause_resume_and_speed(app: Starlette, fake_world: FakeWorld) -> None:
    _, paused = await post(app, "pause")
    assert paused["result"]["previous_paused"] is False
    assert fake_world.paused is True

    _, resumed = await post(app, "resume")
    assert resumed["result"]["previous_paused"] is True
    assert fake_world.paused is False

    _, speed = await post(app, "set_speed", {"speed_id": "x10"})
    assert speed["result"] == {"speed_id": "x10", "multiplier": 10.0, "previous": "x1"}
    assert fake_world.speed_id == "x10"


async def test_unknown_speed_lists_valid_ids(app: Starlette) -> None:
    status, body = await post(app, "set_speed", {"speed_id": "x99"})
    assert status == 400
    assert body["error"]["code"] == "UNKNOWN_ASSET"
    assert "x1" in body["error"]["did_you_mean"]
    assert "x40" in body["error"]["message"]


async def test_save_and_load_world_round_trip(app: Starlette, fake_world: FakeWorld) -> None:
    await post(app, "invoke_power", {"power_id": "meteorite", "x": 40, "y": 40})
    status, saved = await post(app, "save_world", {"folder": "save1"})
    assert status == 200
    assert saved["result"]["path"] == "/saves/save1"
    assert "save1" in fake_world.saves

    await post(app, "pause")
    assert fake_world.paused is True
    status, loaded = await post(app, "load_world", {"path": saved["result"]["path"]})
    assert status == 200
    assert loaded["result"] == {"source": "path", "path": "/saves/save1"}
    assert fake_world.paused is False


async def test_save_keeps_the_tick_and_the_action_log(
    app: Starlette, fake_world: FakeWorld
) -> None:
    """A load restores the world, not the bridge's observation state."""
    await post(app, "invoke_power", {"power_id": "meteorite", "x": 40, "y": 40})
    await post(app, "save_world", {"folder": "before"})
    tick_after_save = fake_world.tick
    log_after_save = len(fake_world.power_log)

    await post(app, "invoke_power", {"power_id": "bless", "x": 41, "y": 41})
    await post(app, "load_world", {"path": "/saves/before"})

    assert fake_world.tick > tick_after_save
    assert len(fake_world.power_log) == log_after_save + 1
    assert [entry["name"] for entry in fake_world.power_log] == ["invoke_power", "invoke_power"]
    assert [entry["args"]["power_id"] for entry in fake_world.power_log] == [
        "meteorite",
        "bless",
    ]


async def test_reads_do_not_advance_the_tick(app: Starlette, fake_world: FakeWorld) -> None:
    """`get_world_state.tick` must stay still unless something changes."""
    before = fake_world.tick
    await post(app, "get_world_state")
    await post(app, "query_actors", {})
    await post(app, "aigod_world_time")
    assert fake_world.tick == before
    await post(app, "pause")
    assert fake_world.tick == before + 1


async def test_load_unknown_save_is_bad_args(app: Starlette) -> None:
    status, body = await post(app, "load_world", {"path": "save9"})
    assert status == 400
    assert body["error"]["code"] == "BAD_ARGS"
    assert "save9" in body["error"]["message"]


async def test_load_world_from_bytes_b64(app: Starlette, fake_world: FakeWorld) -> None:
    import base64

    await post(app, "save_world", {"folder": "save2"})
    await post(app, "pause")
    payload = base64.b64encode(b"save2").decode("ascii")
    status, body = await post(app, "load_world", {"bytes_b64": payload})
    assert status == 200
    assert body["result"] == {"source": "bytes_b64", "path": None}
    assert fake_world.paused is False
    assert (await post(app, "load_world", {"bytes_b64": "not-base64"}))[0] == 400


async def test_dismiss_window(app: Starlette, fake_world: FakeWorld) -> None:
    fake_world.window_active = True
    fake_world.current_window = "welcome"
    _, body = await post(app, "dismiss_window")
    assert body["result"] == {"dismissed": True, "window": "welcome"}
    assert fake_world.window_active is False


async def test_ui_state_reports_effective_pause(app: Starlette, fake_world: FakeWorld) -> None:
    fake_world.paused = False
    fake_world.window_active = True
    _, body = await post(app, "get_ui_state")
    assert body["result"]["effective_paused"] is True
    assert body["result"]["config_paused"] is False


# Discovery handlers.


async def test_discovery_commands(app: Starlette) -> None:
    _, powers = await post(app, "list_powers")
    ids = {item["id"] for item in powers["result"]["items"]}
    assert "meteorite" in ids
    assert powers["result"]["count"] == len(powers["result"]["items"])

    _, speeds = await post(app, "list_speeds")
    assert speeds["result"]["current"] == "x1"
    assert [item["id"] for item in speeds["result"]["items"]][:2] == ["slow_mo", "x1"]

    _, tiles = await post(app, "list_tiles")
    assert tiles["result"]["count"] >= 5

    _, actors = await post(app, "list_actors")
    assert "dragon" in {item["id"] for item in actors["result"]["items"]}


async def test_discovery_works_without_a_world(app: Starlette, fake_world: FakeWorld) -> None:
    """Upstream reads the asset registry, not the world, so these still answer."""
    fake_world.world_loaded = False
    for name in ("list_tiles", "list_actors", "list_powers", "list_speeds"):
        status, body = await post(app, name)
        assert status == 200, name
        assert body["result"]["items"], name


# aigod meta handlers.


async def test_aigod_ping_validates_contract(app: Starlette, fake_world: FakeWorld) -> None:
    status, body = await post(app, "aigod_ping")
    assert status == 200
    result = PingResult.model_validate(body["result"])
    assert result.plugin_version == "0.1.0"
    assert result.world_loaded is True
    assert result.year == fake_world.year


async def test_aigod_ping_without_a_world(app: Starlette, fake_world: FakeWorld) -> None:
    fake_world.world_loaded = False
    status, body = await post(app, "aigod_ping")
    assert status == 200
    result = PingResult.model_validate(body["result"])
    assert result.world_loaded is False
    assert result.year is None


async def test_aigod_world_time_validates_contract(app: Starlette, fake_world: FakeWorld) -> None:
    fake_world.paused = True
    fake_world.advance(2)
    status, body = await post(app, "aigod_world_time")
    assert status == 200
    result = WorldTimeResult.model_validate(body["result"])
    assert result.year == fake_world.year == 3
    assert result.game_time == 120.0
    assert result.age_id == "age_hope"
    assert result.paused is True
    assert result.speed_id == "x1"


async def test_aigod_world_time_without_a_world_is_game_rejected(
    app: Starlette, fake_world: FakeWorld
) -> None:
    fake_world.world_loaded = False
    status, body = await post(app, "aigod_world_time")
    assert status == 422
    assert body["ok"] is False
    assert body["error"]["code"] == "GAME_REJECTED"
    assert body["error"]["message"] == "no world loaded"


# Client and its error mapping.


def test_client_satisfies_bridge_port(app: Starlette) -> None:
    assert isinstance(FakeBridgeClient(app), BridgePort)


def test_error_code_mapping() -> None:
    assert hub_error_code("GAME_REJECTED") is HubErrorCode.GAME_REJECTED
    for code in ("UNKNOWN_ASSET", "BAD_ARGS", "OUT_OF_BOUNDS"):
        assert hub_error_code(code) is HubErrorCode.BAD_ARGS
    for code in ("UNKNOWN_COMMAND", "GAME_CRASH", "MAIN_THREAD_TIMEOUT", "BUSY"):
        assert hub_error_code(code) is HubErrorCode.INTERNAL


async def test_client_call_returns_the_result(bridge: FakeBridgeClient) -> None:
    result = await bridge.call("aigod_ping", {})
    assert result["plugin_version"] == "0.1.0"


async def test_client_health_returns_the_envelope(bridge: FakeBridgeClient) -> None:
    health = await bridge.health()
    assert health["ok"] is True
    assert health["mod_version"] == "0.6.0"


async def test_client_raises_hub_error_with_bridge_code(bridge: FakeBridgeClient) -> None:
    with pytest.raises(HubError) as caught:
        await bridge.call("invoke_power", {"power_id": "meteorit", "x": 4, "y": 4})
    error = caught.value
    assert error.code is HubErrorCode.BAD_ARGS
    assert error.detail["bridge_code"] == "UNKNOWN_ASSET"
    assert "meteorite" in error.detail["did_you_mean"]


async def test_client_keeps_game_rejected(fake_world: FakeWorld) -> None:
    world = make_world()
    world.world_loaded = False
    async with FakeBridgeClient(make_app(world)) as client:
        with pytest.raises(HubError) as caught:
            await client.call("aigod_world_time")
    assert caught.value.code is HubErrorCode.GAME_REJECTED
    assert caught.value.detail["bridge_code"] == "GAME_REJECTED"
    assert fake_world.world_loaded is True


async def test_client_unknown_command_is_internal(bridge: FakeBridgeClient) -> None:
    with pytest.raises(HubError) as caught:
        await bridge.call("no_such_command", {})
    assert caught.value.code is HubErrorCode.INTERNAL
    assert caught.value.detail["bridge_code"] == "UNKNOWN_COMMAND"


async def test_client_wrong_token_is_internal(fake_bridge_app: Starlette) -> None:
    async with FakeBridgeClient(fake_bridge_app) as client:
        client.token = "wrong-token"
        with pytest.raises(HubError) as caught:
            await client.call("get_world_state", {})
    assert caught.value.code is HubErrorCode.INTERNAL
    assert caught.value.detail["bridge_code"] == "UNAUTHORIZED"


async def test_bridge_fixture_is_a_usable_bridge_port(bridge: FakeBridgeClient) -> None:
    """The `bridge` fixture is the app fixture plus a client, as h01 expects."""
    assert isinstance(bridge, BridgePort)
    assert bridge.token == "test-token"
    result = await bridge.call("get_world_state", {})
    assert result["population_alive"] == 40


async def test_client_capabilities_reads_without_an_envelope(bridge: FakeBridgeClient) -> None:
    body = await bridge.capabilities()
    assert body["mod_version"] == "0.6.0"
    assert body["commands"]


# Fixture world.


def test_make_world_is_deterministic() -> None:
    left = make_world(seed=1)
    right = make_world(seed=1)
    assert left.snapshot() == right.snapshot()
    assert left.snapshot() == right.snapshot()


def test_make_world_has_the_documented_content() -> None:
    world = make_world(seed=1)
    assert (world.width, world.height) == (96, 96)
    assert [kingdom.id for kingdom in world.kingdoms] == [1, 2, 3, 4]
    assert len({kingdom.name for kingdom in world.kingdoms}) == 4
    assert len({kingdom.color_hex for kingdom in world.kingdoms}) == 4
    assert len(world.cities) == 8
    assert all(len(world.kingdom_cities(k.id)) == 2 for k in world.kingdoms)
    assert len(world.actors) == 40
    assert all(k.king_actor_id is not None for k in world.kingdoms)
    assert all(world.actor(k.king_actor_id or 0).is_king for k in world.kingdoms)  # type: ignore[union-attr]
    every_city = [city for kingdom in world.kingdoms for city in world.kingdom_cities(kingdom.id)]
    assert all(city.leader_actor_id is not None for city in every_city)
    assert [(war.attacker_ids, war.defender_ids) for war in world.wars] == [([1], [2])]
    assert {law.id for law in world.laws} == {
        "world_law_diplomacy",
        "world_law_rebellions",
        "world_law_old_age",
        "world_law_hunger",
        "world_law_kingdom_expansion",
        "world_law_disasters_nature",
        "world_law_civ_army",
    }
    assert all(law.enabled for law in world.laws)
    assert world.age_id == "age_hope"


def test_fixture_stands_on_land() -> None:
    """Spawning and painting tests need cities and actors off the water border."""
    world = make_world(seed=1)
    assert not [actor.id for actor in world.actors if world.is_water(actor.x, actor.y)]
    assert not [city.id for city in world.cities if world.is_water(city.x, city.y)]


def test_world_events_and_advance() -> None:
    world = make_world(seed=1)
    first_seq = world.event_ring[0].seq
    assert first_seq == 1
    assert [event.seq for event in world.event_ring] == list(range(1, len(world.event_ring) + 1))
    # A scripted event fires as the year it names is reached.
    world.scripted_events.append((3, "king_killed", {"special1": "Aden"}))
    world.advance(3)
    assert world.year == 4
    assert world.game_time == 180.0
    assert world.event_ring[-1].asset_id == "king_killed"
    assert world.event_ring[-1].year == 3


def test_save_and_load_restore_state() -> None:
    world = make_world(seed=1)
    world.save("one")
    world.paused = True
    world.add_actor("dragon", 40, 40)
    world.load("one")
    assert world.paused is False
    assert len(world.actors) == 40
    assert world.saves["one"]["paused"] is False


def test_fake_bridge_error_needs_a_message() -> None:
    with pytest.raises(ValueError):
        FakeBridgeError("BAD_ARGS", "")
    error = FakeBridgeError("UNKNOWN_ASSET", "nope", did_you_mean=["fire"])
    assert error.did_you_mean == ["fire"]


def test_world_json_round_trip() -> None:
    """The default `json` module can serialise what handlers return."""
    world = make_world(seed=1)
    assert json.loads(json.dumps(world.tile_at(20, 20)))["tile_id"]
