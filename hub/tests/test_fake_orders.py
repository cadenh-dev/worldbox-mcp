"""The move and attack orders of CONTRACTS.md section 2.3, served by the fake bridge.

Covers `aigod_actor_order`: the result parses against the f02 `OrderResult` model, every
action and every error is exercised, the fake records orders per actor in the world and
moves nothing, and the records are world state (a save carries them, a load restores them,
a generate drops them). The last section runs the g04 live check against the fake bridge,
so the module the human runs is exercised without the game.
"""

from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path
from typing import Any

import pytest
from fakes.client import FakeBridgeClient
from fakes.fake_bridge import make_app
from fakes.fake_world import Actor, FakeWorld
from fakes.handlers import aigod_orders
from fakes.world_fixture import make_world
from starlette.applications import Starlette

from aigod.contracts.bridge import OrderResult
from aigod.contracts.errors import HubError, HubErrorCode

# livecheck sits beside the tests folder, not inside it, so import the module by path.
LIVECHECK_DIR = Path(__file__).resolve().parents[1] / "livecheck" / "checks"
_spec = importlib.util.spec_from_file_location("g04_orders", LIVECHECK_DIR / "g04_orders.py")
assert _spec is not None and _spec.loader is not None
g04_orders = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(g04_orders)

COMMAND = "aigod_actor_order"
RECORD_KEYS = {"actor_id", "action", "x", "y", "target_actor_id", "year"}


@pytest.fixture
def app(fake_world: FakeWorld) -> Starlette:
    """The fake bridge over the fixture world."""
    return make_app(fake_world)


@pytest.fixture
async def bridge(app: Starlette) -> Any:
    """A client over the fake bridge."""
    client = FakeBridgeClient(app)
    try:
        yield client
    finally:
        await client.aclose()


def a_king(world: FakeWorld) -> Actor:
    """A living king of the fixture world."""
    return next(actor for actor in world.actors if actor.is_king and actor.alive)


def an_enemy(world: FakeWorld, actor: Actor) -> Actor:
    """A living actor of another kingdom."""
    return next(
        other
        for other in world.actors
        if other.alive and other.kingdom_id is not None and other.kingdom_id != actor.kingdom_id
    )


def bridge_code(error: HubError) -> str:
    """The upstream code a `HubError` kept in its detail."""
    detail = error.detail
    return str(detail.get("bridge_code")) if isinstance(detail, dict) else ""


def recorded(world: FakeWorld) -> list[dict[str, Any]]:
    """The order records the handler wrote."""
    return aigod_orders.orders(world)


# go_to


async def test_go_to_records_the_tile_and_accepts(
    bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    king = a_king(fake_world)

    result = OrderResult.model_validate(
        await bridge.call(COMMAND, {"actor_id": king.id, "action": "go_to", "x": 30, "y": 40})
    )

    assert result.accepted is True
    assert result.reason is None
    assert recorded(fake_world) == [
        {
            "actor_id": king.id,
            "action": "go_to",
            "x": 30,
            "y": 40,
            "target_actor_id": None,
            "year": fake_world.year,
        }
    ]


async def test_an_accepted_order_has_both_contract_keys(bridge: FakeBridgeClient) -> None:
    # CONTRACTS.md section 1: every result key, with an explicit null for no value.
    result = await bridge.call(COMMAND, {"actor_id": 1, "action": "stop"})

    assert result == {"accepted": True, "reason": None}


async def test_go_to_moves_nothing(bridge: FakeBridgeClient, fake_world: FakeWorld) -> None:
    king = a_king(fake_world)
    before = (king.x, king.y)

    await bridge.call(COMMAND, {"actor_id": king.id, "action": "go_to", "x": 30, "y": 40})

    assert (fake_world.actor(king.id).x, fake_world.actor(king.id).y) == before


@pytest.mark.parametrize(("x", "y"), [(-1, 20), (20, -1), (5000, 20), (20, 5000)])
async def test_go_to_refuses_an_off_map_tile(bridge: FakeBridgeClient, x: int, y: int) -> None:
    with pytest.raises(HubError) as caught:
        await bridge.call(COMMAND, {"actor_id": 1, "action": "go_to", "x": x, "y": y})

    # OUT_OF_BOUNDS, not BAD_ARGS: the code travels in the detail, as h01 maps it.
    assert bridge_code(caught.value) == "OUT_OF_BOUNDS"
    assert caught.value.code is HubErrorCode.BAD_ARGS


async def test_go_to_needs_both_coordinates(bridge: FakeBridgeClient) -> None:
    with pytest.raises(HubError) as no_x:
        await bridge.call(COMMAND, {"actor_id": 1, "action": "go_to", "y": 20})
    with pytest.raises(HubError) as no_y:
        await bridge.call(COMMAND, {"actor_id": 1, "action": "go_to", "x": 20})

    assert no_x.value.message == "x: is required"
    assert no_y.value.message == "y: is required"


async def test_go_to_refuses_the_attack_argument(bridge: FakeBridgeClient) -> None:
    with pytest.raises(HubError) as caught:
        await bridge.call(
            COMMAND,
            {"actor_id": 1, "action": "go_to", "x": 20, "y": 20, "target_actor_id": 2},
        )

    assert caught.value.message == "target_actor_id: does not apply to go_to"


# attack


async def test_attack_records_the_target_and_accepts(
    bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    king = a_king(fake_world)
    enemy = an_enemy(fake_world, king)

    result = OrderResult.model_validate(
        await bridge.call(
            COMMAND, {"actor_id": king.id, "action": "attack", "target_actor_id": enemy.id}
        )
    )

    assert result.accepted is True
    assert result.reason is None
    record = recorded(fake_world)[-1]
    assert set(record) == RECORD_KEYS
    assert record["action"] == "attack"
    assert record["target_actor_id"] == enemy.id
    assert record["x"] is None and record["y"] is None


async def test_attack_refuses_an_unknown_target(bridge: FakeBridgeClient) -> None:
    with pytest.raises(HubError) as caught:
        await bridge.call(COMMAND, {"actor_id": 1, "action": "attack", "target_actor_id": 9999})

    assert caught.value.code is HubErrorCode.BAD_ARGS
    assert caught.value.message == "actor 9999 not found"


async def test_attack_refuses_a_dead_target(
    bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    king = a_king(fake_world)
    enemy = an_enemy(fake_world, king)
    enemy.alive = False

    with pytest.raises(HubError) as caught:
        await bridge.call(
            COMMAND, {"actor_id": king.id, "action": "attack", "target_actor_id": enemy.id}
        )

    assert caught.value.message == f"actor {enemy.id} not found"


async def test_an_actor_cannot_attack_itself(bridge: FakeBridgeClient) -> None:
    with pytest.raises(HubError) as caught:
        await bridge.call(COMMAND, {"actor_id": 1, "action": "attack", "target_actor_id": 1})

    assert caught.value.code is HubErrorCode.BAD_ARGS
    assert caught.value.message == "target_actor_id: an actor cannot attack itself"


async def test_attack_needs_a_target(bridge: FakeBridgeClient) -> None:
    with pytest.raises(HubError) as caught:
        await bridge.call(COMMAND, {"actor_id": 1, "action": "attack"})

    assert caught.value.message == "target_actor_id: is required"


@pytest.mark.parametrize("name", ["x", "y"])
async def test_attack_refuses_the_tile_arguments(bridge: FakeBridgeClient, name: str) -> None:
    with pytest.raises(HubError) as caught:
        await bridge.call(
            COMMAND, {"actor_id": 1, "action": "attack", "target_actor_id": 2, name: 5}
        )

    assert caught.value.message == f"{name}: does not apply to attack"


# stop


async def test_stop_records_the_order_and_accepts(
    bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    king = a_king(fake_world)

    result = OrderResult.model_validate(
        await bridge.call(COMMAND, {"actor_id": king.id, "action": "stop"})
    )

    assert result.accepted is True
    assert result.reason is None
    assert recorded(fake_world) == [
        {
            "actor_id": king.id,
            "action": "stop",
            "x": None,
            "y": None,
            "target_actor_id": None,
            "year": fake_world.year,
        }
    ]


@pytest.mark.parametrize("name", ["x", "y", "target_actor_id"])
async def test_stop_refuses_every_other_argument(bridge: FakeBridgeClient, name: str) -> None:
    with pytest.raises(HubError) as caught:
        await bridge.call(COMMAND, {"actor_id": 1, "action": "stop", name: 5})

    assert caught.value.message == f"{name}: does not apply to stop"


# The rules shared by every action


async def test_an_unknown_actor_is_not_found(bridge: FakeBridgeClient) -> None:
    for args in (
        {"action": "go_to", "x": 20, "y": 20},
        {"action": "attack", "target_actor_id": 1},
        {"action": "stop"},
    ):
        with pytest.raises(HubError) as caught:
            await bridge.call(COMMAND, {"actor_id": 9999, **args})
        assert caught.value.code is HubErrorCode.BAD_ARGS
        assert caught.value.message == "actor 9999 not found"


async def test_a_dead_actor_is_not_found_for_every_action(
    bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    # CONTRACTS.md section 2.3: a dead actor is "actor N not found" for every command,
    # even before the game disposes it.
    king = a_king(fake_world)
    enemy = an_enemy(fake_world, king)
    king.alive = False

    for args in (
        {"action": "go_to", "x": 20, "y": 20},
        {"action": "attack", "target_actor_id": enemy.id},
        {"action": "stop"},
    ):
        with pytest.raises(HubError) as caught:
            await bridge.call(COMMAND, {"actor_id": king.id, **args})
        assert caught.value.message == f"actor {king.id} not found"


async def test_the_command_needs_a_world(fake_world: FakeWorld) -> None:
    fake_world.world_loaded = False
    async with FakeBridgeClient(make_app(fake_world)) as client:
        with pytest.raises(HubError) as caught:
            await client.call(COMMAND, {"actor_id": 1, "action": "stop"})

    assert caught.value.code is HubErrorCode.GAME_REJECTED
    assert caught.value.message == "no world loaded"


async def test_an_unknown_action_is_refused(bridge: FakeBridgeClient) -> None:
    with pytest.raises(HubError) as caught:
        await bridge.call(COMMAND, {"actor_id": 1, "action": "charge"})

    assert caught.value.message == "action: must be one of: go_to, attack, stop"


async def test_a_missing_action_is_refused(bridge: FakeBridgeClient) -> None:
    with pytest.raises(HubError) as caught:
        await bridge.call(COMMAND, {"actor_id": 1})

    assert caught.value.message == "action: is required"


async def test_a_missing_actor_is_refused(bridge: FakeBridgeClient) -> None:
    with pytest.raises(HubError) as caught:
        await bridge.call(COMMAND, {"action": "stop"})

    assert caught.value.message == "actor_id: is required"


async def test_unknown_arguments_are_refused(bridge: FakeBridgeClient) -> None:
    with pytest.raises(HubError) as caught:
        await bridge.call(COMMAND, {"actor_id": 1, "action": "stop", "forget": True})

    assert caught.value.code is HubErrorCode.BAD_ARGS
    assert "forget" in caught.value.message


@pytest.mark.parametrize(
    ("args", "message"),
    [
        ({"actor_id": 1, "action": "go_to", "x": 5.5, "y": 6}, "x: must be an integer"),
        ({"actor_id": 1, "action": "go_to", "x": "5", "y": 6}, "x: must be an integer"),
        (
            {"actor_id": -1, "action": "stop"},
            "actor_id: must be between 0 and 9223372036854775807",
        ),
    ],
)
async def test_bad_numbers_are_refused(
    bridge: FakeBridgeClient, args: dict[str, Any], message: str
) -> None:
    with pytest.raises(HubError) as caught:
        await bridge.call(COMMAND, args)

    assert caught.value.message == message


async def test_an_integral_float_is_an_integer(bridge: FakeBridgeClient) -> None:
    # CONTRACTS.md section 1: integral floats are integers, so 20.0 is a tile.
    result = OrderResult.model_validate(
        await bridge.call(COMMAND, {"actor_id": 1.0, "action": "go_to", "x": 20.0, "y": 21.0})
    )

    assert result.accepted is True


async def test_null_arguments_count_as_absent(bridge: FakeBridgeClient) -> None:
    result = OrderResult.model_validate(
        await bridge.call(
            COMMAND,
            {"actor_id": 1, "action": "stop", "x": None, "y": None, "target_actor_id": None},
        )
    )

    assert result.accepted is True


# Records


async def test_a_repeated_order_keeps_both_records(
    bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    # The hub re-issues an order, so the newest record must be the last one sent.
    args = {"actor_id": 1, "action": "go_to", "x": 30, "y": 40}
    await bridge.call(COMMAND, args)
    await bridge.call(COMMAND, {**args, "x": 31, "y": 41})

    assert [record["x"] for record in recorded(fake_world)] == [30, 31]
    assert aigod_orders.last_order(fake_world, 1) == {
        "actor_id": 1,
        "action": "go_to",
        "x": 31,
        "y": 41,
        "target_actor_id": None,
        "year": fake_world.year,
    }


async def test_an_accepted_order_advances_the_tick(
    bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    before = fake_world.tick
    await bridge.call(COMMAND, {"actor_id": 1, "action": "stop"})
    after_accept = fake_world.tick

    with pytest.raises(HubError):
        await bridge.call(COMMAND, {"actor_id": 1, "action": "stop", "x": 5})

    assert after_accept > before
    assert fake_world.tick == after_accept


async def test_orders_are_world_state(bridge: FakeBridgeClient, fake_world: FakeWorld) -> None:
    fake_world.save("before")

    await bridge.call(COMMAND, {"actor_id": 1, "action": "stop"})
    assert recorded(fake_world)

    fake_world.load("before")
    assert recorded(fake_world) == []

    await bridge.call(COMMAND, {"actor_id": 1, "action": "stop"})
    assert recorded(fake_world)
    fake_world.generate()
    assert aigod_orders.ORDERS_KEY not in fake_world.ext


def test_the_record_key_is_opted_in_from_the_first_call() -> None:
    world = make_world()
    assert aigod_orders.ORDERS_KEY not in world.saved_ext_keys

    aigod_orders.aigod_actor_order(world, {"actor_id": 1, "action": "stop"})

    assert aigod_orders.ORDERS_KEY in world.saved_ext_keys


# Capabilities and the handler module contract


async def test_capabilities_declare_the_order_command(app: Starlette) -> None:
    client = FakeBridgeClient(app)
    try:
        body = await client.capabilities()
    finally:
        await client.aclose()

    declared = {command["name"]: command for command in body["commands"]}
    assert COMMAND in declared
    assert declared[COMMAND]["category"] == "action"


def test_the_schema_declares_the_contract_arguments() -> None:
    schema = aigod_orders.SCHEMAS[COMMAND]

    assert set(schema["properties"]) == {"actor_id", "action", "x", "y", "target_actor_id"}
    assert schema["required"] == ["actor_id", "action"]
    assert schema["properties"]["action"]["enum"] == list(aigod_orders.ACTIONS)
    # An off-map tile must reach the handler: the schema has no range for x and y.
    assert set(schema["properties"]["x"]) == {"type"}
    assert set(schema["properties"]["y"]) == {"type"}


# The live check module


def test_livecheck_declares_its_wp_and_title() -> None:
    assert g04_orders.WP_ID == "g04"
    assert g04_orders.TITLE
    assert asyncio.iscoroutinefunction(g04_orders.run)


async def test_livecheck_stops_without_a_world() -> None:
    world = make_world()
    world.world_loaded = False
    asked: list[str] = []

    def ask(question: str) -> bool:
        asked.append(question)
        return False

    async with FakeBridgeClient(make_app(world)) as client:
        steps = await g04_orders.run(client, ask)

    assert steps == [(g04_orders.STEP_LOAD, False, steps[0][2])]
    assert "world_loaded" in steps[0][2]
    assert asked
    assert not aigod_orders.orders(world)


@pytest.mark.parametrize(("x", "y"), [(12, 40), (60, 40), (75, 40)])
def test_the_walk_target_is_twenty_tiles_away_and_on_the_map(x: int, y: int) -> None:
    target = g04_orders.walk_target(x, y, 96, 96)

    assert abs(target[0] - x) + abs(target[1] - y) == g04_orders.WALK_TILES
    assert 0 <= target[0] < 96
    assert g04_orders.WALK_MARGIN <= target[1] < 96


async def test_livecheck_walks_a_unit_and_stops_it(fake_world: FakeWorld) -> None:
    asked: list[str] = []
    operations: list[dict[str, Any]] = []
    king = a_king(fake_world)

    async with FakeBridgeClient(make_app(fake_world)) as client:

        class RecordingBridge:
            async def call(self, command: str, args: dict[str, Any] | None = None) -> Any:
                operations.append({"command": command, "args": args or {}})
                return await client.call(command, args or {})

        def ask(question: str) -> bool:
            asked.append(question)
            return True

        steps = await g04_orders.run(RecordingBridge(), ask)

    passed = {name: ok for name, ok, _detail in steps}
    assert passed[g04_orders.STEP_UNIT] is True
    assert passed[g04_orders.STEP_WALK] is True
    assert passed[g04_orders.STEP_WALKED] is True
    assert passed[g04_orders.STEP_STOP] is True
    assert passed[g04_orders.STEP_OFF_MAP] is True
    assert passed[g04_orders.STEP_UNKNOWN_TARGET] is True
    assert passed[g04_orders.STEP_SELF] is True
    # The fake cannot kill a unit, so the dead-actor probe reports what it saw.
    assert g04_orders.STEP_DEAD_TARGET in passed

    orders_sent = [entry for entry in operations if entry["command"] == COMMAND]
    first = orders_sent[0]["args"]
    assert first["action"] == "go_to"
    assert first["actor_id"] == king.id
    assert abs(first["x"] - king.x) + abs(first["y"] - king.y) == g04_orders.WALK_TILES
    assert any(entry["args"].get("action") == "stop" for entry in orders_sent)
    assert asked  # the human confirmed the walk, the stop and the kill

    # The orders are what the fake recorded: nothing was simulated.
    actions = [record["action"] for record in aigod_orders.orders(fake_world)]
    assert actions[:2] == ["go_to", "stop"]


async def test_livecheck_reports_a_refused_order(fake_world: FakeWorld) -> None:
    """A game that answers accepted false fails the walk step instead of hiding it."""

    async with FakeBridgeClient(make_app(fake_world)) as client:

        class RefusingBridge:
            async def call(self, command: str, args: dict[str, Any] | None = None) -> Any:
                if command == COMMAND and (args or {}).get("action") == "go_to":
                    return {"accepted": False, "reason": "no path to the tile"}
                return await client.call(command, args or {})

        steps = await g04_orders.run(RefusingBridge(), lambda _question: True)

    details = {name: (ok, detail) for name, ok, detail in steps}
    assert details[g04_orders.STEP_WALK][0] is False
    assert "no path to the tile" in details[g04_orders.STEP_WALK][1]
    # A refused walk is never confirmed, so the human is not asked to watch it.
    assert g04_orders.STEP_WALKED not in details
