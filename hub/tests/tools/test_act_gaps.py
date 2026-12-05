"""`unequip`, `recolor_kingdom` and `list_plots` (h16b): arguments, bridge calls, prices.

Covers the three tools against the fake bridge: the command and the arguments each one
sends, the compact result a god reads, the arguments that never reach the bridge, the
errors the bridge reports, the price the pipeline charges from `[tool_tiers]`, and a
refusal that leaves the god's mana unchanged.
"""

from __future__ import annotations

import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fakes.handlers import aigod_equipment, aigod_plots
from pydantic import ValidationError

from aigod.contracts.common import Role
from aigod.contracts.config import HubConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.app import build_app
from aigod.core.config import load_balance
from aigod.core.container import ServiceContainer
from aigod.core.testing import FixedClock, write_test_importance
from aigod.gods.permissions import can_use
from aigod.tools import ToolContext, ToolResult, load_all

ACTING_GAP_TOOLS = {"unequip", "recolor_kingdom"}

# The fixture world: actor 1 is the king of kingdom 1, so it holds no city leadership.
KING = 1
KINGDOM = 2  # wears #4f9d4f, swatch 1 of the fake palette
SWATCH = 3  # #a63c3c
SWATCH_HEX = "#a63c3c"
SWORD = "sword_iron"


class RecordingBridge:
    """A bridge that keeps every call it forwards, so a test can read what was sent."""

    def __init__(self, bridge: Any) -> None:
        self._bridge = bridge
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call(self, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        self.calls.append((name, dict(args or {})))
        return await self._bridge.call(name, args)

    async def health(self) -> dict[str, Any]:
        return await self._bridge.health()

    def commands(self) -> list[str]:
        """The commands called so far, oldest first."""
        return [name for name, _ in self.calls]

    def args_for(self, command: str) -> list[dict[str, Any]]:
        """The arguments of each call to one command, oldest first."""
        return [args for name, args in self.calls if name == command]


@pytest.fixture
def registry():
    return load_all()


@pytest.fixture
def recorder(bridge) -> RecordingBridge:
    return RecordingBridge(bridge)


@pytest.fixture
def ctx(recorder) -> ToolContext:
    return ToolContext(
        god=None,  # type: ignore[arg-type]  # the handlers never read the caller
        container=ServiceContainer(),
        episode=None,  # type: ignore[arg-type]
        clock=FixedClock(datetime(2026, 12, 5, tzinfo=UTC)),
        bridge=recorder,
    )


async def run(registry, ctx: ToolContext, name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Validate like the pipeline does, then call the handler."""
    spec = registry.get(name)
    result: ToolResult = await spec.handler(ctx, spec.params.model_validate(args))
    return result.data


def equipment(world, actor_id: int) -> list[dict[str, Any]]:
    """The equipment rows the fake keeps for one actor."""
    actor = world.actor(actor_id)
    assert actor is not None
    return aigod_equipment.equipment_of(actor)


def plots(world) -> list[dict[str, Any]]:
    """Every plot the fake holds, oldest first."""
    return aigod_plots._plots(world)


async def start_plots(registry, ctx: ToolContext, authors: list[int]) -> list[int]:
    """Start one `new_book` plot per author and return the ids, oldest first."""
    ids = []
    for author in authors:
        result = await run(
            registry, ctx, "start_plot", {"author_actor_id": author, "type_id": "new_book"}
        )
        ids.append(result["plot_id"])
    return ids


# --- registration ---------------------------------------------------------------------------


def test_every_acting_gap_tool_is_registered_for_gods_and_humans(registry) -> None:
    for name in ACTING_GAP_TOOLS:
        spec = registry.get(name)
        assert spec.group == "act"
        assert spec.acting is True
        assert spec.roles is None
        assert can_use(Role.god, spec)
        assert can_use(Role.human, spec)
        assert not can_use(Role.observer, spec)
        assert not can_use(Role.director, spec)
        assert not can_use(Role.narrator, spec)
        assert "intent" in spec.input_schema()["properties"]


def test_the_plot_list_is_a_free_observe_tool_for_every_role(registry) -> None:
    spec = registry.get("list_plots")
    assert spec.group == "observe"
    assert spec.acting is False
    assert spec.roles is None
    assert spec.price_key is None
    assert spec.cost_units is None
    for role in Role:
        if role is Role.audience:
            continue
        assert can_use(role, spec), role
    # a05: the audience identity may use only act tools (CONTRACTS 8.1).
    assert not can_use(Role.audience, spec)
    assert "intent" not in spec.input_schema()["properties"]


def test_each_acting_gap_tool_is_priced_by_its_own_tool_tier(registry) -> None:
    for name in ACTING_GAP_TOOLS:
        assert registry.get(name).price_key == name
        assert registry.get(name).cost_units is None


def test_the_balance_file_prices_both_acting_tools(config_dir: Path) -> None:
    """The parent adds the `[tool_tiers]` rows; a tool without one would be free."""
    tool_tiers = load_balance(config_dir / "balance.toml").tool_tiers
    assert ACTING_GAP_TOOLS <= set(tool_tiers)


# --- unequip --------------------------------------------------------------------------------


async def test_unequip_takes_the_item_off_the_slot(registry, ctx, fake_world) -> None:
    await run(registry, ctx, "equip", {"actor_id": KING, "item_id": SWORD})
    assert equipment(fake_world, KING) == [
        {"slot": "weapon", "item_id": SWORD, "name": "Iron Sword"}
    ]
    result = await run(registry, ctx, "unequip", {"actor_id": KING, "slot": "weapon"})
    assert equipment(fake_world, KING) == []
    assert result == {"ok": True, "accepted_count": 1, "equipment": [], "year": 1}


async def test_unequip_an_empty_slot_succeeds(registry, ctx, fake_world) -> None:
    result = await run(registry, ctx, "unequip", {"actor_id": KING, "slot": "ring"})
    assert result == {"ok": True, "accepted_count": 1, "equipment": [], "year": 1}
    assert equipment(fake_world, KING) == []


async def test_unequip_an_unknown_actor_passes_the_bridge_error_through(registry, ctx) -> None:
    with pytest.raises(HubError) as error:
        await run(registry, ctx, "unequip", {"actor_id": 9999, "slot": "weapon"})
    assert error.value.code == HubErrorCode.BAD_ARGS
    assert error.value.message == "actor 9999 not found"
    assert error.value.detail["bridge_code"] == "BAD_ARGS"


@pytest.mark.parametrize(
    "args",
    [
        {"actor_id": KING, "slot": "shield"},
        {"actor_id": KING, "slot": ""},
        {"actor_id": -1, "slot": "weapon"},
        {"actor_id": True, "slot": "weapon"},
        {"slot": "weapon"},
        {"actor_id": KING},
        {},
    ],
)
def test_unequip_arguments_are_validated(registry, args) -> None:
    with pytest.raises(ValidationError):
        registry.get("unequip").params.model_validate(args)


# --- recolor_kingdom ------------------------------------------------------------------------


async def test_recolor_kingdom_sends_only_the_kingdom_and_the_swatch(
    registry, ctx, recorder, fake_world
) -> None:
    result = await run(
        registry, ctx, "recolor_kingdom", {"kingdom_id": KINGDOM, "color_index": SWATCH}
    )
    assert recorder.args_for("aigod_kingdom_set") == [
        {"kingdom_id": KINGDOM, "color_index": SWATCH}
    ]
    assert fake_world.kingdom(KINGDOM).color_hex == SWATCH_HEX
    assert result == {
        "ok": True,
        "accepted_count": 1,
        "kingdom_id": KINGDOM,
        "color_hex": SWATCH_HEX,
        "year": 1,
    }


async def test_recolor_kingdom_leaves_the_name_alone(registry, ctx, fake_world) -> None:
    before = fake_world.kingdom(KINGDOM).name
    await run(registry, ctx, "recolor_kingdom", {"kingdom_id": KINGDOM, "color_index": SWATCH})
    assert fake_world.kingdom(KINGDOM).name == before


async def test_recolor_kingdom_an_index_past_the_palette_is_bad_args(
    registry, ctx, fake_world
) -> None:
    with pytest.raises(HubError) as error:
        await run(registry, ctx, "recolor_kingdom", {"kingdom_id": KINGDOM, "color_index": 99})
    assert error.value.code == HubErrorCode.BAD_ARGS
    assert "must be between 0 and" in error.value.message
    assert error.value.detail["bridge_code"] == "BAD_ARGS"
    assert fake_world.kingdom(KINGDOM).color_hex == "#4f9d4f"


async def test_recolor_kingdom_an_unknown_kingdom_is_bad_args(registry, ctx) -> None:
    with pytest.raises(HubError) as error:
        await run(registry, ctx, "recolor_kingdom", {"kingdom_id": 99, "color_index": 0})
    assert error.value.code == HubErrorCode.BAD_ARGS
    assert error.value.message == "kingdom 99 not found"


@pytest.mark.parametrize(
    "args",
    [
        {"kingdom_id": KINGDOM, "color_index": -1},
        {"kingdom_id": KINGDOM, "color_index": True},
        {"kingdom_id": -1, "color_index": 0},
        {"kingdom_id": True, "color_index": 0},
        {"kingdom_id": KINGDOM},
        {"color_index": 0},
        {},
    ],
)
def test_recolor_kingdom_arguments_are_validated(registry, args) -> None:
    with pytest.raises(ValidationError):
        registry.get("recolor_kingdom").params.model_validate(args)


# --- list_plots -----------------------------------------------------------------------------


async def test_list_plots_pages_the_plots(registry, ctx, recorder, fake_world) -> None:
    await start_plots(registry, ctx, [1, 2, 3])
    first = await run(registry, ctx, "list_plots", {"limit": 2})
    assert recorder.args_for("aigod_plots_list")[-1] == {"limit": 2, "offset": 0}
    assert first["plots"] == [
        {
            "id": 1,
            "type_id": "new_book",
            "author_actor_id": 1,
            "state": "active",
            "progress": 0.0,
        },
        {
            "id": 2,
            "type_id": "new_book",
            "author_actor_id": 2,
            "state": "active",
            "progress": 0.0,
        },
    ]
    assert first["has_more"] is True

    second = await run(registry, ctx, "list_plots", {"limit": 2, "offset": 2})
    assert recorder.args_for("aigod_plots_list")[-1] == {"limit": 2, "offset": 2}
    assert [row["id"] for row in second["plots"]] == [3]
    assert second["has_more"] is False


async def test_list_plots_rounds_progress_to_two_decimals(registry, ctx, fake_world) -> None:
    await start_plots(registry, ctx, [KING])
    plots(fake_world)[0]["progress_current"] = 1.0  # `new_book` needs 60, so 1/60
    result = await run(registry, ctx, "list_plots", {})
    assert result["plots"][0]["progress"] == 0.02


async def test_list_plots_asks_for_twenty_rows_by_default(registry, ctx, recorder) -> None:
    await run(registry, ctx, "list_plots", {})
    assert recorder.args_for("aigod_plots_list") == [{"limit": 20, "offset": 0}]


@pytest.mark.parametrize("args", [{"limit": 0}, {"limit": 51}, {"offset": -1}, {"limit": True}])
def test_list_plots_arguments_are_validated(registry, args) -> None:
    with pytest.raises(ValidationError):
        registry.get("list_plots").params.model_validate(args)


def test_list_plots_accepts_the_edges_of_its_page(registry) -> None:
    args = registry.get("list_plots").params.model_validate({"limit": 50, "offset": 0})
    assert (args.limit, args.offset) == (50, 0)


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
        ("unequip", {"actor_id": KING, "slot": "weapon"}, "aigod_actor_unequip"),
        ("recolor_kingdom", {"kingdom_id": KINGDOM, "color_index": SWATCH}, "aigod_kingdom_set"),
        ("list_plots", {}, "aigod_plots_list"),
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


# --- pipeline: the mana a call costs and a refusal refunds ----------------------------------

GOD_TOKEN = "h16b-test-god"
GODS_TOML = """
[[god]]
id = "ignis"
role = "god"
token_env = "H16B_GOD_TOKEN"
persona = "gardener"
patron_kingdom = 1
mana = { start = 100, max = 300, regen_per_year = 10 }
"""


@pytest.fixture
def hub_app(tmp_path: Path, monkeypatch, recorder, config_dir: Path):
    """An app with the committed balance file, so `[tool_tiers]` really prices a call."""
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    (cfg_dir / "gods.toml").write_text(GODS_TOML, encoding="utf-8")
    write_test_importance(cfg_dir)
    shutil.copyfile(config_dir / "balance.toml", cfg_dir / "balance.toml")
    monkeypatch.setenv("AIGOD_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("H16B_GOD_TOKEN", GOD_TOKEN)
    monkeypatch.setenv("H16B_BRIDGE_TOKEN", "h16b-test-bridge")
    config = HubConfig.model_validate(
        {
            "hub": {
                "host": "127.0.0.1",
                "port": 8731,
                "episodes_dir": str(tmp_path / "episodes"),
                "data_dir": str(tmp_path / "data"),
            },
            "bridge": {"url": "http://127.0.0.1:8723", "token_env": "H16B_BRIDGE_TOKEN"},
            "game": {"dir": str(tmp_path / "game"), "stats_db": str(tmp_path / "stats.s3db")},
            "events": {"poll_interval_s": 1.0},
            "snapshots": {"every_years": 25, "keep": 12, "pre_destructive": True},
            "obs": {"enabled": False, "url": "ws://127.0.0.1:4455", "password_env": "OBS_PASSWORD"},
            "tts": {"engine": "kokoro", "live_playback": False},
            "images": {"backend": "local_file"},
        }
    )
    app = build_app(config, episode_slug="act-gaps-test", config_dir=cfg_dir)
    app.container.set("bridge_port", recorder)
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


async def test_unequip_charges_the_minor_tier(hub_app, call) -> None:
    result = await call("unequip", {"actor_id": KING, "slot": "weapon", "intent": "disarm"})
    assert result.data["mana_left"] == 95  # minor is 5 in balance.toml
    assert await mana(hub_app) == 95


async def test_a_failed_unequip_leaves_the_mana_unchanged(hub_app, call) -> None:
    with pytest.raises(HubError) as error:
        await call("unequip", {"actor_id": 9999, "slot": "weapon"})
    assert error.value.code == HubErrorCode.BAD_ARGS
    assert await mana(hub_app) == 100


async def test_a_bad_slot_is_bad_args_before_any_bridge_call(hub_app, call, recorder) -> None:
    with pytest.raises(HubError) as error:
        await call("unequip", {"actor_id": KING, "slot": "shield"})
    assert error.value.code == HubErrorCode.BAD_ARGS
    assert "aigod_actor_unequip" not in recorder.commands()
    assert await mana(hub_app) == 100


async def test_recolor_kingdom_charges_the_minor_tier(hub_app, call, fake_world) -> None:
    result = await call("recolor_kingdom", {"kingdom_id": KINGDOM, "color_index": SWATCH})
    assert result.data["mana_left"] == 95
    assert await mana(hub_app) == 95
    assert fake_world.kingdom(KINGDOM).color_hex == SWATCH_HEX


async def test_a_refused_recolor_leaves_the_mana_unchanged(hub_app, call, fake_world) -> None:
    with pytest.raises(HubError) as error:
        await call("recolor_kingdom", {"kingdom_id": KINGDOM, "color_index": 99})
    assert error.value.code == HubErrorCode.BAD_ARGS
    assert await mana(hub_app) == 100
    assert fake_world.kingdom(KINGDOM).color_hex == "#4f9d4f"


@pytest.mark.parametrize("color_index", [-1, True])
async def test_a_negative_or_bool_swatch_is_bad_args_before_the_bridge(
    hub_app, call, recorder, color_index
) -> None:
    with pytest.raises(HubError) as error:
        await call("recolor_kingdom", {"kingdom_id": KINGDOM, "color_index": color_index})
    assert error.value.code == HubErrorCode.BAD_ARGS
    assert "aigod_kingdom_set" not in recorder.commands()
    assert await mana(hub_app) == 100


async def test_list_plots_is_free_through_the_pipeline(hub_app, call) -> None:
    result = await call("list_plots", {})
    assert result.data == {"plots": [], "has_more": False}
    assert await mana(hub_app) == 100
