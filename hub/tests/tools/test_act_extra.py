"""Acting tools for the Phase 4 commands (h16): bridge calls, errors and prices.

Covers `equip`, `order_actor`, `start_plot`, `cancel_plot` and `rename` against the fake
bridge: the arguments each tool validates, the bridge command and arguments it sends, the
compact result the god reads, a refusal that leaves the god's mana unchanged, and the
price the pipeline charges from `[tool_tiers]`.
"""

from __future__ import annotations

import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fakes.handlers import aigod_equipment, aigod_orders, aigod_plots
from pydantic import ValidationError

from aigod.contracts.common import Role
from aigod.contracts.config import HubConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Event
from aigod.core.app import build_app
from aigod.core.config import load_balance
from aigod.core.container import ServiceContainer
from aigod.core.episode import JsonlReader
from aigod.core.testing import FixedClock, write_test_importance
from aigod.gods.permissions import can_use
from aigod.tools import ToolContext, ToolResult, load_all

EXTRA_ACT_TOOLS = {"equip", "order_actor", "start_plot", "cancel_plot", "rename"}

# The fixture world: actor 1 is the king of kingdom 1, so it holds no city leadership.
KING = 1
KINGDOM = 2
CITY = 3
SWORD = "sword_iron"


@pytest.fixture
def registry():
    return load_all()


@pytest.fixture
def ctx(bridge) -> ToolContext:
    return ToolContext(
        god=None,  # type: ignore[arg-type]  # the act handlers never read the caller
        container=ServiceContainer(),
        episode=None,  # type: ignore[arg-type]
        clock=FixedClock(datetime(2026, 12, 4, tzinfo=UTC)),
        bridge=bridge,
    )


async def run(registry, ctx: ToolContext, name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Validate like the pipeline does, then call the handler."""
    spec = registry.get(name)
    result: ToolResult = await spec.handler(ctx, spec.params.model_validate(args))
    return result.data


def equipment(world, actor_id: int) -> list[dict[str, Any]]:
    """The rows the fake keeps for one actor."""
    actor = world.actor(actor_id)
    assert actor is not None
    return aigod_equipment.equipment_of(actor)


def orders(world) -> list[dict[str, Any]]:
    """Every order the fake accepted, oldest first."""
    return aigod_orders.orders(world)


def plots(world) -> list[dict[str, Any]]:
    """Every plot the fake holds, oldest first."""
    return aigod_plots._plots(world)


# --- registration ---------------------------------------------------------------------------


def test_every_extra_act_tool_is_registered_for_gods_and_humans(registry) -> None:
    for name in EXTRA_ACT_TOOLS:
        spec = registry.get(name)
        assert spec.group == "act"
        assert spec.acting is True
        assert spec.roles is None
        assert can_use(Role.god, spec)
        assert can_use(Role.human, spec)
        assert not can_use(Role.observer, spec)
        assert not can_use(Role.director, spec)
        assert "intent" in spec.input_schema()["properties"]


def test_each_tool_is_priced_by_its_own_tool_tier(registry) -> None:
    for name in EXTRA_ACT_TOOLS:
        assert registry.get(name).price_key == name
        assert registry.get(name).cost_units is None


def test_every_tool_has_a_row_in_the_balance_file(config_dir: Path) -> None:
    """The parent adds a `[tool_tiers]` row; a tool without one would be free."""
    tool_tiers = load_balance(config_dir / "balance.toml").tool_tiers
    assert EXTRA_ACT_TOOLS <= set(tool_tiers)


# --- equip ----------------------------------------------------------------------------------


async def test_equip_puts_an_item_on_an_actor(registry, ctx, fake_world) -> None:
    result = await run(registry, ctx, "equip", {"actor_id": KING, "item_id": SWORD})
    assert equipment(fake_world, KING) == [
        {"slot": "weapon", "item_id": SWORD, "name": "Iron Sword"}
    ]
    assert result == {
        "ok": True,
        "accepted_count": 1,
        "equipment": [{"slot": "weapon", "item_id": SWORD, "name": "Iron Sword"}],
        "year": 1,
    }


async def test_equip_replaces_what_the_actor_wore_in_that_slot(registry, ctx, fake_world) -> None:
    await run(registry, ctx, "equip", {"actor_id": KING, "item_id": SWORD})
    result = await run(registry, ctx, "equip", {"actor_id": KING, "item_id": "sword_steel"})
    assert result["equipment"] == [
        {"slot": "weapon", "item_id": "sword_steel", "name": "Steel Sword"}
    ]
    assert equipment(fake_world, KING) == result["equipment"]


async def test_equip_unknown_item_is_bad_args_with_suggestions(registry, ctx, fake_world) -> None:
    with pytest.raises(HubError) as error:
        await run(registry, ctx, "equip", {"actor_id": KING, "item_id": "sword_irn"})
    assert error.value.code == HubErrorCode.BAD_ARGS
    assert SWORD in error.value.detail["did_you_mean"]
    assert error.value.detail["bridge_code"] == "UNKNOWN_ASSET"
    assert equipment(fake_world, KING) == []


async def test_equip_missing_actor_is_bad_args(registry, ctx) -> None:
    with pytest.raises(HubError) as error:
        await run(registry, ctx, "equip", {"actor_id": 9999, "item_id": SWORD})
    assert error.value.code == HubErrorCode.BAD_ARGS
    assert "not found" in error.value.message


@pytest.mark.parametrize(
    "args",
    [
        {"actor_id": KING},
        {"actor_id": KING, "item_id": ""},
        {"actor_id": KING, "item_id": "x" * 65},
        {"actor_id": -1, "item_id": SWORD},
        {"item_id": SWORD},
    ],
)
def test_equip_arguments_are_validated(registry, args) -> None:
    with pytest.raises(ValidationError):
        registry.get("equip").params.model_validate(args)


# --- order_actor ----------------------------------------------------------------------------


async def test_order_actor_sends_the_actor_to_a_tile(registry, ctx, fake_world) -> None:
    result = await run(
        registry, ctx, "order_actor", {"actor_id": KING, "action": "go_to", "x": 20, "y": 21}
    )
    assert orders(fake_world) == [
        {
            "actor_id": KING,
            "action": "go_to",
            "x": 20,
            "y": 21,
            "target_actor_id": None,
            "year": 1,
        }
    ]
    assert result == {"ok": True, "accepted_count": 1, "accepted": True, "year": 1}


async def test_order_actor_points_the_actor_at_another(registry, ctx, fake_world) -> None:
    result = await run(
        registry, ctx, "order_actor", {"actor_id": KING, "action": "attack", "target_actor_id": 11}
    )
    assert orders(fake_world)[0]["target_actor_id"] == 11
    assert orders(fake_world)[0]["x"] is None
    assert result["accepted"] is True


async def test_order_actor_stops_the_actor(registry, ctx, fake_world) -> None:
    result = await run(registry, ctx, "order_actor", {"actor_id": KING, "action": "stop"})
    assert orders(fake_world) == [
        {
            "actor_id": KING,
            "action": "stop",
            "x": None,
            "y": None,
            "target_actor_id": None,
            "year": 1,
        }
    ]
    assert result["accepted"] is True


async def test_a_go_to_the_actor_cannot_path_to_reports_the_refusal(
    registry, ctx, fake_world
) -> None:
    """The game answered `accepted: false`; the call ran, so nothing is refunded."""
    fake_world.ext["unreachable_tiles"] = {(20, 21)}
    result = await run(
        registry, ctx, "order_actor", {"actor_id": KING, "action": "go_to", "x": 20, "y": 21}
    )
    assert result == {
        "ok": True,
        "accepted_count": 0,
        "accepted": False,
        "reason": "no path to the tile",
        "year": 1,
    }


async def test_order_actor_unknown_actor_is_bad_args(registry, ctx) -> None:
    with pytest.raises(HubError) as error:
        await run(registry, ctx, "order_actor", {"actor_id": 9999, "action": "stop"})
    assert error.value.code == HubErrorCode.BAD_ARGS
    assert "not found" in error.value.message


@pytest.mark.parametrize(
    "args",
    [
        {"action": "go_to", "x": 20},
        {"action": "go_to", "y": 20},
        {"action": "go_to", "x": 20, "y": 20, "target_actor_id": 11},
        {"action": "attack"},
        {"action": "attack", "target_actor_id": 11, "x": 20},
        {"action": "attack", "target_actor_id": 11, "y": 20},
        {"action": "stop", "x": 20, "y": 20},
        {"action": "stop", "target_actor_id": 11},
        {"action": "fly"},
        {},
    ],
)
def test_order_actor_arguments_must_match_the_action(registry, args) -> None:
    with pytest.raises(ValidationError):
        registry.get("order_actor").params.model_validate({"actor_id": KING, **args})


def test_order_actor_never_attacks_the_actor_itself(registry) -> None:
    with pytest.raises(ValidationError):
        registry.get("order_actor").params.model_validate(
            {"actor_id": KING, "action": "attack", "target_actor_id": KING}
        )


# --- plots ----------------------------------------------------------------------------------


async def test_start_plot_returns_the_plot_id(registry, ctx, fake_world) -> None:
    result = await run(
        registry, ctx, "start_plot", {"author_actor_id": KING, "type_id": "new_book"}
    )
    assert result == {"ok": True, "accepted_count": 1, "plot_id": 1, "year": 1}
    assert plots(fake_world)[0]["state"] == "active"
    assert plots(fake_world)[0]["type_id"] == "new_book"
    assert plots(fake_world)[0]["author_actor_id"] == KING


async def test_start_plot_unknown_type_is_bad_args_with_suggestions(registry, ctx) -> None:
    with pytest.raises(HubError) as error:
        await run(registry, ctx, "start_plot", {"author_actor_id": KING, "type_id": "rebellio"})
    assert error.value.code == HubErrorCode.BAD_ARGS
    assert "rebellion" in error.value.detail["did_you_mean"]
    assert error.value.detail["bridge_code"] == "UNKNOWN_ASSET"


async def test_start_plot_a_role_the_author_lacks_is_game_rejected(registry, ctx) -> None:
    with pytest.raises(HubError) as error:
        await run(
            registry, ctx, "start_plot", {"author_actor_id": KING, "type_id": "culture_divide"}
        )
    assert error.value.code == HubErrorCode.GAME_REJECTED
    assert "author role" in error.value.message


async def test_start_plot_when_the_author_has_one_is_game_rejected(registry, ctx) -> None:
    await run(registry, ctx, "start_plot", {"author_actor_id": KING, "type_id": "new_book"})
    with pytest.raises(HubError) as error:
        await run(registry, ctx, "start_plot", {"author_actor_id": KING, "type_id": "new_book"})
    assert error.value.code == HubErrorCode.GAME_REJECTED
    assert "already has a plot" in error.value.message


@pytest.mark.parametrize(
    "args",
    [
        {"author_actor_id": 0, "type_id": "new_book"},
        {"author_actor_id": KING},
        {"author_actor_id": KING, "type_id": ""},
        {"author_actor_id": KING, "type_id": "x" * 65},
    ],
)
def test_start_plot_arguments_are_validated(registry, args) -> None:
    with pytest.raises(ValidationError):
        registry.get("start_plot").params.model_validate(args)


async def test_cancel_plot_cancels_an_active_plot(registry, ctx, fake_world) -> None:
    started = await run(
        registry, ctx, "start_plot", {"author_actor_id": KING, "type_id": "new_book"}
    )
    result = await run(registry, ctx, "cancel_plot", {"plot_id": started["plot_id"]})
    assert result == {"ok": True, "accepted_count": 1, "year": 1}
    assert plots(fake_world)[0]["state"] == "cancelled"


async def test_cancel_plot_unknown_plot_is_bad_args(registry, ctx) -> None:
    with pytest.raises(HubError) as error:
        await run(registry, ctx, "cancel_plot", {"plot_id": 99})
    assert error.value.code == HubErrorCode.BAD_ARGS
    assert error.value.message == "plot 99 not found"


async def test_cancel_plot_twice_is_game_rejected(registry, ctx) -> None:
    started = await run(
        registry, ctx, "start_plot", {"author_actor_id": KING, "type_id": "new_book"}
    )
    await run(registry, ctx, "cancel_plot", {"plot_id": started["plot_id"]})
    with pytest.raises(HubError) as error:
        await run(registry, ctx, "cancel_plot", {"plot_id": started["plot_id"]})
    assert error.value.code == HubErrorCode.GAME_REJECTED
    assert "not active" in error.value.message


@pytest.mark.parametrize("args", [{"plot_id": 0}, {"plot_id": -1}, {}])
def test_cancel_plot_arguments_are_validated(registry, args) -> None:
    with pytest.raises(ValidationError):
        registry.get("cancel_plot").params.model_validate(args)


# --- rename ---------------------------------------------------------------------------------


async def test_rename_an_actor(registry, ctx, fake_world) -> None:
    result = await run(
        registry, ctx, "rename", {"kind": "actor", "id": KING, "name": "  Aden the Bold "}
    )
    assert fake_world.actor(KING).name == "Aden the Bold"
    assert result == {
        "ok": True,
        "accepted_count": 1,
        "kind": "actor",
        "id": KING,
        "name": "Aden the Bold",
        "year": 1,
    }


async def test_rename_a_kingdom(registry, ctx, fake_world) -> None:
    result = await run(
        registry, ctx, "rename", {"kind": "kingdom", "id": KINGDOM, "name": "Eldergrove II"}
    )
    assert fake_world.kingdom(KINGDOM).name == "Eldergrove II"
    assert result["name"] == "Eldergrove II" and result["kind"] == "kingdom"


async def test_rename_a_city(registry, ctx, fake_world) -> None:
    result = await run(registry, ctx, "rename", {"kind": "city", "id": CITY, "name": "Elderwatch"})
    assert fake_world.city(CITY).name == "Elderwatch"
    assert result["name"] == "Elderwatch" and result["kind"] == "city"


@pytest.mark.parametrize(
    ("kind", "object_id", "message"),
    [("kingdom", 99, "kingdom 99 not found"), ("city", 99, "city 99 not found")],
)
async def test_rename_an_unknown_object_is_bad_args(
    registry, ctx, kind, object_id, message
) -> None:
    with pytest.raises(HubError) as error:
        await run(registry, ctx, "rename", {"kind": kind, "id": object_id, "name": "Nowhere"})
    assert error.value.code == HubErrorCode.BAD_ARGS
    assert error.value.message == message


@pytest.mark.parametrize(
    "args",
    [
        {"kind": "house", "id": 1, "name": "New"},
        {"kind": "actor", "id": KING, "name": ""},
        {"kind": "actor", "id": KING, "name": "   "},
        {"kind": "actor", "id": KING, "name": "x" * 41},
        {"kind": "actor", "id": KING, "name": "bad\nname"},
        {"kind": "actor", "id": -1, "name": "New"},
        {"kind": "actor", "name": "New"},
    ],
)
def test_rename_arguments_are_validated(registry, args) -> None:
    with pytest.raises(ValidationError):
        registry.get("rename").params.model_validate(args)


# --- bridge failures ------------------------------------------------------------------------


class MissingCommandBridge:
    """Forwards every call to a command name the fake bridge does not know."""

    def __init__(self, bridge) -> None:
        self._bridge = bridge

    async def call(self, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        return await self._bridge.call("aigod_no_such_command", args)

    async def health(self) -> dict[str, Any]:
        return await self._bridge.health()


@pytest.mark.parametrize(
    ("tool", "args", "command"),
    [
        ("equip", {"actor_id": KING, "item_id": SWORD}, "aigod_actor_equip"),
        ("order_actor", {"actor_id": KING, "action": "stop"}, "aigod_actor_order"),
        ("start_plot", {"author_actor_id": KING, "type_id": "new_book"}, "aigod_plot_start"),
        ("cancel_plot", {"plot_id": 1}, "aigod_plot_cancel"),
        ("rename", {"kind": "city", "id": CITY, "name": "Newname"}, "aigod_city_set"),
    ],
)
async def test_a_missing_bridge_command_is_internal(registry, ctx, tool, args, command) -> None:
    broken = ToolContext(
        ctx.god, ctx.container, ctx.episode, ctx.clock, MissingCommandBridge(ctx.bridge)
    )
    with pytest.raises(HubError) as error:
        await run(registry, broken, tool, args)
    assert error.value.code == HubErrorCode.INTERNAL
    assert error.value.message == f"bridge command missing: {command}"


async def test_year_is_null_when_the_world_time_command_fails(registry, ctx, monkeypatch) -> None:
    original = ctx.bridge.call

    async def call(name, args=None):
        if name == "aigod_world_time":
            raise HubError(HubErrorCode.GAME_REJECTED, "no world loaded")
        return await original(name, args)

    monkeypatch.setattr(ctx.bridge, "call", call)
    result = await run(registry, ctx, "equip", {"actor_id": KING, "item_id": SWORD})
    assert result["ok"] is True and result["year"] is None


# --- pipeline: the mana and the published action ---------------------------------------------

GOD_TOKEN = "h16-test-god"
GODS_TOML = """
[[god]]
id = "ignis"
role = "god"
token_env = "H16_GOD_TOKEN"
persona = "gardener"
patron_kingdom = 1
mana = { start = 100, max = 300, regen_per_year = 10 }
"""


@pytest.fixture
def hub_app(tmp_path: Path, monkeypatch, bridge, config_dir: Path):
    """An app with the committed balance file, so `[tool_tiers]` really prices a call."""
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    (cfg_dir / "gods.toml").write_text(GODS_TOML, encoding="utf-8")
    write_test_importance(cfg_dir)
    shutil.copyfile(config_dir / "balance.toml", cfg_dir / "balance.toml")
    monkeypatch.setenv("AIGOD_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("H16_GOD_TOKEN", GOD_TOKEN)
    monkeypatch.setenv("H16_BRIDGE_TOKEN", "h16-test-bridge")
    config = HubConfig.model_validate(
        {
            "hub": {
                "host": "127.0.0.1",
                "port": 8730,
                "episodes_dir": str(tmp_path / "episodes"),
                "data_dir": str(tmp_path / "data"),
            },
            "bridge": {"url": "http://127.0.0.1:8723", "token_env": "H16_BRIDGE_TOKEN"},
            "game": {"dir": str(tmp_path / "game"), "stats_db": str(tmp_path / "stats.s3db")},
            "events": {"poll_interval_s": 1.0},
            "snapshots": {"every_years": 25, "keep": 12, "pre_destructive": True},
            "obs": {"enabled": False, "url": "ws://127.0.0.1:4455", "password_env": "OBS_PASSWORD"},
            "tts": {"engine": "kokoro", "live_playback": False},
            "images": {"backend": "local_file"},
        }
    )
    app = build_app(config, episode_slug="act-extra-test", config_dir=cfg_dir)
    app.container.set("bridge_port", bridge)
    return app


@pytest.fixture
def call(hub_app):
    """Call a tool through the pipeline as the god `ignis`."""
    identity = hub_app.container.get("god_registry").get("ignis")
    pipeline = hub_app.container.get("tool_pipeline")

    async def run_tool(tool: str, args: dict[str, Any]) -> ToolResult:
        return await pipeline.call(identity, tool, args, via="runner")

    return run_tool


async def mana(hub_app) -> int:
    return await hub_app.container.get("mana_ledger").balance("ignis")


async def test_equip_charges_the_minor_tier(hub_app, call) -> None:
    result = await call("equip", {"actor_id": KING, "item_id": SWORD, "intent": "arm my king"})
    assert result.data["mana_left"] == 95  # minor is 5 in balance.toml
    assert await mana(hub_app) == 95


async def test_order_actor_charges_the_minor_tier(hub_app, call) -> None:
    result = await call("order_actor", {"actor_id": KING, "action": "stop"})
    assert result.data["mana_left"] == 95
    assert await mana(hub_app) == 95


async def test_rename_charges_the_minor_tier(hub_app, call) -> None:
    result = await call("rename", {"kind": "city", "id": CITY, "name": "Elderwatch"})
    assert result.data["mana_left"] == 95
    assert await mana(hub_app) == 95


async def test_start_plot_charges_the_major_tier(hub_app, call) -> None:
    result = await call("start_plot", {"author_actor_id": KING, "type_id": "new_book"})
    assert result.data["mana_left"] == 50  # major is 50 in balance.toml
    assert await mana(hub_app) == 50


async def test_cancel_plot_charges_the_minor_tier(hub_app, call) -> None:
    started = await call("start_plot", {"author_actor_id": KING, "type_id": "new_book"})
    result = await call("cancel_plot", {"plot_id": started.data["plot_id"]})
    assert result.data["mana_left"] == 45  # 100 - major 50 - minor 5
    assert await mana(hub_app) == 45


async def test_a_refused_plot_start_leaves_the_mana_unchanged(hub_app, call) -> None:
    with pytest.raises(HubError) as error:
        await call("start_plot", {"author_actor_id": KING, "type_id": "culture_divide"})
    assert error.value.code == HubErrorCode.GAME_REJECTED
    assert await mana(hub_app) == 100


async def test_a_failed_equip_leaves_the_mana_unchanged(hub_app, call) -> None:
    with pytest.raises(HubError) as error:
        await call("equip", {"actor_id": KING, "item_id": "sword_irn"})
    assert error.value.code == HubErrorCode.BAD_ARGS
    assert await mana(hub_app) == 100


async def test_a_refused_plot_cancel_leaves_the_mana_unchanged(hub_app, call) -> None:
    started = await call("start_plot", {"author_actor_id": KING, "type_id": "new_book"})
    args = {"plot_id": started.data["plot_id"]}
    await call("cancel_plot", args)
    before = await mana(hub_app)

    with pytest.raises(HubError) as error:
        await call("cancel_plot", args)
    assert error.value.code == HubErrorCode.GAME_REJECTED
    assert "not active" in error.value.message
    assert await mana(hub_app) == before


async def test_a_failed_rename_leaves_the_mana_unchanged(hub_app, call) -> None:
    with pytest.raises(HubError) as error:
        await call("rename", {"kind": "kingdom", "id": 99, "name": "Nowhere"})
    assert error.value.code == HubErrorCode.BAD_ARGS
    assert error.value.message == "kingdom 99 not found"
    assert await mana(hub_app) == 100


async def test_a_refused_order_keeps_the_mana_spent(hub_app, call, fake_world) -> None:
    """`accepted: false` is the game's answer, not an error, so the call counts."""
    fake_world.ext["unreachable_tiles"] = {(20, 21)}
    result = await call("order_actor", {"actor_id": KING, "action": "go_to", "x": 20, "y": 21})
    assert result.data["accepted"] is False
    assert await mana(hub_app) == 95


async def test_the_pipeline_publishes_the_god_action(hub_app, call) -> None:
    await call("equip", {"actor_id": KING, "item_id": SWORD, "intent": "arm my king"})
    episode = hub_app.container.get("episode")
    events = list(JsonlReader(Path(episode.path) / "events.jsonl", Event))
    actions = [event for event in events if event.type == "god_action"]
    assert len(actions) == 1
    assert actions[0].params["tool"] == "equip"
    assert actions[0].params["args"] == {"actor_id": KING, "item_id": SWORD}
    assert actions[0].params["cost"] == 5
    assert actions[0].caused_by == "ignis"
