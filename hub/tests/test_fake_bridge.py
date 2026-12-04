"""The fake bridge speaks the upstream protocol and the hub contracts.

Covers: auth and routing order, envelopes and HTTP codes, handler discovery
(including a package built at test time), the upstream result shapes the fake
follows, pagination and clamping, the `BridgePort` client and its error mapping,
the `aigod_*` meta results, save/load with the event ring, asynchronous loads,
world generation, and fixture determinism.
"""

from __future__ import annotations

import base64
import textwrap
from datetime import datetime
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
    HandlerModuleError,
    OrphanCommandError,
    discover_handlers,
    levenshtein,
    make_app,
    strip_nulls,
    suggest,
)
from fakes.fake_world import EVENT_RING_CAPACITY, FakeWorld
from fakes.world_fixture import make_world
from starlette.applications import Starlette

from aigod.contracts.bridge import PingResult, WorldTimeResult
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.ports import BridgePort

KINGDOM_ITEM_SHAPE = {
    "id",
    "name",
    "race",
    "king_name",
    "capital_id",
    "cities_count",
    "units_count",
    "wild",
}
CITY_ITEM_SHAPE = {
    "id",
    "name",
    "kingdom_id",
    "kingdom_name",
    "leader_name",
    "building_count",
    "unit_count",
}
TILE_SHAPE = {"x", "y", "tile_id", "top_id", "height", "actors", "actor_count"}
WORLD_STATE_SHAPE = {
    "width",
    "height",
    "seed",
    "tick",
    "paused",
    "population_alive",
    "population_lifetime",
    "kingdoms_alive",
    "kingdoms_ever_created",
    "cities_alive",
    "cities_ever_created",
}
ACTOR_ITEM_SHAPE = {"name", "asset_id", "kingdom_id", "x", "y"}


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


async def post_raw(
    app: Starlette,
    payload: Any,
    *,
    token: str | None = DEFAULT_TOKEN,
) -> tuple[int, dict[str, Any]]:
    """One `POST /cmd` with an arbitrary body, for envelope tests."""
    headers = {"Authorization": f"Bearer {token}"} if token is not None else {}
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://fake") as client:
        response = await client.post("/cmd", json=payload, headers=headers)
    return response.status_code, response.json()


async def get(
    app: Starlette,
    path: str,
    *,
    token: str | None = DEFAULT_TOKEN,
    method: str = "GET",
) -> tuple[int, dict[str, Any]]:
    """One request through the ASGI app. Returns (status, body)."""
    headers = {"Authorization": f"Bearer {token}"} if token is not None else {}
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://fake") as client:
        response = await client.request(method, path, headers=headers)
    return response.status_code, response.json()


@pytest.fixture
def app(fake_world: FakeWorld) -> Starlette:
    """The fake bridge over the fixture world, with the default token."""
    return make_app(fake_world)


# Auth and routing. Order follows HttpBridge.RouteAsync: auth, then routing.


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


async def test_a_wrong_bearer_beats_a_correct_legacy_header(app: Starlette) -> None:
    """`ExtractToken` returns the Bearer value and never looks at X-WB-Token."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://fake") as client:
        response = await client.post(
            "/cmd",
            json={"name": "get_world_state", "args": {}},
            headers={"Authorization": "Bearer wrong", "X-WB-Token": DEFAULT_TOKEN},
        )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHORIZED"


async def test_a_non_bearer_authorization_falls_back_to_the_legacy_header(
    app: Starlette,
) -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://fake") as client:
        response = await client.post(
            "/cmd",
            json={"name": "get_world_state", "args": {}},
            headers={"Authorization": DEFAULT_TOKEN, "X-WB-Token": DEFAULT_TOKEN},
        )
    assert response.status_code == 200


async def test_auth_runs_before_routing(app: Starlette) -> None:
    """An unknown path without a token is 401, not 404."""
    status, body = await get(app, "/no-such-route", token=None)
    assert status == 401
    assert body["error"]["code"] == "UNAUTHORIZED"


async def test_a_non_ascii_token_is_compared_as_utf8(app: Starlette, fake_world: FakeWorld) -> None:
    """Non-ASCII tokens get an answer, never a TypeError (L7).

    Header bytes reach the fake as latin-1 text, so a non-ASCII credential is
    a live possibility on both sides of the compare. Upstream compares
    strings and always answers; `hmac` refuses non-ASCII strings, so the fake
    encodes both sides to UTF-8 first.
    """

    async def send(asked_app: Starlette, credential: bytes) -> tuple[int, dict[str, Any]]:
        transport = httpx.ASGITransport(app=asked_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://fake") as client:
            response = await client.post(
                "/cmd",
                json={"name": "get_world_state", "args": {}},
                headers={"Authorization": b"Bearer " + credential},
            )
        return response.status_code, response.json()

    token = "tökën-ß"
    unicode_app = make_app(fake_world, token=token)
    # The right credential, as the header bytes it travels as.
    status, body = await send(unicode_app, token.encode("latin-1"))
    assert (status, body["ok"]) == (200, True)
    # A wrong non-ASCII credential is a wrong answer, not a crash.
    status, body = await send(unicode_app, "tökën-ẞ".encode())
    assert (status, body["error"]["code"]) == (401, "UNAUTHORIZED")
    # A non-ASCII credential against the default ASCII app likewise.
    status, body = await send(app, "tökën".encode())
    assert (status, body["error"]["code"]) == (401, "UNAUTHORIZED")


async def test_unknown_route_is_unknown_command_404(app: Starlette) -> None:
    status, body = await get(app, "/no-such-route")
    assert status == 404
    assert body["error"]["code"] == "UNKNOWN_COMMAND"


async def test_known_path_with_the_wrong_method_is_404(app: Starlette) -> None:
    status, body = await get(app, "/health", method="POST")
    assert status == 404
    assert body["error"]["code"] == "UNKNOWN_COMMAND"


# Envelopes and HTTP codes.


async def test_health_nests_the_payload_in_the_envelope(
    app: Starlette, fake_world: FakeWorld
) -> None:
    """`HealthCommand` is a normal command, so the envelope wraps its payload."""
    status, body = await get(app, "/health")
    assert status == 200
    assert body["ok"] is True
    assert body["tick"] == fake_world.tick
    result = body["result"]
    assert result["ok"] is True
    assert result["mod_version"] == "0.6.0"
    assert result["worldbox_version"] == "0.51.2"
    assert result["unity_version"] == "2022.3.60f1"
    assert result["tick"] == fake_world.tick
    assert result["enabled"] is True
    assert result["agent_count"] == 1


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
        "generate_world",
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


async def test_args_that_is_not_an_object_is_treated_as_empty(app: Starlette) -> None:
    """`body["args"] as JObject ?? new JObject()`: a list or a scalar is {}."""
    for raw_args in ([1, 2], "nonsense", 7, None):
        status, body = await post_raw(app, {"name": "get_world_state", "args": raw_args})
        assert status == 200, raw_args
        assert body["ok"] is True
        assert body["result"]["width"] == 96


async def test_a_missing_name_is_bad_args(app: Starlette) -> None:
    status, body = await post_raw(app, {"args": {}})
    assert status == 400
    assert body["error"]["code"] == "BAD_ARGS"


async def test_a_body_that_is_not_json_is_bad_args(app: Starlette) -> None:
    headers = {"Authorization": f"Bearer {DEFAULT_TOKEN}"}
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://fake") as client:
        response = await client.post(
            "/cmd", content=b"{ not json", headers={**headers, "Content-Type": "application/json"}
        )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "BAD_ARGS"


async def test_status_table_matches_upstream() -> None:
    assert STATUS_BY_CODE["UNAUTHORIZED"] == 401
    assert STATUS_BY_CODE["UNKNOWN_COMMAND"] == 404
    assert STATUS_BY_CODE["UNKNOWN_ASSET"] == 400
    assert STATUS_BY_CODE["OUT_OF_BOUNDS"] == 400
    assert STATUS_BY_CODE["BAD_ARGS"] == 400
    assert STATUS_BY_CODE["GAME_REJECTED"] == 422
    assert STATUS_BY_CODE["MAIN_THREAD_TIMEOUT"] == 504
    assert STATUS_BY_CODE["GAME_CRASH"] == 500
    assert STATUS_BY_CODE["INTERNAL"] == 500
    assert STATUS_BY_CODE["PERMISSION_DENIED"] == 403
    assert STATUS_BY_CODE["TURN_NOT_YOURS"] == 409


async def test_an_unmapped_error_code_is_500(tmp_path: Path) -> None:
    """The rejection switch's `_ => 500` arm, not a 400 by default."""
    package = _write_package(
        tmp_path,
        "odd_handlers",
        {
            "odd.py": """
                from fakes.fake_bridge import FakeBridgeError

                def handle(world, args):
                    raise FakeBridgeError("SOMETHING_NEW", "no mapping for me")

                HANDLERS = {"odd_command": handle}
                """
        },
    )
    odd_app = make_app(make_world(), package=package)
    status, body = await post(odd_app, "odd_command")
    assert status == 500
    assert body["error"]["code"] == "SOMETHING_NEW"


async def test_unexpected_handler_exception_is_game_crash(tmp_path: Path) -> None:
    package = _write_package(
        tmp_path,
        "crash_handlers",
        {
            "crash.py": """
                def explode(world, args):
                    raise RuntimeError("boom")

                HANDLERS = {"explode": explode}
                """
        },
    )
    crash_app = make_app(make_world(), package=package)
    status, body = await post(crash_app, "explode")
    assert status == 500
    assert body["error"]["code"] == "GAME_CRASH"
    assert body["error"]["exception"]["type"] == "RuntimeError"


async def test_a_crashed_handler_does_not_settle_a_pending_load(tmp_path: Path) -> None:
    """M1 carve-out: GAME_CRASH means a handler bug with half-mutated state.

    Every answered command settles a pending load, but a crash is not an
    answer: the world may be half-mutated, so the load waits for a command
    that finished cleanly.
    """
    package = _write_package(
        tmp_path,
        "crash_handlers",
        {
            "crash.py": """
                def explode(world, args):
                    raise RuntimeError("boom")

                HANDLERS = {"explode": explode}
                """,
            "poll.py": """
                def poll(world, args):
                    return {"seen": world.tick}

                HANDLERS = {"poll": poll}
                """,
        },
    )
    world = make_world()
    world.save("slow")
    world.load_latency_calls = 2
    crash_app = make_app(world, package=package)

    world.load("slow")
    assert world.is_pending_load() is True
    status, body = await post(crash_app, "explode")
    assert (status, body["error"]["code"]) == (500, "GAME_CRASH")
    # The crash settled nothing: both steps of the latency are still there.
    assert world.is_pending_load() is True
    # A command that answers cleanly settles, two steps to finish the load.
    status, body = await post(crash_app, "poll")
    assert (status, body["ok"]) == (200, True)
    assert world.is_pending_load() is True
    await post(crash_app, "poll")
    assert world.is_pending_load() is False
    assert world.is_playable is True


# Null keys. Upstream serialises with NullValueHandling.Ignore.


def test_strip_nulls_works_recursively() -> None:
    assert strip_nulls({"a": None, "b": {"c": None, "d": 1}, "e": [{"f": None, "g": 2}]}) == {
        "b": {"d": 1},
        "e": [{"g": 2}],
    }


async def test_upstream_results_omit_null_keys(app: Starlette, fake_world: FakeWorld) -> None:
    """A tile with no top decoration and an actor with no kingdom drop the key."""
    fake_world.add_actor("dragon", 40, 40)  # wild: no kingdom_id
    _, tile = await post(app, "get_tile", {"x": 20, "y": 20})
    assert fake_world.tile_at(20, 20)["top_id"] is None
    assert "top_id" not in tile["result"]

    _, actors = await post(app, "query_actors", {"race": "dragon"})
    item = actors["result"]["items"][0]
    assert "kingdom_id" not in item

    # The same handler keeps a key that does have a value.
    _, kingdom = await post(
        app, "get_tile", {"x": fake_world.cities[0].x, "y": fake_world.cities[0].y}
    )
    assert "tile_id" in kingdom["result"]


async def test_aigod_results_keep_explicit_nulls(app: Starlette, fake_world: FakeWorld) -> None:
    """CONTRACTS.md 1: `aigod_*` always emit every key, null where there is no value."""
    fake_world.world_loaded = False
    _, body = await post(app, "aigod_ping")
    assert "year" in body["result"]
    assert body["result"]["year"] is None


# Discovery.


def _write_package(base: Path, name: str, modules: dict[str, str]) -> Path:
    """Create a handler package at `base/name` with one file per entry."""
    package = base / name
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    for filename, source in modules.items():
        (package / filename).write_text(textwrap.dedent(source), encoding="utf-8")
    return package


def test_discovery_imports_the_real_package() -> None:
    found = discover_handlers()
    assert "get_world_state" in found.handlers
    assert "aigod_ping" in found.handlers
    assert found.schemas["query_actors"]["properties"]["limit"]["maximum"] == 5000
    assert found.modules == sorted(found.modules)
    assert all(module.startswith("fakes.handlers.") for module in found.modules)


async def test_discovery_reads_a_folder_path(tmp_path: Path) -> None:
    """A handler module created at test time is discovered by explicit path."""
    package = _write_package(
        tmp_path,
        "probe_handlers",
        {
            "shiny.py": """
                def handle(world, args):
                    world.ext["shiny"] = True
                    return {"shiny": True}

                HANDLERS = {"shiny_command": handle}
                SCHEMAS = {"shiny_command": {"type": "object", "properties": {}}}
                """,
            "_private.py": "HANDLERS = {'hidden': None}\n",
        },
    )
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


def test_import_path_leaves_no_module_behind(tmp_path: Path) -> None:
    """A file imported for discovery is not left in `sys.modules`."""
    import sys

    package = _write_package(
        tmp_path, "cleanup_handlers", {"probe.py": "HANDLERS = {'probe': lambda w, a: {}}\n"}
    )
    discover_handlers(package)
    leftovers = [key for key in sys.modules if key.startswith("aigod_fake_handlers_")]
    assert leftovers == []


def test_two_packages_may_use_the_same_module_filename(tmp_path: Path) -> None:
    """Cleaning up `sys.modules` is what stops the second import hitting the first."""
    first = _write_package(
        tmp_path / "one",
        "pkg",
        {"same.py": "HANDLERS = {'first_command': lambda w, a: {'from': 'one'}}\n"},
    )
    second = _write_package(
        tmp_path / "two",
        "pkg",
        {"same.py": "HANDLERS = {'second_command': lambda w, a: {'from': 'two'}}\n"},
    )
    assert list(discover_handlers(first).handlers) == ["first_command"]
    assert list(discover_handlers(second).handlers) == ["second_command"]
    assert list(discover_handlers(first).handlers) == ["first_command"]


def test_discovery_reads_a_dotted_package(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    package = _write_package(
        tmp_path, "dotted_handlers", {"only.py": "HANDLERS = {'only': lambda w, a: {}}\n"}
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    try:
        found = discover_handlers("dotted_handlers")
        assert list(found.handlers) == ["only"]
    finally:
        import sys

        for name in [key for key in sys.modules if key.startswith("dotted_handlers")]:
            del sys.modules[name]
        assert package.is_dir()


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
    import sys

    for name in [key for key in sys.modules if key.startswith("fakes.handlers.g_test_only")]:
        del sys.modules[name]


def test_duplicate_command_names_raise_at_startup(tmp_path: Path) -> None:
    package = _write_package(
        tmp_path,
        "dup_handlers",
        {
            "first.py": "HANDLERS = {'shared_command': lambda w, a: {}}\n",
            "second.py": "HANDLERS = {'shared_command': lambda w, a: {}}\n",
        },
    )
    with pytest.raises(DuplicateCommandError, match="shared_command"):
        discover_handlers(package)
    with pytest.raises(DuplicateCommandError):
        make_app(make_world(), package=package)


def test_schema_without_a_handler_raises_a_clear_error(tmp_path: Path) -> None:
    """An orphan is a registration mistake, not a duplicate; say which."""
    package = _write_package(
        tmp_path,
        "orphan_handlers",
        {"orphan.py": "HANDLERS = {}\nSCHEMAS = {'ghost_command': {'type': 'object'}}\n"},
    )
    with pytest.raises(OrphanCommandError, match="ghost_command"):
        discover_handlers(package)
    assert not issubclass(OrphanCommandError, DuplicateCommandError)


def test_commands_entry_without_a_handler_raises_a_clear_error(tmp_path: Path) -> None:
    package = _write_package(
        tmp_path,
        "orphan_meta_handlers",
        {"orphan.py": "COMMANDS = {'ghost_command': {'category': 'meta'}}\n"},
    )
    with pytest.raises(OrphanCommandError, match="ghost_command"):
        discover_handlers(package)


def test_wrong_export_shapes_are_reported(tmp_path: Path) -> None:
    package = _write_package(
        tmp_path, "bad_shape_handlers", {"bad.py": "HANDLERS = ['not-a-dict']\n"}
    )
    with pytest.raises(HandlerModuleError, match="HANDLERS"):
        discover_handlers(package)


def test_a_module_without_handlers_is_skipped(tmp_path: Path) -> None:
    """Helper modules with no HANDLERS do not stop discovery."""
    package = _write_package(
        tmp_path,
        "helper_handlers",
        {
            "helpers.py": "def tidy(value):\n    return value\n",
            "real.py": "HANDLERS = {'real_command': lambda w, a: {}}\n",
        },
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


# Read handlers, against the upstream shapes.


async def test_query_actors_pagination(app: Starlette) -> None:
    status, first = await post(app, "query_actors", {"limit": 10, "offset": 0})
    assert status == 200
    result = first["result"]
    assert set(result) == {
        "items",
        "matched",
        "returned",
        "offset",
        "limit",
        "total_scanned",
        "has_more",
    }
    assert result["matched"] == 40
    assert result["returned"] == 10
    assert result["total_scanned"] == 40
    assert result["limit"] == 10
    assert result["has_more"] is True

    _, last = await post(app, "query_actors", {"limit": 10, "offset": 30})
    assert last["result"]["returned"] == 10
    assert last["result"]["has_more"] is False

    _, past_end = await post(app, "query_actors", {"limit": 10, "offset": 40})
    assert past_end["result"]["returned"] == 0
    assert past_end["result"]["has_more"] is False

    _, exact = await post(app, "query_actors", {"limit": 40, "offset": 0})
    assert exact["result"]["returned"] == 40
    assert exact["result"]["has_more"] is False


async def test_query_actors_items_use_the_upstream_fields(app: Starlette) -> None:
    """`QueryActorsCommand` items are {name, asset_id, kingdom_id, x, y} and nothing more.

    `kingdom_id` is one of those fields; it is absent only when the actor has no
    kingdom, because the envelope drops null keys.
    """
    _, body = await post(app, "query_actors", {"limit": 3})
    for item in body["result"]["items"]:
        assert set(item) <= ACTOR_ITEM_SHAPE
        assert {"name", "asset_id", "x", "y"} <= set(item)
        assert isinstance(item["name"], str)
        assert isinstance(item["asset_id"], str)
        assert isinstance(item["x"], int)
        assert isinstance(item["y"], int)


async def test_query_actors_omits_the_kingdom_of_a_wild_actor(
    app: Starlette, fake_world: FakeWorld
) -> None:
    fake_world.add_actor("dragon", 40, 40)  # wild: kingdom_id is None
    _, body = await post(app, "query_actors", {"race": "dragon"})
    item = body["result"]["items"][0]
    assert "kingdom_id" not in item
    assert set(item) == ACTOR_ITEM_SHAPE - {"kingdom_id"}


async def test_query_actors_limit_is_clamped_not_rejected(app: Starlette) -> None:
    """`Math.Min(limit, MaxLimit)`: an over-large limit still answers."""
    status, body = await post(app, "query_actors", {"limit": 999999})
    assert status == 200
    assert body["result"]["limit"] == 5000
    assert body["result"]["returned"] == 40


async def test_query_actors_limit_zero_pages_nothing(app: Starlette) -> None:
    """`Math.Min(0, MaxLimit)` is 0, and `items.Count >= 0` stops at once."""
    status, body = await post(app, "query_actors", {"limit": 0})
    assert status == 200
    assert body["result"]["limit"] == 0
    assert body["result"]["returned"] == 0
    assert body["result"]["items"] == []
    # The matches are still counted, so the caller can page with a real limit.
    assert body["result"]["matched"] == 40
    assert body["result"]["has_more"] is True


async def test_query_actors_negative_offset_is_clamped_to_zero(app: Starlette) -> None:
    """`Math.Max(offset, 0)`."""
    status, body = await post(app, "query_actors", {"offset": -5})
    assert status == 200
    assert body["result"]["offset"] == 0
    assert body["result"]["returned"] == 40


async def test_query_actors_filters(app: Starlette, fake_world: FakeWorld) -> None:
    _, by_kingdom = await post(app, "query_actors", {"kingdom_id": 1})
    assert by_kingdom["result"]["matched"] == 10
    assert {item["kingdom_id"] for item in by_kingdom["result"]["items"]} == {1}
    assert {item["asset_id"] for item in by_kingdom["result"]["items"]} == {"human"}

    _, by_race = await post(app, "query_actors", {"race": "elf"})
    assert by_race["result"]["matched"] == 10

    # `alive` defaults to true, and every fixture actor is alive.
    fake_world.actors[0].alive = False
    _, alive = await post(app, "query_actors", {})
    _, everyone = await post(app, "query_actors", {"alive": False})
    assert alive["result"]["matched"] == 39
    # `alive: false` is "do not filter by alive", not "only dead" (`aliveOnly`).
    assert everyone["result"]["matched"] == 40
    assert fake_world.actors[0].name in {item["name"] for item in everyone["result"]["items"]}


async def test_query_actors_rect_is_half_open(app: Starlette, fake_world: FakeWorld) -> None:
    """`x + w` and `y + h` are exclusive, as `QueryActorsCommand` compares them."""
    target = fake_world.actors[0]
    # A 1x1 rect on the actor's own tile includes it.
    _, inside = await post(
        app, "query_actors", {"in_rect": {"x": target.x, "y": target.y, "w": 1, "h": 1}}
    )
    assert target.name in {item["name"] for item in inside["result"]["items"]}

    # A rect starting on the tile with zero size excludes it.
    _, edge = await post(
        app, "query_actors", {"in_rect": {"x": target.x, "y": target.y, "w": 0, "h": 0}}
    )
    assert target.name not in {item["name"] for item in edge["result"]["items"]}

    # Every returned actor is inside [x, x + w) x [y, y + h).
    _, window = await post(
        app, "query_actors", {"in_rect": {"x": 10, "y": 10, "w": 30, "h": 30}, "limit": 500}
    )
    for item in window["result"]["items"]:
        assert 10 <= item["x"] < 40
        assert 10 <= item["y"] < 40


async def test_a_partial_rect_does_not_filter(app: Starlette) -> None:
    """All four corners must be present; upstream skips the filter otherwise."""
    _, body = await post(app, "query_actors", {"in_rect": {"x": 0, "y": 0}})
    assert body["result"]["matched"] == 40

    _, empty = await post(app, "query_actors", {"in_rect": {}})
    assert empty["result"]["matched"] == 40

    status, body = await post(app, "query_actors", {"in_rect": "not-an-object"})
    assert status == 400
    assert body["error"]["code"] == "BAD_ARGS"


async def test_get_world_state_shape(app: Starlette) -> None:
    status, body = await post(app, "get_world_state")
    assert status == 200
    assert set(body["result"]) == WORLD_STATE_SHAPE


async def test_list_kingdoms_and_cities(app: Starlette) -> None:
    _, kingdoms = await post(app, "list_kingdoms")
    assert kingdoms["result"]["count"] == 4
    names = {item["name"] for item in kingdoms["result"]["items"]}
    assert len(names) == 4
    assert all(item["king_name"] for item in kingdoms["result"]["items"])
    for item in kingdoms["result"]["items"]:
        assert set(item) == KINGDOM_ITEM_SHAPE

    _, cities = await post(app, "list_cities", {"kingdom_id": 2})
    assert cities["result"]["count"] == 2
    assert {item["kingdom_id"] for item in cities["result"]["items"]} == {2}
    for item in cities["result"]["items"]:
        assert set(item) == CITY_ITEM_SHAPE


async def test_a_kingdom_with_no_king_omits_the_key(app: Starlette, fake_world: FakeWorld) -> None:
    """`king_name` is null upstream when the kingdom has no king, and nulls drop."""
    fake_world.kingdoms[0].king_actor_id = None
    _, body = await post(app, "list_kingdoms")
    item = next(entry for entry in body["result"]["items"] if entry["id"] == 1)
    assert "king_name" not in item
    assert item["wild"] is False


async def test_get_tile_and_actors_on_it(app: Starlette, fake_world: FakeWorld) -> None:
    actor = fake_world.actors[0]
    status, body = await post(app, "get_tile", {"x": actor.x, "y": actor.y})
    assert status == 200
    # `top_id` is absent when the tile has no decoration, because nulls are dropped.
    assert set(body["result"]) <= TILE_SHAPE
    assert TILE_SHAPE - {"top_id"} <= set(body["result"])
    assert body["result"]["actor_count"] >= 1
    assert actor.name in body["result"]["actors"]


async def test_screenshot_shape(app: Starlette) -> None:
    status, body = await post(app, "screenshot", {"max_dimension": 64, "format": "jpg"})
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
    assert result["format"] == "jpg"
    assert result["width"] == 64
    assert result["height"] == 64
    assert result["quality"] == 80
    assert result["bytes"] > 0
    assert len(result["base64"]) > 0


async def test_screenshot_png_omits_the_quality_key(app: Starlette) -> None:
    """Upstream sends `quality: null` for png, and nulls never reach the wire."""
    status, body = await post(app, "screenshot", {"max_dimension": 32, "format": "png"})
    assert status == 200
    assert body["result"]["format"] == "png"
    assert "quality" not in body["result"]


async def test_screenshot_works_without_a_world(app: Starlette, fake_world: FakeWorld) -> None:
    """`ScreenCapture` reads the game window, which exists before a world does."""
    fake_world.world_loaded = False
    status, body = await post(app, "screenshot", {"max_dimension": 64})
    assert status == 200
    assert body["result"]["source_width"] == 1920
    assert body["result"]["width"] == 64


async def test_screenshot_format_is_normalised_and_quality_clamped(app: Starlette) -> None:
    """`ScreenshotScaler.NormalizeFormat` / `ClampQuality`."""
    _, jpeg = await post(app, "screenshot", {"format": "JPEG", "max_dimension": 32})
    assert jpeg["result"]["format"] == "jpg"
    _, loud = await post(app, "screenshot", {"quality": 500, "max_dimension": 32})
    assert loud["result"]["quality"] == 100
    _, quiet = await post(app, "screenshot", {"quality": 0, "max_dimension": 32})
    assert quiet["result"]["quality"] == 1
    status, body = await post(app, "screenshot", {"format": "gif"})
    assert status == 400
    assert body["error"]["code"] == "BAD_ARGS"


# Action handlers, against the upstream shapes.


async def test_invoke_power_logs_and_returns_click_shape(
    app: Starlette, fake_world: FakeWorld
) -> None:
    status, body = await post(app, "invoke_power", {"power_id": "bless", "x": 12, "y": 13})
    assert status == 200
    assert body["result"] == {
        "power_id": "bless",
        "x": 12,
        "y": 13,
        "accepted": True,
        "via": "click_action",
    }
    assert fake_world.power_log[-1]["name"] == "invoke_power"
    assert fake_world.power_log[-1]["args"] == {"power_id": "bless", "x": 12, "y": 13}


async def test_invoke_power_with_radius(app: Starlette) -> None:
    """`PowerDelegateSelector`: an explicit radius picks the brush delegate."""
    _, brushed = await post(
        app, "invoke_power", {"power_id": "rain", "x": 20, "y": 20, "radius": 4}
    )
    assert set(brushed["result"]) == {
        "power_id",
        "x",
        "y",
        "accepted",
        "via",
        "radius",
        "brush",
    }
    assert brushed["result"]["via"] == "click_brush_action"
    assert brushed["result"]["radius"] == 4
    assert brushed["result"]["brush"] == "circ_4"


async def test_invoke_power_explicit_pulses_of_one_is_the_single_pulse_shape(
    app: Starlette,
) -> None:
    """`pulses: 1` passes the range check and takes the single-pulse path."""
    status, body = await post(
        app, "invoke_power", {"power_id": "rain", "x": 20, "y": 20, "pulses": 1}
    )
    assert status == 200
    assert body["result"]["accepted"] is True
    assert "pulses" not in body["result"]


async def test_invoke_power_multi_pulse_shape(app: Starlette) -> None:
    _, pulsed = await post(
        app,
        "invoke_power",
        {"power_id": "rain", "x": 20, "y": 20, "pulses": 30, "x2": 30, "y2": 40, "radius": 3},
    )
    result = pulsed["result"]
    assert "accepted" not in result
    assert result["pulses"] == 30
    assert result["pulses_applied"] == 30
    assert result["accepted_count"] == 30
    assert result["via"] == "click_brush_action"
    assert result["x2"] == 30
    assert result["y2"] == 40
    assert result["radius"] == 3
    assert result["brush"] == "circ_3"
    # Every pulse ran to completion, so upstream would not set `stopped`.
    assert "stopped" not in result


@pytest.mark.parametrize(
    ("args", "code"),
    [
        # x/y are required before anything else (InvokePowerCommand.ExecuteAsync
        # reads them before it resolves the power id), so a missing coordinate
        # is BAD_ARGS even with an unknown power.
        ({"power_id": "nope"}, "BAD_ARGS"),
        ({"power_id": "nope", "x": 1}, "BAD_ARGS"),
        # radius out of range is BAD_ARGS, even with an unknown power id.
        ({"power_id": "nope", "x": 1, "y": 1, "radius": 0}, "BAD_ARGS"),
        ({"power_id": "nope", "x": 1, "y": 1, "radius": 51}, "BAD_ARGS"),
        ({"power_id": "nope", "x": 1, "y": 1, "pulses": 0}, "BAD_ARGS"),
        ({"power_id": "nope", "x": 1, "y": 1, "pulses": 201}, "BAD_ARGS"),
        # x2 without y2.
        ({"power_id": "rain", "x": 1, "y": 1, "pulses": 2, "x2": 2}, "BAD_ARGS"),
        ({"power_id": "rain", "x": 1, "y": 1, "pulses": 2, "y2": 2}, "BAD_ARGS"),
        # a drag needs more than one pulse.
        ({"power_id": "rain", "x": 1, "y": 1, "x2": 2, "y2": 2}, "BAD_ARGS"),
        # a toggle cannot repeat.
        ({"power_id": "madness", "x": 1, "y": 1, "pulses": 2}, "BAD_ARGS"),
        # the power id resolves after the argument checks.
        ({"power_id": "nope", "x": 1, "y": 1}, "UNKNOWN_ASSET"),
        # the map ends at 96.
        ({"power_id": "rain", "x": 96, "y": 1}, "OUT_OF_BOUNDS"),
        ({"power_id": "rain", "x": 1, "y": 1, "pulses": 2, "x2": 96, "y2": 2}, "OUT_OF_BOUNDS"),
    ],
)
async def test_invoke_power_validation_order(
    app: Starlette, args: dict[str, Any], code: str
) -> None:
    status, body = await post(app, "invoke_power", args)
    assert (status, body["error"]["code"]) == (
        422 if code == "GAME_REJECTED" else 400,
        code,
    )


def test_the_five_via_names_match_upstream() -> None:
    """L8: the five `via` values are InvokePowerCommand's delegate switch verbatim."""
    from fakes.handlers.upstream_action import (
        BRUSH_VIA,
        CLICK_VIA,
        POWER_BRUSH_VIA,
        POWER_CLICK_VIA,
        TOGGLE_VIA,
    )

    assert (CLICK_VIA, POWER_CLICK_VIA, BRUSH_VIA, POWER_BRUSH_VIA, TOGGLE_VIA) == (
        "click_action",
        "click_power_action",
        "click_brush_action",
        "click_power_brush_action",
        "toggle_action",
    )


async def test_invoke_power_radius_on_a_plain_power_is_game_rejected(app: Starlette) -> None:
    status, body = await post(
        app, "invoke_power", {"power_id": "bomb", "x": 20, "y": 20, "radius": 3}
    )
    assert status == 422
    assert body["error"]["code"] == "GAME_REJECTED"


async def test_invoke_power_mouse_power_is_game_rejected(app: Starlette) -> None:
    status, body = await post(app, "invoke_power", {"power_id": "finger", "x": 20, "y": 20})
    assert status == 422
    assert body["error"]["code"] == "GAME_REJECTED"


async def test_invoke_power_toggle_flips_state(app: Starlette, fake_world: FakeWorld) -> None:
    _, first = await post(app, "invoke_power", {"power_id": "madness", "x": 5, "y": 5})
    assert first["result"]["via"] == "toggle_action"
    toggles = fake_world.ext["upstream_action"]["toggles"]
    assert toggles["madness"] is True
    await post(app, "invoke_power", {"power_id": "madness", "x": 5, "y": 5})
    assert toggles["madness"] is False


async def test_spawn_returns_names(app: Starlette, fake_world: FakeWorld) -> None:
    """`SpawnCommand` returns the new actors' names, not their ids."""
    before = len(fake_world.actors)
    status, body = await post(app, "spawn", {"entity_id": "dragon", "x": 40, "y": 40, "count": 3})
    assert status == 200
    result = body["result"]
    assert set(result) == {"entity_id", "x", "y", "requested", "spawned", "failed", "names"}
    assert result["spawned"] == 3
    assert result["failed"] == 0
    assert len(result["names"]) == 3
    assert all(isinstance(name, str) and name for name in result["names"])
    assert result["names"] == [actor.name for actor in fake_world.actors[before:]]
    assert len(fake_world.actors) == before + 3
    assert fake_world.power_log[-1]["name"] == "spawn"


async def test_spawn_all_refused_is_game_rejected(app: Starlette, fake_world: FakeWorld) -> None:
    """A land animal on water fails every attempt, and upstream raises 422."""
    before = len(fake_world.actors)
    status, body = await post(app, "spawn", {"entity_id": "human", "x": 0, "y": 0})
    assert status == 422
    assert body["error"]["code"] == "GAME_REJECTED"
    assert "refused all 1" in body["error"]["message"]
    assert len(fake_world.actors) == before


async def test_a_refused_spawn_is_not_in_the_log(app: Starlette, fake_world: FakeWorld) -> None:
    """`power_log` records only accepted calls; a refusal leaves no trace (L2).

    A refused call changed nothing, so it must not advance the tick either.
    """
    before_log = list(fake_world.power_log)
    before_tick = fake_world.tick
    status, body = await post(app, "spawn", {"entity_id": "human", "x": 0, "y": 0})
    assert (status, body["error"]["code"]) == (422, "GAME_REJECTED")
    assert fake_world.power_log == before_log
    assert fake_world.tick == before_tick


async def test_spawn_a_water_actor_on_water(app: Starlette, fake_world: FakeWorld) -> None:
    status, body = await post(app, "spawn", {"entity_id": "kraken", "x": 0, "y": 0})
    assert status == 200
    assert body["result"]["spawned"] == 1


async def test_spawn_count_is_bounded(app: Starlette) -> None:
    """`SpawnCommand` check order: the count bounds come before the asset lookup."""
    status, body = await post(app, "spawn", {"entity_id": "wolf", "x": 40, "y": 40, "count": 101})
    assert status == 400
    assert body["error"]["code"] == "BAD_ARGS"
    # A bad count is reported before the unknown asset that follows it.
    status, body = await post(app, "spawn", {"entity_id": "nope", "x": 40, "y": 40, "count": 0})
    assert status == 400
    assert body["error"]["code"] == "BAD_ARGS"
    assert "count" in body["error"]["message"]


async def test_paint_tile_paints_a_disc(app: Starlette, fake_world: FakeWorld) -> None:
    status, body = await post(
        app, "paint_tile", {"x": 30, "y": 30, "tile_id": "lava0", "radius": 2}
    )
    assert status == 200
    assert body["result"] == {
        "center": {"x": 30, "y": 30},
        "radius": 2,
        "tile_id": "lava0",
        "painted": 13,
        "skipped": 0,
    }
    assert fake_world.tile_at(30, 30)["tile_id"] == "lava0"
    assert fake_world.tile_at(32, 30)["tile_id"] == "lava0"
    assert fake_world.tile_at(33, 30)["tile_id"] != "lava0"


async def test_paint_tile_out_of_bounds_centre_skips_every_cell(app: Starlette) -> None:
    """`PaintTileCommand`: an off-map centre is not an error, all cells skip."""
    status, body = await post(app, "paint_tile", {"x": 200, "y": 200, "tile_id": "sand"})
    assert status == 200
    assert body["result"]["painted"] == 0
    assert body["result"]["skipped"] == 1
    assert body["result"]["center"] == {"x": 200, "y": 200}


async def test_paint_tile_reports_skipped_edge_cells(app: Starlette) -> None:
    status, body = await post(
        app, "paint_tile", {"x": 0, "y": 0, "top_id": "top_rock", "radius": 1}
    )
    assert status == 200
    assert body["result"]["painted"] == 3
    assert body["result"]["skipped"] == 2


async def test_paint_tile_needs_a_tile_id(app: Starlette) -> None:
    status, body = await post(app, "paint_tile", {"x": 30, "y": 30})
    assert status == 400
    assert body["error"]["code"] == "BAD_ARGS"


# Control handlers.


async def test_pause_resume_and_speed(app: Starlette, fake_world: FakeWorld) -> None:
    _, paused = await post(app, "pause")
    assert paused["result"] == {"previous_paused": False, "paused": True}
    assert fake_world.paused is True

    _, resumed = await post(app, "resume")
    assert resumed["result"] == {"previous_paused": True, "paused": False}
    assert fake_world.paused is False

    _, speed = await post(app, "set_speed", {"speed_id": "x10"})
    assert speed["result"] == {"speed_id": "x10", "multiplier": 10.0, "previous": "x1"}
    assert fake_world.speed_id == "x10"


async def test_unknown_speed_lists_valid_ids_in_the_message(app: Starlette) -> None:
    """`SetSpeedCommand`: every id in the message, only the closest in did_you_mean."""
    status, body = await post(app, "set_speed", {"speed_id": "x99"})
    assert status == 400
    error = body["error"]
    assert error["code"] == "UNKNOWN_ASSET"
    assert "x1" in error["message"]
    assert "x40" in error["message"]
    assert len(error["did_you_mean"]) == 5
    assert len(error["message"]) > len(", ".join(error["did_you_mean"]))


async def test_save_and_load_world_round_trip(app: Starlette, fake_world: FakeWorld) -> None:
    await post(app, "invoke_power", {"power_id": "meteorite", "x": 40, "y": 40})
    status, saved = await post(app, "save_world", {"folder": "save1"})
    assert status == 200
    assert saved["result"] == {
        "saved": True,
        "folder": "save1",
        "path": "/saves/save1",
        "compressed": True,
    }
    assert "save1" in fake_world.saves

    await post(app, "pause")
    assert fake_world.paused is True
    status, loaded = await post(app, "load_world", {"path": saved["result"]["path"]})
    assert status == 200
    assert loaded["result"] == {
        "scheduled": True,
        "bytes": fake_world.save_bytes["save1"],
        "source": "path",
        "path": "/saves/save1",
        "note": "Load runs asynchronously. Poll get_world_state until tick advances.",
    }
    assert loaded["result"]["bytes"] > 0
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
    assert [entry["args"]["power_id"] for entry in fake_world.power_log] == ["meteorite", "bless"]


async def test_save_world_needs_a_folder(app: Starlette) -> None:
    status, body = await post(app, "save_world", {})
    assert status == 400
    assert body["error"]["code"] == "BAD_ARGS"


async def test_save_world_validates_the_folder_before_the_world(
    app: Starlette, fake_world: FakeWorld
) -> None:
    """`SavePathResolver` runs first, so a bad folder is BAD_ARGS without a world."""
    fake_world.world_loaded = False
    for folder in ("../escape", "", "   "):
        status, body = await post(app, "save_world", {"folder": folder})
        assert (status, body["error"]["code"]) == (400, "BAD_ARGS"), folder
    # A good folder with no world is the world check instead.
    status, body = await post(app, "save_world", {"folder": "fine"})
    assert (status, body["error"]["code"]) == (422, "GAME_REJECTED")


async def test_save_world_accepts_a_path_and_keeps_the_folder_it_was_given(
    app: Starlette,
) -> None:
    status, body = await post(app, "save_world", {"folder": "/saves/named-slot"})
    assert status == 200
    assert body["result"]["folder"] == "/saves/named-slot"
    assert body["result"]["path"] == "/saves/named-slot"


async def test_a_long_folder_is_not_rejected_on_length(app: Starlette) -> None:
    """L5: upstream's ArgsSchema has no maxLength on `folder`; neither does the fake."""
    folder = "f" * 300
    status, body = await post(app, "save_world", {"folder": folder})
    assert status == 200
    assert body["result"]["path"] == f"/saves/{folder}"


async def test_reads_do_not_advance_the_tick(app: Starlette, fake_world: FakeWorld) -> None:
    """`get_world_state.tick` must stay still unless something changes."""
    before = fake_world.tick
    await post(app, "get_world_state")
    await post(app, "query_actors", {})
    await post(app, "aigod_world_time")
    assert fake_world.tick == before
    await post(app, "pause")
    assert fake_world.tick == before + 1


async def test_load_reports_the_size_of_the_save_it_read(
    app: Starlette, fake_world: FakeWorld
) -> None:
    """Upstream reports `data.Length`: what it read on each branch.

    The path branch read the save file (the size save_world wrote); the bytes
    branch hands the game the decoded payload, so it reports that length
    (LoadWorldCommand.cs: `bytes = data.Length`).
    """
    await post(app, "save_world", {"folder": "sized"})
    recorded = fake_world.save_bytes["sized"]
    assert recorded > 0

    _, by_path = await post(app, "load_world", {"path": "/saves/sized"})
    assert by_path["result"]["bytes"] == recorded
    assert by_path["result"]["path"] == "/saves/sized"

    payload = base64.b64encode(b"sized").decode("ascii")
    _, by_bytes = await post(app, "load_world", {"bytes_b64": payload})
    assert by_bytes["result"]["bytes"] == len(b"sized")
    # A different snapshot has a different size, so the number is not a constant.
    await post(app, "generate_world", {})
    await post(app, "save_world", {"folder": "sized"})
    assert fake_world.save_bytes["sized"] != recorded


async def test_load_unknown_save_uses_the_not_found_convention(app: Starlette) -> None:
    """CONTRACTS.md 1: a missing object is BAD_ARGS with `<kind> <id> not found`."""
    status, body = await post(app, "load_world", {"path": "save9"})
    assert status == 400
    assert body["error"]["code"] == "BAD_ARGS"
    assert body["error"]["message"] == "save save9 not found"


async def test_load_world_from_bytes_b64(app: Starlette, fake_world: FakeWorld) -> None:
    await post(app, "save_world", {"folder": "save2"})
    await post(app, "pause")
    payload = base64.b64encode(b"save2").decode("ascii")
    status, body = await post(app, "load_world", {"bytes_b64": payload})
    assert status == 200
    assert body["result"]["source"] == "bytes_b64"
    assert body["result"]["bytes"] == len(b"save2")
    assert body["result"]["scheduled"] is True
    # The payload decodes to the save name, so the response names the same
    # /saves file a load by path would have read.
    assert body["result"]["path"] == "/saves/save2"
    assert fake_world.paused is False
    assert (await post(app, "load_world", {"bytes_b64": "not-base64"}))[0] == 400


async def test_load_world_needs_a_path_or_bytes(app: Starlette) -> None:
    status, body = await post(app, "load_world", {})
    assert status == 400
    assert body["error"]["code"] == "BAD_ARGS"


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
    assert body["result"]["world_loading"] is False


# generate_world.


async def test_generate_world_wipes_and_resizes(app: Starlette, fake_world: FakeWorld) -> None:
    status, body = await post(app, "generate_world", {"zone_x": 4, "zone_y": 3})
    assert status == 200
    assert body["result"]["scheduled"] is True
    assert body["result"]["zone_x"] == 4
    assert body["result"]["zone_y"] == 3
    assert fake_world.width == 4 * 64
    assert fake_world.height == 3 * 64
    assert fake_world.kingdoms == []
    assert fake_world.cities == []
    assert fake_world.actors == []
    assert fake_world.terrain == {}

    _, state = await post(app, "get_world_state")
    assert state["result"]["width"] == 256
    assert state["result"]["height"] == 192
    assert state["result"]["population_alive"] == 0


async def test_generate_world_without_zones_keeps_the_size(
    app: Starlette, fake_world: FakeWorld
) -> None:
    await post(app, "generate_world", {})
    assert (fake_world.width, fake_world.height) == (96, 96)
    assert fake_world.actors == []


@pytest.mark.parametrize("zone", [1, 17, 0])
async def test_generate_world_zone_is_bounded(app: Starlette, zone: int) -> None:
    status, body = await post(app, "generate_world", {"zone_x": zone, "zone_y": 4})
    assert status == 400
    assert body["error"]["code"] == "BAD_ARGS"


async def test_generate_world_is_deterministic(fake_world: FakeWorld) -> None:
    """The rebuilt map comes from the seed, so two generates match tile for tile."""
    fake_world.generate(width=128, height=128)
    first = {(x, y): fake_world.tile_at(x, y) for x in range(0, 128, 7) for y in range(0, 128, 11)}
    fake_world.generate(width=128, height=128)
    second = {(x, y): fake_world.tile_at(x, y) for x in range(0, 128, 7) for y in range(0, 128, 11)}
    assert first == second


# The event ring, the save/load defect, and load latency.


def test_event_seqs_are_monotonic_across_an_older_load() -> None:
    """`seq` keeps rising across a world load (CONTRACTS.md 2.2)."""
    world = make_world(seed=1)
    world.save("older")
    seqs_before = [event.seq for event in world.event_ring]
    assert seqs_before == list(range(1, len(seqs_before) + 1))

    world.advance(3)
    seqs_after = [event.seq for event in world.event_ring]
    assert seqs_after[: len(seqs_before)] == seqs_before
    newest_before_load = seqs_after[-1]

    world.load("older")
    seqs = [event.seq for event in world.event_ring]
    assert seqs == list(range(1, len(seqs) + 1))
    assert seqs[-1] == newest_before_load + 1
    # The restored year comes from the save, the seq does not.
    assert world.event_ring[-1].seq > newest_before_load


def test_world_replaced_appears_once_per_load() -> None:
    world = make_world(seed=1)
    world.save("one")
    assert not [e for e in world.event_ring if e.asset_id == "aigod_world_loaded"]

    world.load("one")
    loaded = [e for e in world.event_ring if e.asset_id == "aigod_world_loaded"]
    assert len(loaded) == 1

    world.load("one")
    loaded = [e for e in world.event_ring if e.asset_id == "aigod_world_loaded"]
    assert len(loaded) == 2


def test_world_loaded_event_carries_the_post_restore_clock() -> None:
    world = make_world(seed=1)
    world.advance(5)
    world.save("year6")
    world.advance(10)
    assert world.year == 16
    world.load("year6")
    assert world.year == 6
    assert world.game_time == 300.0
    event = world.event_ring[-1]
    assert event.asset_id == "aigod_world_loaded"
    assert event.year == 6
    assert event.game_time == 300.0


def test_generate_adds_one_world_loaded_event() -> None:
    world = make_world(seed=1)
    world.generate(width=64, height=64)
    loaded = [e for e in world.event_ring if e.asset_id == "aigod_world_loaded"]
    assert len(loaded) == 1
    assert loaded[0].year == 1
    assert loaded[0].game_time == 0.0


async def test_every_load_path_replaces_the_world(app: Starlette, fake_world: FakeWorld) -> None:
    """Load by path, load by bytes, generate and world.load all announce once."""
    await post(app, "save_world", {"folder": "snap"})
    world_loaded = lambda: [  # noqa: E731 - a tiny counter, clearer inline
        event for event in fake_world.event_ring if event.asset_id == "aigod_world_loaded"
    ]
    assert world_loaded() == []

    await post(app, "load_world", {"path": "/saves/snap"})
    assert len(world_loaded()) == 1

    payload = base64.b64encode(b"snap").decode("ascii")
    await post(app, "load_world", {"bytes_b64": payload})
    assert len(world_loaded()) == 2

    await post(app, "generate_world", {})
    assert len(world_loaded()) == 3

    fake_world.load("snap")
    assert len(world_loaded()) == 4


def test_event_ring_keeps_the_last_5000_and_reports_the_first_retained_seq() -> None:
    world = FakeWorld()
    assert world.first_retained_seq is None
    for index in range(EVENT_RING_CAPACITY + 200):
        world.add_event("kingdom_new", special1=f"k{index}")
    assert len(world.event_ring) == EVENT_RING_CAPACITY
    assert world.first_retained_seq == 201
    assert world.event_ring[-1].seq == EVENT_RING_CAPACITY + 200
    assert world.next_seq == EVENT_RING_CAPACITY + 201


def test_the_cap_holds_across_loads() -> None:
    """The ring is bridge-side state, so a load neither trims nor renumbers it."""
    world = FakeWorld()
    world.save("empty")
    for index in range(EVENT_RING_CAPACITY + 5):
        world.add_event("kingdom_new", special1=f"k{index}")
    next_seq_before = world.next_seq
    first_before = world.first_retained_seq
    world.load("empty")
    # The load appended one event, so the oldest one fell off the front.
    assert len(world.event_ring) == EVENT_RING_CAPACITY
    assert world.first_retained_seq == (first_before or 0) + 1
    assert world.next_seq == next_seq_before + 1


def test_event_ring_is_not_part_of_a_snapshot() -> None:
    world = make_world(seed=1)
    state = world.snapshot()
    assert "event_ring" not in state
    assert "next_seq" not in state
    assert "tick" not in state
    assert "power_log" not in state


def test_saved_ext_keys_are_saved_and_restored() -> None:
    world = make_world(seed=1)
    world.saved_ext_keys = {"markers"}
    world.ext["markers"] = {"shrine": (10, 10)}
    world.ext["bridge_only"] = 1
    state = world.snapshot()
    assert state["ext"] == {"markers": {"shrine": (10, 10)}}

    world.ext["markers"] = {"shrine": (99, 99)}
    world.ext["bridge_only"] = 2
    world.restore(state)
    assert world.ext["markers"] == {"shrine": (10, 10)}
    # A key outside the set is bridge-side: it survives the load.
    assert world.ext["bridge_only"] == 2


def test_an_ext_key_opted_in_after_the_save_is_dropped_by_the_load() -> None:
    """The load drops an opted-in key the snapshot lacks.

    A key in `saved_ext_keys` models saved world data. Loading an older save
    must not keep the newer live value as a ghost in the restored world, so a
    key the snapshot carries no value for is popped; only bridge-side keys
    (outside `saved_ext_keys`) survive a load.
    """
    world = make_world(seed=1)
    world.save("early")
    world.saved_ext_keys = {"later"}
    world.ext["later"] = "live value"
    world.load("early")
    assert "later" not in world.ext


def test_a_generate_pops_every_saved_ext_key() -> None:
    """A generated world is empty, so no saved-world handler state survives it."""
    world = make_world(seed=1)
    world.saved_ext_keys = {"markers"}
    world.ext["markers"] = {"shrine": (10, 10)}
    world.ext["bridge_only"] = 1
    world.generate()
    assert "markers" not in world.ext
    # Bridge-side state is not world state, so it survives the generate.
    assert world.ext["bridge_only"] == 1


def test_ext_is_empty_in_a_snapshot_by_default() -> None:
    world = make_world(seed=1)
    world.ext["scratch"] = "value"
    assert world.snapshot()["ext"] == {}


def test_render_save_serialises_set_bytes_and_datetime() -> None:
    """M4: handler state that is not plain JSON still saves.

    `json.dumps` gets a `default=`: sets and frozensets become sorted lists,
    bytes become hex, a datetime becomes isoformat, anything else repr, so an
    opted-in ext key holding them cannot crash the save.
    """
    import json

    from fakes.fake_world import render_save

    world = make_world(seed=1)
    world.saved_ext_keys = {"weird"}
    world.ext["weird"] = {
        "tags": {"beta", "alpha"},
        "frozen": frozenset({"b", "a"}),
        "blob": b"\x00\xff",
        "at": datetime(2024, 5, 4, 3, 2, 1),
    }
    world.save("odd")  # renders the snapshot; before the fix this raised TypeError
    assert world.save_bytes["odd"] > 0
    weird = json.loads(render_save(world.saves["odd"]))["ext"]["weird"]
    assert weird["tags"] == ["alpha", "beta"]
    assert weird["frozen"] == ["a", "b"]
    assert weird["blob"] == "00ff"
    assert weird["at"] == "2024-05-04T03:02:01"


def test_a_load_of_an_older_save_leaves_a_bridge_note_in_place() -> None:
    """The upstream_control bytes note is bridge-side, so it outlives a load."""
    world = make_world(seed=1)
    world.ext["upstream_control"] = {"bytes": "abc"}
    world.save("one")
    world.ext["upstream_control"] = {"bytes": "def"}
    world.load("one")
    assert world.ext["upstream_control"] == {"bytes": "def"}


async def test_a_latent_load_keeps_no_world_rules_until_it_finishes(
    app: Starlette, fake_world: FakeWorld
) -> None:
    """`load_latency_calls` models the async load; every command steps it.

    The command that scheduled the load does not count against it, and no
    command can leave a hub waiting forever: the polling reads settle the
    load themselves, and the bridge settles every other command, rejections
    included (retrying GAME_REJECTED is a documented wait pattern).
    """
    await post(app, "save_world", {"folder": "slow"})
    fake_world.load_latency_calls = 5

    status, loaded = await post(app, "load_world", {"path": "/saves/slow"})
    assert status == 200
    assert loaded["result"]["scheduled"] is True
    assert fake_world.loading is True
    assert fake_world.is_playable is False
    # The knob is configuration, not a countdown: it stays, and a new load
    # resets the countdown to it. The scheduling command does not settle.
    assert fake_world.load_latency_calls == 5
    assert fake_world.is_pending_load() is True
    # CONTRACTS.md 2.2: the loaded event is already in the ring, before the
    # world is playable.
    loaded_events = [e for e in fake_world.event_ring if e.asset_id == "aigod_world_loaded"]
    assert len(loaded_events) == 1

    # While loading: state reads answer zeros, a tile read is out of bounds.
    _, state = await post(app, "get_world_state")
    assert state["result"]["width"] == 0
    assert state["result"]["population_alive"] == 0
    assert fake_world.is_pending_load() is True
    status, tile = await post(app, "get_tile", {"x": 10, "y": 10})
    assert (status, tile["error"]["code"]) == (400, "OUT_OF_BOUNDS")
    assert fake_world.is_pending_load() is True
    # aigod_world_time rejects, and the rejection still settles the load.
    status, rejected = await post(app, "aigod_world_time")
    assert (status, rejected["error"]["code"]) == (422, "GAME_REJECTED")
    assert fake_world.is_pending_load() is True
    # Any other command settles too, not only the polling reads.
    status, paused = await post(app, "pause")
    assert status == 200
    assert paused["result"]["paused"] is True
    assert fake_world.is_pending_load() is True
    # get_ui_state is the other documented poll; it answers "still loading"
    # and its settle applies the load (one command of latency was left).
    _, ui = await post(app, "get_ui_state")
    assert ui["result"]["world_loading"] is True
    assert fake_world.loading is False
    assert fake_world.is_playable is True
    assert fake_world.is_pending_load() is False

    _, ready = await post(app, "get_world_state")
    assert ready["result"]["width"] == 96
    # Exactly one loaded event: the apply after the countdown adds none.
    loaded_events = [e for e in fake_world.event_ring if e.asset_id == "aigod_world_loaded"]
    assert len(loaded_events) == 1


async def test_ping_polling_settles_a_pending_load(app: Starlette, fake_world: FakeWorld) -> None:
    """A hub that polls aigod_ping until the world loads terminates.

    CONTRACTS.md 2.2 names aigod_ping as the wait command, so ping settles a
    load in flight; before the fix only the two state reads did, and a hub
    polling ping waited forever.
    """
    await post(app, "save_world", {"folder": "slow"})
    fake_world.load_latency_calls = 2
    await post(app, "load_world", {"path": "/saves/slow"})
    seen = []
    for _ in range(10):
        _, ping = await post(app, "aigod_ping")
        seen.append(ping["result"]["world_loaded"])
        if ping["result"]["world_loaded"]:
            break
    # One ping per step of the latency, plus the one that sees the new world.
    assert seen == [False, False, True]
    assert fake_world.is_pending_load() is False


async def test_a_latent_load_emits_the_loaded_event_before_playability(
    app: Starlette, fake_world: FakeWorld
) -> None:
    """CONTRACTS.md 2.2: aigod_world_loaded can precede a playable world.

    With latency the event is emitted at schedule time, before the world is
    playable, and finishing the load adds no second event. With latency 0
    nothing changes: one event, at the load
    (test_world_replaced_appears_once_per_load).
    """
    await post(app, "save_world", {"folder": "slow"})
    fake_world.load_latency_calls = 1
    await post(app, "load_world", {"path": "/saves/slow"})
    assert fake_world.is_pending_load() is True
    assert fake_world.is_playable is False
    assert len([e for e in fake_world.event_ring if e.asset_id == "aigod_world_loaded"]) == 1
    # The load applies on the next command; still exactly one event.
    await post(app, "get_world_state")
    assert fake_world.is_playable is True
    assert len([e for e in fake_world.event_ring if e.asset_id == "aigod_world_loaded"]) == 1


async def test_a_latent_generate_stays_unloaded_until_it_finishes(
    app: Starlette, fake_world: FakeWorld
) -> None:
    fake_world.load_latency_calls = 1
    status, body = await post(app, "generate_world", {"zone_x": 2, "zone_y": 2})
    assert status == 200
    assert body["result"]["scheduled"] is True
    assert fake_world.loading is True
    # The map is still the old one, but a world read reports "not ready".
    _, state = await post(app, "get_world_state")
    assert state["result"]["width"] == 0
    assert fake_world.loading is False
    assert (fake_world.width, fake_world.height) == (128, 128)
    assert fake_world.actors == []
    assert [e for e in fake_world.event_ring if e.asset_id == "aigod_world_loaded"]


def test_an_instant_load_without_latency_is_ready_at_once(fake_world: FakeWorld) -> None:
    fake_world.save("quick")
    fake_world.load("quick")
    assert fake_world.loading is False
    assert fake_world.is_playable is True


# No-world behaviour, per command.


async def test_world_state_without_a_world_is_zeros(app: Starlette, fake_world: FakeWorld) -> None:
    """`GetWorldStateCommand` reads null-safe: no world means zeros, not an error."""
    fake_world.world_loaded = False
    status, body = await post(app, "get_world_state")
    assert status == 200
    assert set(body["result"]) == WORLD_STATE_SHAPE
    result = body["result"]
    assert result["width"] == 0
    assert result["height"] == 0
    assert result["seed"] == 0
    assert result["population_alive"] == 0
    assert result["kingdoms_alive"] == 0
    assert result["cities_alive"] == 0
    assert result["paused"] is False


async def test_get_tile_without_a_world_is_out_of_bounds(
    app: Starlette, fake_world: FakeWorld
) -> None:
    fake_world.world_loaded = False
    status, body = await post(app, "get_tile", {"x": 0, "y": 0})
    assert status == 400
    assert body["error"]["code"] == "OUT_OF_BOUNDS"


async def test_control_commands_that_need_no_world_still_work(
    app: Starlette, fake_world: FakeWorld
) -> None:
    fake_world.world_loaded = False
    _, paused = await post(app, "pause")
    assert paused["result"] == {"previous_paused": False, "paused": True}
    _, resumed = await post(app, "resume")
    assert resumed["result"] == {"previous_paused": True, "paused": False}
    status, speeds = await post(app, "list_speeds")
    assert status == 200
    status, speed = await post(app, "set_speed", {"speed_id": "x2"})
    assert status == 200
    assert speed["result"]["speed_id"] == "x2"
    status, ui = await post(app, "get_ui_state")
    assert status == 200
    # `Config.worldLoading` (GetUiStateCommand.cs via WorldAccess.IsWorldLoading)
    # is false at the main menu: no world is not a load in progress.
    assert ui["result"]["world_loading"] is False


async def test_commands_that_need_a_world_reject_without_one(
    app: Starlette, fake_world: FakeWorld
) -> None:
    """Each command answers with the code upstream reaches first, not one blanket code."""
    fake_world.world_loaded = False
    # A save needs a world loaded; a load does not read the current one.
    for name, args in (
        ("save_world", {"folder": "x"}),
        ("aigod_world_time", {}),
        ("paint_tile", {"x": 1, "y": 1, "tile_id": "sand"}),
        ("generate_world", {}),
    ):
        status, body = await post(app, name, args)
        assert (status, body["error"]["code"]) == (422, "GAME_REJECTED"), name
    # These read the tile first, and a missing map is "no tile" upstream.
    for name, args in (
        ("get_tile", {"x": 1, "y": 1}),
        ("invoke_power", {"power_id": "bless", "x": 1, "y": 1}),
        ("spawn", {"entity_id": "human", "x": 1, "y": 1}),
    ):
        status, body = await post(app, name, args)
        assert (status, body["error"]["code"]) == (400, "OUT_OF_BOUNDS"), name


async def test_read_lists_without_a_world_are_empty(app: Starlette, fake_world: FakeWorld) -> None:
    fake_world.world_loaded = False
    for name in ("list_kingdoms", "list_cities", "query_actors"):
        status, body = await post(app, name)
        assert status == 200, name
        assert body["result"]["items"] == [], name


async def test_query_actors_without_a_world_returns_only_the_upstream_keys(
    app: Starlette, fake_world: FakeWorld
) -> None:
    """L8: the manager-less early return has four keys, no paging fields.

    `QueryActorsCommand` answers `{items, matched, returned, total_scanned}`
    when it has no actor manager; `offset`, `limit` and `has_more` belong to
    the full walk only.
    """
    fake_world.world_loaded = False
    status, body = await post(app, "query_actors", {"limit": 3, "offset": 2})
    assert status == 200
    assert body["result"] == {"items": [], "matched": 0, "returned": 0, "total_scanned": 0}


# Discovery handlers.


async def test_discovery_commands(app: Starlette) -> None:
    _, powers = await post(app, "list_powers")
    ids = {item["id"] for item in powers["result"]["items"]}
    assert "meteorite" in ids
    assert powers["result"]["count"] == len(powers["result"]["items"])
    # False flags are omitted, as upstream does.
    bomb = next(item for item in powers["result"]["items"] if item["id"] == "bomb")
    assert "supports_radius" not in bomb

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


async def test_a_per_world_catalog_is_what_the_handlers_read(
    app: Starlette, fake_world: FakeWorld
) -> None:
    """Patching the world's catalog changes both discovery and validation."""
    fake_world.god_powers.append({"id": "plague", "tab_id": "disasters", "target_type": "tile"})
    _, powers = await post(app, "list_powers")
    assert "plague" in {item["id"] for item in powers["result"]["items"]}
    status, body = await post(app, "invoke_power", {"power_id": "plague", "x": 20, "y": 20})
    assert status == 200
    assert body["result"]["power_id"] == "plague"


def test_per_world_catalogs_start_as_independent_copies() -> None:
    first = FakeWorld()
    second = FakeWorld()
    first.god_powers.append({"id": "plague"})
    first.time_scales.clear()
    assert "plague" not in {entry["id"] for entry in second.god_powers}
    assert second.time_scales
    # And the module defaults are untouched.
    from fakes import fake_world as module

    assert "plague" not in {entry["id"] for entry in module.GOD_POWERS}
    assert module.TIME_SCALES


def test_top_tile_ids_is_an_immutable_tuple() -> None:
    """L3: the top-tile catalog cannot be mutated into another world's test."""
    from fakes.fake_world import TOP_TILE_IDS

    assert TOP_TILE_IDS == ("top_forest", "top_rock", "top_flowers")
    assert isinstance(TOP_TILE_IDS, tuple)


def test_overlapping_loads_replace_each_other_and_reset_the_latency() -> None:
    """L6: a new load while one is pending replaces it, countdown reset.

    The replaced load never applies; the new one takes the full configured
    latency again, not whatever the old one had left.
    """
    world = make_world(seed=1)
    world.save("one")
    world.add_actor("dragon", 40, 40)  # "two" is a different snapshot
    world.save("two")
    assert world.saves["one"]["next_actor_id"] != world.saves["two"]["next_actor_id"]
    world.load_latency_calls = 2

    world.load("one")
    assert world.is_pending_load() is True
    # One command steps the first load; one step of its latency is left.
    world.settle_pending_load()
    assert world.is_pending_load() is True

    # The second load replaces the first and restarts the countdown.
    world.load("two")
    world.settle_pending_load()
    assert world.is_pending_load() is True
    world.settle_pending_load()
    assert world.is_pending_load() is False
    # The world that arrives is the second save's; the first never applied.
    assert world.next_actor_id == world.saves["two"]["next_actor_id"]
    loaded = [e for e in world.event_ring if e.asset_id == "aigod_world_loaded"]
    assert len(loaded) == 2


# aigod meta handlers.


async def test_aigod_ping_validates_contract(app: Starlette, fake_world: FakeWorld) -> None:
    status, body = await post(app, "aigod_ping")
    assert status == 200
    result = PingResult.model_validate(body["result"])
    assert result.plugin_version == "0.1.0"
    assert result.world_loaded is True
    assert result.year == fake_world.year


async def test_aigod_ping_without_a_world_has_a_null_year(
    app: Starlette, fake_world: FakeWorld
) -> None:
    """CONTRACTS.md 1: every result key is present, null where there is no value."""
    fake_world.world_loaded = False
    status, body = await post(app, "aigod_ping")
    assert status == 200
    assert "year" in body["result"]
    assert body["result"]["year"] is None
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


async def test_aigod_world_time_without_an_era_manager_is_game_rejected(
    app: Starlette, fake_world: FakeWorld
) -> None:
    fake_world.age_id = ""
    status, body = await post(app, "aigod_world_time")
    assert status == 422
    assert body["error"]["code"] == "GAME_REJECTED"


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


async def test_client_health_returns_the_nested_result(bridge: FakeBridgeClient) -> None:
    """The upstream client unwraps `result`; the fake client does too."""
    health = await bridge.health()
    assert health["ok"] is True
    assert health["mod_version"] == "0.6.0"
    assert health["enabled"] is True


async def test_client_raises_hub_error_with_bridge_code(bridge: FakeBridgeClient) -> None:
    with pytest.raises(HubError) as caught:
        await bridge.call("invoke_power", {"power_id": "meteorit", "x": 4, "y": 4})
    error = caught.value
    assert error.code is HubErrorCode.BAD_ARGS
    assert error.detail["bridge_code"] == "UNKNOWN_ASSET"
    assert "meteorite" in error.detail["did_you_mean"]


async def test_client_keeps_game_rejected() -> None:
    world = make_world()
    world.world_loaded = False
    async with FakeBridgeClient(make_app(world)) as client:
        with pytest.raises(HubError) as caught:
            await client.call("aigod_world_time")
    assert caught.value.code is HubErrorCode.GAME_REJECTED
    assert caught.value.detail["bridge_code"] == "GAME_REJECTED"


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


# Integral floats. CONTRACTS.md 1: 5.0 is 5, "5" and 5.5 are BAD_ARGS.


@pytest.mark.parametrize(
    ("name", "args", "field"),
    [
        ("get_tile", {"x": 5.0, "y": 5}, "x"),
        ("query_actors", {"limit": 5.0}, "limit"),
        ("list_cities", {"kingdom_id": 1.0}, "kingdom_id"),
        ("query_actors", {"in_rect": {"x": 0.0, "y": 0, "w": 96, "h": 96}}, "in_rect"),
    ],
)
async def test_an_integral_float_is_an_integer(
    app: Starlette, name: str, args: dict[str, Any], field: str
) -> None:
    status, body = await post(app, name, args)
    assert status == 200, (name, field, body)


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("get_tile", {"x": "5", "y": 5}),
        ("get_tile", {"x": 5.5, "y": 5}),
        ("query_actors", {"limit": "5"}),
        ("query_actors", {"limit": 5.5}),
        ("list_cities", {"kingdom_id": "1"}),
        ("spawn", {"entity_id": "wolf", "x": "1", "y": 1}),
        ("paint_tile", {"x": 1, "y": 1, "tile_id": "sand", "radius": "1"}),
        ("invoke_power", {"power_id": "rain", "x": 1, "y": 1, "radius": "2"}),
    ],
)
async def test_a_string_or_fraction_is_bad_args(
    app: Starlette, name: str, args: dict[str, Any]
) -> None:
    status, body = await post(app, name, args)
    assert status == 400, (name, args)
    assert body["error"]["code"] == "BAD_ARGS", (name, args)


# Fixture world.


def test_make_world_is_deterministic() -> None:
    """Seed 1 twice is equal; seed 2 differs from seed 1."""
    first = make_world(seed=1)
    second = make_world(seed=1)
    assert first.snapshot() == second.snapshot()
    assert first.snapshot() == second.snapshot()

    other = make_world(seed=2)
    assert other.snapshot() != first.snapshot()
    # The difference is real content, not just the seed field.
    assert [(city.x, city.y) for city in other.cities] != [
        (city.x, city.y) for city in first.cities
    ]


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
    # The fixture world is already there: no synthetic load event in it.
    assert not [e for e in world.event_ring if e.asset_id == "aigod_world_loaded"]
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


def test_a_json_round_trip_keeps_a_real_result_set() -> None:
    """What the fake returns over the wire is JSON-serialisable with its fields intact."""
    import json

    from fakes.handlers.upstream_read import get_world_state, list_kingdoms, query_actors

    world = make_world(seed=1)
    for payload in (
        get_world_state(world, {}),
        list_kingdoms(world, {}),
        query_actors(world, {"limit": 2}),
    ):
        encoded = json.loads(json.dumps(payload))
        assert encoded == payload

    state = json.loads(json.dumps(get_world_state(world, {})))
    assert set(state) == WORLD_STATE_SHAPE
    assert state["width"] == 96
    assert state["population_alive"] == 40

    kingdoms = json.loads(json.dumps(list_kingdoms(world, {})))
    assert kingdoms["count"] == 4
    assert kingdoms["items"][0]["race"] == "human"
