"""The fake marker handlers behave like `aigod_marker_show` and `aigod_marker_clear`."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import httpx
import pytest
from fakes.client import FakeBridgeClient
from fakes.fake_bridge import DEFAULT_TOKEN, make_app
from fakes.fake_world import FakeWorld
from fakes.handlers import aigod_markers
from fakes.handlers.aigod_markers import active_markers, advance_markers
from starlette.applications import Starlette

from aigod.contracts.bridge import MarkerClearResult, MarkerShowResult
from aigod.contracts.errors import HubError, HubErrorCode

RED = "#FF0000"


@pytest.fixture
def app(fake_world: FakeWorld) -> Starlette:
    return make_app(fake_world)


async def post(app: Starlette, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://fake") as client:
        response = await client.post(
            "/cmd",
            json={"name": name, "args": args or {}},
            headers={"Authorization": f"Bearer {DEFAULT_TOKEN}"},
        )
    return response.json()


async def show(app: Starlette, **args: Any) -> dict[str, Any]:
    args.setdefault("color_hex", RED)
    return await post(app, "aigod_marker_show", args)


def error_of(body: dict[str, Any]) -> tuple[str, str]:
    assert body["ok"] is False, body
    return body["error"]["code"], body["error"]["message"]


async def test_sigil_at_a_tile_returns_an_increasing_id(app: Starlette) -> None:
    first = await show(app, kind="sigil", x=10, y=12)
    second = await show(app, kind="sigil", x=11, y=12)
    assert first["ok"] is True
    assert set(first["result"]) == {"marker_id"}
    assert MarkerShowResult.model_validate(first["result"]).marker_id == 1
    assert second["result"]["marker_id"] == 2


async def test_ids_are_not_reused_after_clear(app: Starlette) -> None:
    await show(app, kind="sigil", x=10, y=12)
    await post(app, "aigod_marker_clear")
    again = await show(app, kind="sigil", x=10, y=12)
    assert again["result"]["marker_id"] == 2


async def test_stores_the_request(app: Starlette, fake_world: FakeWorld) -> None:
    actor = fake_world.actors[0]
    await show(
        app,
        kind="bubble",
        actor_id=actor.id,
        text="  Hello,\n   world  ",
        color_hex="#00ff00",
        duration_s=7.5,
        god_id="ignis",
    )
    (marker,) = active_markers(fake_world)
    assert marker["kind"] == "bubble"
    assert marker["actor_id"] == actor.id
    assert marker["x"] is None and marker["y"] is None
    assert marker["text"] == "Hello, world"
    assert marker["color_hex"] == "#00ff00"
    assert marker["duration_s"] == 7.5
    assert marker["god_id"] == "ignis"


async def test_defaults_and_sigil_ignores_text(app: Starlette, fake_world: FakeWorld) -> None:
    await show(app, kind="sigil", x=10, y=12, text="ignored")
    (marker,) = active_markers(fake_world)
    assert marker["duration_s"] == 4.0
    assert marker["text"] is None
    assert marker["god_id"] is None


async def test_integral_floats_are_accepted_for_integers(app: Starlette) -> None:
    body = await show(app, kind="sigil", x=10.0, y=12.0)
    assert body["ok"] is True
    code, message = error_of(await show(app, kind="sigil", x=10.5, y=12))
    assert code == "BAD_ARGS"
    assert "x" in message


async def test_label_and_bubble_need_text(app: Starlette) -> None:
    for kind in ("label", "bubble"):
        for text in (None, "", "  \n "):
            args: dict[str, Any] = {"kind": kind, "x": 10, "y": 12}
            if text is not None:
                args["text"] = text
            code, message = error_of(await show(app, **args))
            assert (code, message) == ("BAD_ARGS", "text: is required for labels and bubbles")


async def test_text_limit_is_120_characters(app: Starlette) -> None:
    assert (await show(app, kind="label", x=10, y=12, text="a" * 120))["ok"] is True
    code, message = error_of(await show(app, kind="label", x=10, y=12, text="a" * 121))
    assert code == "BAD_ARGS"
    assert message == "text: must have at most 120 characters"


@pytest.mark.parametrize(
    "args",
    [
        {},
        {"x": 10, "y": 12},
        {"kind": "ring", "x": 10, "y": 12},
        {"kind": 3, "x": 10, "y": 12},
        {"kind": "sigil", "x": 10, "y": 12, "color_hex": "red"},
        {"kind": "sigil", "x": 10, "y": 12, "color_hex": "#12345"},
        {"kind": "sigil", "x": 10, "y": 12, "color_hex": "#GG0000"},
        {"kind": "sigil", "x": 10, "y": 12, "color_hex": "FF0000"},
        {"kind": "sigil", "x": 10, "y": 12, "duration_s": 0.4},
        {"kind": "sigil", "x": 10, "y": 12, "duration_s": 60.5},
        {"kind": "sigil", "x": 10, "y": 12, "duration_s": "4"},
        {"kind": "sigil", "x": 10, "y": 12, "god_id": 5},
        {"kind": "sigil", "x": 10, "y": 12, "god_id": "g" * 65},
        {"kind": "sigil", "x": 10, "y": 12, "bogus": 1},
        {"kind": "sigil", "x": "10", "y": 12},
    ],
)
async def test_bad_arguments_are_bad_args(app: Starlette, args: dict[str, Any]) -> None:
    args = {"color_hex": RED, **args}
    code, _ = error_of(await post(app, "aigod_marker_show", args))
    assert code == "BAD_ARGS"


@pytest.mark.parametrize(
    "args",
    [
        {"kind": "sigil"},
        {"kind": "sigil", "x": 10},
        {"kind": "sigil", "y": 12},
        {"kind": "sigil", "actor_id": 1, "x": 10, "y": 12},
        {"kind": "sigil", "actor_id": 1, "x": 10},
    ],
)
async def test_needs_an_actor_or_both_coordinates(app: Starlette, args: dict[str, Any]) -> None:
    code, message = error_of(await show(app, **args))
    assert (code, message) == ("BAD_ARGS", "anchor: provide either actor_id or both x and y")


async def test_duration_bounds_are_inclusive(app: Starlette) -> None:
    for seconds in (0.5, 60):
        assert (await show(app, kind="sigil", x=10, y=12, duration_s=seconds))["ok"] is True


async def test_unknown_actor_is_not_found(app: Starlette) -> None:
    code, message = error_of(await show(app, kind="bubble", actor_id=99999, text="hi"))
    assert (code, message) == ("BAD_ARGS", "actor 99999 not found")


async def test_dead_actor_is_not_found(app: Starlette, fake_world: FakeWorld) -> None:
    actor = fake_world.actors[0]
    actor.alive = False
    code, message = error_of(await show(app, kind="bubble", actor_id=actor.id, text="hi"))
    assert (code, message) == ("BAD_ARGS", f"actor {actor.id} not found")


async def test_tile_outside_the_map_is_out_of_bounds(app: Starlette, fake_world: FakeWorld) -> None:
    for x, y in ((-1, 5), (5, -1), (fake_world.width, 5), (5, fake_world.height)):
        code, _ = error_of(await show(app, kind="sigil", x=x, y=y))
        assert code == "OUT_OF_BOUNDS"
    assert active_markers(fake_world) == []


async def test_no_world_is_game_rejected(fake_world: FakeWorld) -> None:
    app = make_app(fake_world)
    fake_world.world_loaded = False
    shown = error_of(await show(app, kind="sigil", x=10, y=12))
    cleared = error_of(await post(app, "aigod_marker_clear"))
    assert shown == ("GAME_REJECTED", "no world loaded")
    assert cleared == ("GAME_REJECTED", "no world loaded")
    fake_world.world_loaded = True
    fake_world.loading = True
    assert error_of(await show(app, kind="sigil", x=10, y=12))[0] == "GAME_REJECTED"


async def test_no_world_wins_over_bad_arguments(fake_world: FakeWorld) -> None:
    fake_world.world_loaded = False
    app = make_app(fake_world)
    assert error_of(await post(app, "aigod_marker_show", {}))[0] == "GAME_REJECTED"


async def test_keeps_64_and_drops_the_oldest(app: Starlette, fake_world: FakeWorld) -> None:
    for _ in range(70):
        await show(app, kind="sigil", x=10, y=12, duration_s=60)
    ids = [marker["id"] for marker in active_markers(fake_world)]
    assert ids == list(range(7, 71))
    assert (await post(app, "aigod_marker_clear", {"marker_id": 6}))["result"] == {"cleared": 0}


async def test_markers_expire_when_their_time_is_up(app: Starlette, fake_world: FakeWorld) -> None:
    short = (await show(app, kind="sigil", x=10, y=12, duration_s=1))["result"]["marker_id"]
    long = (await show(app, kind="sigil", x=10, y=12, duration_s=5))["result"]["marker_id"]
    advance_markers(fake_world, 0.9)
    assert [m["id"] for m in active_markers(fake_world)] == [short, long]
    advance_markers(fake_world, 0.1)
    assert [m["id"] for m in active_markers(fake_world)] == [long]
    assert (await post(app, "aigod_marker_clear", {"marker_id": short}))["result"] == {"cleared": 0}
    advance_markers(fake_world, 10)
    assert active_markers(fake_world) == []


async def test_full_store_makes_room_from_expired_markers_first(
    app: Starlette, fake_world: FakeWorld
) -> None:
    for _ in range(64):
        await show(app, kind="sigil", x=10, y=12, duration_s=1)
    advance_markers(fake_world, 2)
    await show(app, kind="sigil", x=10, y=12)
    assert [m["id"] for m in active_markers(fake_world)] == [65]


async def test_clear_one_and_clear_all(app: Starlette, fake_world: FakeWorld) -> None:
    ids = [(await show(app, kind="sigil", x=10, y=12))["result"]["marker_id"] for _ in range(3)]
    one = await post(app, "aigod_marker_clear", {"marker_id": ids[1]})
    assert one["result"] == {"cleared": 1}
    assert [m["id"] for m in active_markers(fake_world)] == [ids[0], ids[2]]
    everything = await post(app, "aigod_marker_clear")
    assert MarkerClearResult.model_validate(everything["result"]).cleared == 2
    assert set(everything["result"]) == {"cleared"}
    assert (await post(app, "aigod_marker_clear"))["result"] == {"cleared": 0}


async def test_clear_all_with_null_id_and_bad_ids(app: Starlette) -> None:
    await show(app, kind="sigil", x=10, y=12)
    assert (await post(app, "aigod_marker_clear", {"marker_id": None}))["result"] == {"cleared": 1}
    assert (await post(app, "aigod_marker_clear", {"marker_id": 42}))["result"] == {"cleared": 0}
    assert error_of(await post(app, "aigod_marker_clear", {"marker_id": "1"}))[0] == "BAD_ARGS"
    assert error_of(await post(app, "aigod_marker_clear", {"other": 1}))[0] == "BAD_ARGS"


async def test_marker_goes_when_its_actor_dies(app: Starlette, fake_world: FakeWorld) -> None:
    actor = fake_world.actors[0]
    await show(app, kind="bubble", actor_id=actor.id, text="hi")
    await show(app, kind="sigil", x=10, y=12)
    actor.alive = False
    assert [m["kind"] for m in active_markers(fake_world)] == ["sigil"]


async def test_a_world_load_removes_every_marker(app: Starlette, fake_world: FakeWorld) -> None:
    fake_world.save("before")
    await show(app, kind="sigil", x=10, y=12)
    fake_world.load("before")
    assert active_markers(fake_world) == []
    # The id counter is bridge-side and keeps rising.
    assert (await show(app, kind="sigil", x=10, y=12))["result"]["marker_id"] == 2
    fake_world.generate()
    assert active_markers(fake_world) == []


async def test_works_through_the_bridge_client(bridge: FakeBridgeClient) -> None:
    shown = await bridge.call(
        "aigod_marker_show", {"kind": "label", "x": 10, "y": 12, "text": "hi", "color_hex": RED}
    )
    assert shown == {"marker_id": 1}
    assert await bridge.call("aigod_marker_clear", {"marker_id": 9}) == {"cleared": 0}
    assert await bridge.call("aigod_marker_clear", {}) == {"cleared": 1}


def test_module_shape_matches_the_handler_contract() -> None:
    assert set(aigod_markers.HANDLERS) == set(aigod_markers.SCHEMAS)
    assert set(aigod_markers.HANDLERS) == set(aigod_markers.COMMANDS)
    schema = aigod_markers.SCHEMAS["aigod_marker_show"]
    assert set(schema["properties"]) == aigod_markers.SHOW_ARGS
    assert schema["required"] == ["kind", "color_hex"]
    assert {meta["category"] for meta in aigod_markers.COMMANDS.values()} == {"control"}


class _BridgeWithActorTools:
    """The fake bridge plus the actor commands other WPs add, for the live check."""

    def __init__(self, client: FakeBridgeClient, world: FakeWorld) -> None:
        self._client = client
        self._world = world

    async def call(self, name: str, args: dict[str, Any] | None = None) -> Any:
        args = args or {}
        if name == "list_powers":
            return {"items": [{"id": "life_eraser"}], "count": 1}
        if name == "invoke_power":
            assert args["power_id"] == "life_eraser"
            actors = self._world.actors_at(args["x"], args["y"])
            assert len(actors) == 1
            actors[0].alive = False
            return {"accepted": True}
        if name in ("aigod_actor_get", "aigod_actor_order"):
            actor = self._world.actor(args["actor_id"])
            if actor is None or not actor.alive:
                raise HubError(HubErrorCode.BAD_ARGS, f"actor {args['actor_id']} not found")
            if name == "aigod_actor_order":
                actor.x, actor.y = args["x"], args["y"]
                return {"accepted": True, "reason": None}
            return {
                "id": actor.id,
                "alive": True,
                "name": actor.name,
                "species_id": actor.race,
                "x": actor.x,
                "y": actor.y,
            }
        return await self._client.call(name, args)


def _load_livecheck() -> Any:
    path = Path(__file__).resolve().parents[1] / "livecheck" / "checks" / "g12_markers.py"
    spec = importlib.util.spec_from_file_location("g12_markers_livecheck", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def test_live_check_passes_against_the_fake(
    bridge: FakeBridgeClient, fake_world: FakeWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    check = _load_livecheck()
    questions: list[str] = []

    async def sleep(seconds: float) -> None:
        advance_markers(fake_world, seconds)

    check._sleep = sleep

    def ask(question: str) -> bool:
        questions.append(question)
        return True

    monkeypatch.setattr("builtins.input", lambda _: str(fake_world.next_actor_id - 1))
    alive_before = {a.id for a in fake_world.actors if a.alive}
    steps = await check.run(_BridgeWithActorTools(bridge, fake_world), ask)

    failed = [step for step in steps if not step[1]]
    assert failed == []
    assert {a.id for a in fake_world.actors if a.alive} == alive_before
    names = [step[0] for step in steps]
    for kind in ("sigil", "label", "bubble"):
        for zoom in ("close", "far"):
            assert f"{kind} at {zoom} zoom: seen" in names
    assert "bubble follows the unit" in names
    assert "oldest marker removed at 64" in names
    assert names[-1] == "markers cleared at the end"
    assert active_markers(fake_world) == []
    assert check.WP_ID == "g12"
    assert len(questions) >= 8


async def test_follow_without_g02_skips_before_spawn(
    bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    check = _load_livecheck()
    population = fake_world.population_lifetime

    class WithoutActorGet:
        """The bridge as it is before g02: aigod_actor_get is an unknown command."""

        async def call(self, name: str, args: dict[str, Any] | None = None) -> Any:
            if name == "aigod_actor_get":
                raise HubError(
                    HubErrorCode.INTERNAL, "unknown command", {"bridge_code": "UNKNOWN_COMMAND"}
                )
            return await bridge.call(name, args)

    steps = await check._follow_steps(WithoutActorGet(), lambda _: True, (10, 12), None)
    assert steps == [("actor follow", True, "skipped: aigod_actor_get unavailable")]
    assert fake_world.population_lifetime == population


@pytest.mark.parametrize(
    ("has_eraser", "clicked", "survives"),
    [(True, True, False), (False, False, False), (True, False, False), (True, True, True)],
)
async def test_follow_cleans_up_after_id_lookup_fails(
    bridge: FakeBridgeClient,
    fake_world: FakeWorld,
    monkeypatch: pytest.MonkeyPatch,
    has_eraser: bool,
    clicked: bool,
    survives: bool,
) -> None:
    actions = []

    class CleanupBridge(_BridgeWithActorTools):
        async def call(self, name: str, args: dict[str, Any] | None = None) -> Any:
            if name == "list_powers" and not has_eraser:
                return {"items": [], "count": 0}
            if name == "invoke_power":
                actions.append("invoke")
                if survives:
                    return {"accepted": True}
            return await super().call(name, args)

    check = _load_livecheck()
    monkeypatch.setattr("builtins.input", lambda _: "invalid")
    notices = []

    def ask(message: str) -> bool:
        notices.append(message)
        if "Select the Life Eraser power" in message:
            actions.append("prompt")
        return clicked

    steps = await check._follow_steps(CleanupBridge(bridge, fake_world), ask, (20, 20), None)
    expected_actions = ["prompt"] if has_eraser else []
    if has_eraser and clicked:
        expected_actions.append("invoke")
    assert actions == expected_actions
    removed = has_eraser and clicked and not survives
    assert not steps[0][1]
    assert steps[-1][:2] == ("remove spawned human", removed)
    assert fake_world.actors[-1].alive != removed
    if not removed:
        assert "left behind" in notices[-1]
