"""Acting tools (h05): bridge commands, compact results, errors and macro pricing."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from aigod.contracts.common import Role
from aigod.contracts.config import HubConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.app import build_app
from aigod.core.container import ServiceContainer
from aigod.core.testing import FixedClock, write_test_importance
from aigod.gods.permissions import can_use
from aigod.tools import ToolContext, ToolResult, load_all
from aigod.tools._macros import MAX_STAMPS, TilePoint, area_stamps

ACT_TOOLS = {
    "cast",
    "cast_path",
    "cast_area",
    "spawn",
    "paint",
    "edit_actor",
    "set_law",
    "set_age",
    "start_war",
    "end_war",
    "make_alliance",
    "dissolve_alliance",
    "incite_rebellion",
}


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


def calls(fake_world, name: str) -> list[dict[str, Any]]:
    return [entry["args"] for entry in fake_world.power_log if entry["name"] == name]


# --- registration ---------------------------------------------------------------------------


def test_every_act_tool_is_registered_for_gods_and_humans(registry) -> None:
    for name in ACT_TOOLS:
        spec = registry.get(name)
        assert spec.group == "act"
        assert spec.acting is True
        assert spec.roles is None
        assert can_use(Role.god, spec)
        assert can_use(Role.human, spec)
        assert not can_use(Role.observer, spec)
        assert not can_use(Role.director, spec)
        assert "intent" in spec.input_schema()["properties"]


def test_cast_tools_are_priced_by_power_and_macros_have_cost_units(registry) -> None:
    for name in ("cast", "cast_path", "cast_area"):
        assert registry.get(name).price_key == "power"
    assert registry.get("cast").cost_units is None
    assert registry.get("cast_path").cost_units is not None
    assert registry.get("cast_area").cost_units is not None
    for name in ACT_TOOLS - {"cast", "cast_path", "cast_area"}:
        assert registry.get(name).price_key == name
        assert registry.get(name).cost_units is None


# --- cast -----------------------------------------------------------------------------------


async def test_cast_one_pulse_calls_invoke_power(registry, ctx, fake_world) -> None:
    result = await run(registry, ctx, "cast", {"power_id": "bless", "x": 30, "y": 31})
    assert calls(fake_world, "invoke_power") == [{"power_id": "bless", "x": 30, "y": 31}]
    assert result == {"ok": True, "accepted_count": 1, "via": "click_action", "year": 1}


async def test_cast_with_radius_pulses_and_drag_sends_all_of_them(
    registry, ctx, fake_world
) -> None:
    result = await run(
        registry,
        ctx,
        "cast",
        {
            "power_id": "rain",
            "x": 20,
            "y": 20,
            "radius": 4,
            "pulses": 12,
            "to": {"x": 30, "y": 25},
        },
    )
    assert calls(fake_world, "invoke_power") == [
        {"power_id": "rain", "x": 20, "y": 20, "radius": 4, "pulses": 12, "x2": 30, "y2": 25}
    ]
    assert result["accepted_count"] == 12
    assert result["via"] == "click_brush_action"


async def test_cast_with_pulses_only_does_not_send_a_drag(registry, ctx, fake_world) -> None:
    await run(registry, ctx, "cast", {"power_id": "fire", "x": 20, "y": 20, "pulses": 5})
    assert calls(fake_world, "invoke_power") == [
        {"power_id": "fire", "x": 20, "y": 20, "pulses": 5}
    ]


async def test_cast_to_needs_more_than_one_pulse(registry) -> None:
    spec = registry.get("cast")
    for extra in ({}, {"pulses": 1}):
        with pytest.raises(ValidationError):
            spec.params.model_validate(
                {"power_id": "rain", "x": 1, "y": 1, "to": {"x": 3, "y": 3}, **extra}
            )


async def test_cast_unknown_power_is_bad_args_with_suggestions(registry, ctx, fake_world) -> None:
    with pytest.raises(HubError) as error:
        await run(registry, ctx, "cast", {"power_id": "blesss", "x": 30, "y": 30})
    assert error.value.code == HubErrorCode.BAD_ARGS
    assert "bless" in error.value.detail["did_you_mean"]
    assert error.value.detail["bridge_code"] == "UNKNOWN_ASSET"
    assert fake_world.power_log == []


async def test_cast_out_of_bounds_passes_through(registry, ctx, fake_world) -> None:
    with pytest.raises(HubError) as error:
        await run(registry, ctx, "cast", {"power_id": "bless", "x": 500, "y": 5})
    assert error.value.code == HubErrorCode.BAD_ARGS
    assert error.value.detail["bridge_code"] == "OUT_OF_BOUNDS"


async def test_cast_a_power_the_game_rejects_is_game_rejected(registry, ctx) -> None:
    with pytest.raises(HubError) as error:
        await run(registry, ctx, "cast", {"power_id": "finger", "x": 30, "y": 30})
    assert error.value.code == HubErrorCode.GAME_REJECTED


# --- cast_path ------------------------------------------------------------------------------


async def test_cast_path_sweeps_each_segment(registry, ctx, fake_world) -> None:
    result = await run(
        registry,
        ctx,
        "cast_path",
        {
            "power_id": "fire",
            "points": [{"x": 10, "y": 10}, {"x": 20, "y": 10}, {"x": 20, "y": 15}],
            "radius": 2,
        },
    )
    assert calls(fake_world, "invoke_power") == [
        {"power_id": "fire", "x": 10, "y": 10, "radius": 2, "pulses": 20, "x2": 20, "y2": 10},
        {"power_id": "fire", "x": 20, "y": 10, "radius": 2, "pulses": 10, "x2": 20, "y2": 15},
    ]
    assert result == {
        "ok": True,
        "accepted_count": 30,
        "via": "click_brush_action",
        "segments": 2,
        "year": 1,
    }


async def test_cast_path_zero_length_segment_is_a_single_pulse(registry, ctx, fake_world) -> None:
    result = await run(
        registry,
        ctx,
        "cast_path",
        {"power_id": "bless", "points": [{"x": 9, "y": 9}, {"x": 9, "y": 9}]},
    )
    assert calls(fake_world, "invoke_power") == [{"power_id": "bless", "x": 9, "y": 9}]
    assert result["accepted_count"] == 1


async def test_cast_path_clamps_long_segments_to_200_pulses(registry, ctx, fake_world) -> None:
    await run(
        registry,
        ctx,
        "cast_path",
        {"power_id": "bless", "points": [{"x": 0, "y": 50}, {"x": 95, "y": 50}]},
    )
    assert calls(fake_world, "invoke_power")[0]["pulses"] == 190
    await run(
        registry,
        ctx,
        "cast_path",
        {"power_id": "bless", "points": [{"x": 0, "y": 0}, {"x": 95, "y": 95}]},
    )
    assert calls(fake_world, "invoke_power")[1]["pulses"] == 200


@pytest.mark.parametrize("count", [1, 33])
def test_cast_path_takes_two_to_thirty_two_points(registry, count) -> None:
    points = [{"x": index, "y": 5} for index in range(count)]
    with pytest.raises(ValidationError):
        registry.get("cast_path").params.model_validate({"power_id": "bless", "points": points})


async def test_cast_path_first_failure_raises(registry, ctx, fake_world) -> None:
    with pytest.raises(HubError) as error:
        await run(
            registry,
            ctx,
            "cast_path",
            {"power_id": "bless", "points": [{"x": 500, "y": 5}, {"x": 20, "y": 20}]},
        )
    assert error.value.detail["bridge_code"] == "OUT_OF_BOUNDS"
    assert fake_world.power_log == []


async def test_cast_path_late_failure_returns_the_partial_result(registry, ctx, fake_world) -> None:
    result = await run(
        registry,
        ctx,
        "cast_path",
        {
            "power_id": "bless",
            "points": [{"x": 10, "y": 10}, {"x": 20, "y": 10}, {"x": 500, "y": 10}],
        },
    )
    assert len(calls(fake_world, "invoke_power")) == 1
    assert result["ok"] is False
    assert result["accepted_count"] == 20
    assert result["completed"] == 1
    assert result["segments"] == 2
    assert result["error"]["code"] == "BAD_ARGS"


async def test_cast_path_unknown_power_is_bad_args_with_suggestions(registry, ctx) -> None:
    with pytest.raises(HubError) as error:
        await run(
            registry,
            ctx,
            "cast_path",
            {"power_id": "firee", "points": [{"x": 10, "y": 10}, {"x": 20, "y": 10}]},
        )
    assert error.value.code == HubErrorCode.BAD_ARGS
    assert "fire" in error.value.detail["did_you_mean"]


# --- cast_area ------------------------------------------------------------------------------


async def test_cast_area_rect_stamps_a_grid(registry, ctx, fake_world) -> None:
    result = await run(
        registry,
        ctx,
        "cast_area",
        {"power_id": "rain", "shape": "rect", "x": 20, "y": 30, "w": 10, "h": 10},
    )
    expected = area_stamps("rect", 20, 30, w=10, h=10, radius=3, density=1.0)
    assert len(expected) == 9
    assert calls(fake_world, "invoke_power") == [
        {"power_id": "rain", "x": stamp.x, "y": stamp.y, "radius": 3} for stamp in expected
    ]
    assert result == {
        "ok": True,
        "accepted_count": 9,
        "via": "click_brush_action",
        "stamps": 9,
        "year": 1,
    }


async def test_cast_area_circle_honors_radius_and_density(registry, ctx, fake_world) -> None:
    result = await run(
        registry,
        ctx,
        "cast_area",
        {
            "power_id": "rain",
            "shape": "circle",
            "x": 50,
            "y": 50,
            "r": 9,
            "radius": 3,
            "density": 1,
        },
    )
    assert result["stamps"] == 13
    assert TilePoint(50, 50) in [
        TilePoint(a["x"], a["y"]) for a in calls(fake_world, "invoke_power")
    ]
    assert all(a["radius"] == 3 for a in calls(fake_world, "invoke_power"))


async def test_cast_area_over_64_stamps_is_bad_args_and_casts_nothing(
    registry, ctx, fake_world
) -> None:
    args = {"power_id": "rain", "shape": "rect", "x": 0, "y": 0, "w": 60, "h": 60, "radius": 1}
    with pytest.raises(HubError) as error:
        await run(registry, ctx, "cast_area", args)
    assert error.value.code == HubErrorCode.BAD_ARGS
    assert str(MAX_STAMPS) in error.value.message
    assert fake_world.power_log == []
    spec = registry.get("cast_area")
    with pytest.raises(HubError) as units_error:
        spec.cost_units(spec.params.model_validate(args))
    assert units_error.value.code == HubErrorCode.BAD_ARGS


@pytest.mark.parametrize(
    "args",
    [
        {"shape": "rect", "w": 4},
        {"shape": "rect", "w": 4, "h": 4, "r": 2},
        {"shape": "circle", "w": 4, "h": 4},
        {"shape": "circle"},
        {"shape": "rect", "w": 4, "h": 4, "density": 0},
        {"shape": "square", "w": 4, "h": 4},
    ],
)
def test_cast_area_shape_arguments_are_validated(registry, args) -> None:
    with pytest.raises(ValidationError):
        registry.get("cast_area").params.model_validate(
            {"power_id": "rain", "x": 10, "y": 10, **args}
        )


# --- early-stopped pulses -------------------------------------------------------------------


class ScriptedPowerBridge:
    """Answers `invoke_power` from a script and forwards every other command."""

    def __init__(self, bridge, script: list[dict[str, Any]]) -> None:
        self._bridge = bridge
        self._script = list(script)
        self.power_calls: list[dict[str, Any]] = []

    async def call(self, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        if name != "invoke_power":
            return await self._bridge.call(name, args)
        self.power_calls.append(args or {})
        return dict(self._script[len(self.power_calls) - 1])

    async def health(self) -> dict[str, Any]:
        return await self._bridge.health()


def scripted(ctx: ToolContext, script: list[dict[str, Any]]) -> tuple[ToolContext, Any]:
    bridge = ScriptedPowerBridge(ctx.bridge, script)
    return ToolContext(ctx.god, ctx.container, ctx.episode, ctx.clock, bridge), bridge


def pulses(count: int, **extra: Any) -> dict[str, Any]:
    return {
        "power_id": "fire",
        "x": 1,
        "y": 1,
        "pulses": count,
        "pulses_applied": count,
        "accepted_count": count,
        "via": "click_action",
        **extra,
    }


PATH = {"power_id": "fire", "points": [{"x": 10, "y": 10}, {"x": 20, "y": 10}, {"x": 20, "y": 15}]}
AREA = {"power_id": "rain", "shape": "rect", "x": 20, "y": 30, "w": 10, "h": 10}


async def test_cast_passes_a_stop_through_when_present(registry, ctx) -> None:
    stopped_ctx, _ = scripted(
        ctx,
        [
            pulses(
                30,
                accepted_count=12,
                pulses_applied=12,
                stopped="error",
                error_code="GAME_CRASH",
                error_message="a pulse threw",
            )
        ],
    )
    args = {"power_id": "fire", "x": 5, "y": 5, "pulses": 30}
    result = await run(registry, stopped_ctx, "cast", args)
    assert result == {
        "ok": False,
        "accepted_count": 12,
        "via": "click_action",
        "stopped": "error",
        "error_code": "GAME_CRASH",
        "error_message": "a pulse threw",
        "year": 1,
    }


async def test_cast_without_a_stop_has_no_stop_keys(registry, ctx) -> None:
    result = await run(registry, ctx, "cast", {"power_id": "fire", "x": 5, "y": 5, "pulses": 3})
    assert not {"stopped", "error_code", "error_message"} & result.keys()


@pytest.mark.parametrize("stopped", ["turn_ended", "world_changed", "error"])
async def test_cast_path_stops_the_sweep_at_a_stopped_segment(registry, ctx, stopped) -> None:
    extra = {"error_code": "GAME_CRASH", "error_message": "boom"} if stopped == "error" else {}
    stopped_ctx, bridge = scripted(
        ctx, [pulses(20), pulses(10, accepted_count=4, stopped=stopped, **extra), pulses(10)]
    )
    result = await run(registry, stopped_ctx, "cast_path", PATH)
    assert len(bridge.power_calls) == 2
    assert result["ok"] is False
    assert result["stopped"] == stopped
    assert result["accepted_count"] == 24
    assert result["completed"] == 1
    assert result["segments"] == 2
    assert result["error"] == {
        "code": "GAME_CRASH" if extra else stopped.upper(),
        "message": "boom" if extra else f"stopped: {stopped}",
    }


async def test_cast_path_stopped_first_segment_is_a_partial_result(registry, ctx) -> None:
    stopped_ctx, bridge = scripted(
        ctx, [pulses(20, accepted_count=3, stopped="world_changed"), pulses(10)]
    )
    result = await run(registry, stopped_ctx, "cast_path", PATH)
    assert len(bridge.power_calls) == 1
    assert (result["ok"], result["completed"], result["accepted_count"]) == (False, 0, 3)


async def test_cast_path_goes_on_after_a_deadline(registry, ctx) -> None:
    stopped_ctx, bridge = scripted(
        ctx, [pulses(20, accepted_count=15, stopped="deadline"), pulses(10)]
    )
    result = await run(registry, stopped_ctx, "cast_path", PATH)
    assert len(bridge.power_calls) == 2
    assert result["ok"] is True
    assert result["stopped"] == "deadline"
    assert result["accepted_count"] == 25
    assert "error" not in result and "completed" not in result


@pytest.mark.parametrize("stopped", ["turn_ended", "world_changed", "error"])
async def test_cast_area_stops_the_sweep_at_a_stopped_stamp(registry, ctx, stopped) -> None:
    script = [{"power_id": "rain", "accepted": True, "via": "click_brush_action"}] * 2
    script += [{**pulses(1), "stopped": stopped}, pulses(1)]
    stopped_ctx, bridge = scripted(ctx, script)
    result = await run(registry, stopped_ctx, "cast_area", AREA)
    assert len(bridge.power_calls) == 3
    assert result["ok"] is False and result["stopped"] == stopped
    assert result["completed"] == 2 and result["stamps"] == 9
    assert result["error"]["code"] == stopped.upper()


async def test_cast_area_goes_on_after_a_deadline_and_reports_the_first_one(registry, ctx) -> None:
    script = [{"power_id": "rain", "accepted": True, "via": "click_brush_action"}] * 9
    script[2] = {**script[2], "stopped": "deadline"}
    script[5] = {**script[5], "stopped": "deadline"}
    stopped_ctx, bridge = scripted(ctx, script)
    result = await run(registry, stopped_ctx, "cast_area", AREA)
    assert len(bridge.power_calls) == 9
    assert result["ok"] is True and result["accepted_count"] == 9
    assert result["stopped"] == "deadline"


async def test_a_fatal_stop_replaces_an_earlier_deadline(registry, ctx) -> None:
    script = [pulses(20, stopped="deadline"), pulses(10, stopped="turn_ended")]
    stopped_ctx, _ = scripted(ctx, script)
    result = await run(registry, stopped_ctx, "cast_path", PATH)
    assert result["stopped"] == "turn_ended" and result["ok"] is False


# --- spawn and paint ------------------------------------------------------------------------


async def test_spawn_creates_actors(registry, ctx, fake_world) -> None:
    before = len(fake_world.actors)
    result = await run(registry, ctx, "spawn", {"actor_id": "wolf", "x": 40, "y": 40, "count": 3})
    assert calls(fake_world, "spawn") == [{"entity_id": "wolf", "x": 40, "y": 40, "count": 3}]
    assert len(fake_world.actors) == before + 3
    assert result == {"ok": True, "accepted_count": 3, "year": 1}


async def test_spawn_count_is_one_to_fifty(registry) -> None:
    spec = registry.get("spawn")
    assert spec.params.model_validate({"actor_id": "wolf", "x": 1, "y": 1}).count == 1
    for count in (0, 51):
        with pytest.raises(ValidationError):
            spec.params.model_validate({"actor_id": "wolf", "x": 1, "y": 1, "count": count})


async def test_spawn_unknown_actor_is_bad_args_with_suggestions(registry, ctx) -> None:
    with pytest.raises(HubError) as error:
        await run(registry, ctx, "spawn", {"actor_id": "wolfe", "x": 40, "y": 40})
    assert error.value.code == HubErrorCode.BAD_ARGS
    assert "wolf" in error.value.detail["did_you_mean"]


async def test_spawn_a_land_actor_on_water_is_game_rejected(registry, ctx) -> None:
    with pytest.raises(HubError) as error:
        await run(registry, ctx, "spawn", {"actor_id": "wolf", "x": 0, "y": 0})
    assert error.value.code == HubErrorCode.GAME_REJECTED


async def test_paint_one_tile_and_a_disc(registry, ctx, fake_world) -> None:
    one = await run(registry, ctx, "paint", {"tile_id": "sand", "x": 40, "y": 40})
    assert calls(fake_world, "paint_tile") == [{"x": 40, "y": 40, "tile_id": "sand"}]
    assert one["accepted_count"] == 1
    disc = await run(registry, ctx, "paint", {"tile_id": "lava0", "x": 50, "y": 50, "radius": 2})
    assert calls(fake_world, "paint_tile")[1] == {"x": 50, "y": 50, "tile_id": "lava0", "radius": 2}
    assert disc["accepted_count"] == 13
    assert fake_world.tile_at(50, 50)["tile_id"] == "lava0"


async def test_paint_unknown_tile_is_bad_args_with_suggestions(registry, ctx) -> None:
    with pytest.raises(HubError) as error:
        await run(registry, ctx, "paint", {"tile_id": "sandd", "x": 40, "y": 40})
    assert error.value.code == HubErrorCode.BAD_ARGS
    assert "sand" in error.value.detail["did_you_mean"]


# --- edit_actor -----------------------------------------------------------------------------


async def test_edit_actor_renames_favorites_and_changes_traits(registry, ctx, fake_world) -> None:
    actor = fake_world.actors[0]
    assert "wise" not in actor.traits and "quick" in actor.traits
    result = await run(
        registry,
        ctx,
        "edit_actor",
        {
            "actor_id": actor.id,
            "name": "  Ignis Chosen ",
            "favorite": True,
            "add_traits": ["wise", "strong"],
            "remove_traits": ["quick"],
        },
    )
    assert actor.name == "Ignis Chosen"
    assert actor.is_favorite is True
    assert {"wise", "strong"} <= set(actor.traits) and "quick" not in actor.traits
    assert result["accepted_count"] == 5
    assert result["added"] == ["strong", "wise"]
    assert result["removed"] == ["quick"]
    assert "rejected" not in result and result["year"] == 1


async def test_edit_actor_reports_refused_traits(registry, ctx, fake_world) -> None:
    actor = fake_world.actors[0]
    result = await run(
        registry, ctx, "edit_actor", {"actor_id": actor.id, "add_traits": ["smart", "tough"]}
    )
    assert result["accepted_count"] == 1
    assert result["rejected"] == [{"id": "smart", "reason": "game refused"}]


async def test_edit_actor_only_sends_what_was_asked(registry, ctx, fake_world) -> None:
    actor = fake_world.actors[0]
    traits_before = list(actor.traits)
    result = await run(registry, ctx, "edit_actor", {"actor_id": actor.id, "favorite": True})
    assert result["accepted_count"] == 1
    assert actor.is_favorite is True and actor.traits == traits_before


async def test_edit_actor_unknown_trait_changes_nothing(registry, ctx, fake_world) -> None:
    actor = fake_world.actors[0]
    name = actor.name
    with pytest.raises(HubError) as error:
        await run(
            registry,
            ctx,
            "edit_actor",
            {"actor_id": actor.id, "name": "Newname", "add_traits": ["stronge"]},
        )
    assert error.value.code == HubErrorCode.BAD_ARGS
    assert "strong" in error.value.detail["did_you_mean"]
    assert actor.name == name


async def test_edit_actor_missing_actor_is_bad_args(registry, ctx) -> None:
    with pytest.raises(HubError) as error:
        await run(registry, ctx, "edit_actor", {"actor_id": 9999, "name": "Ghost"})
    assert error.value.code == HubErrorCode.BAD_ARGS
    assert "not found" in error.value.message


@pytest.mark.parametrize(
    "args",
    [
        {},
        {"name": ""},
        {"name": "   "},
        {"name": "x" * 41},
        {"name": "bad\nname"},
        {"add_traits": [" "]},
    ],
)
def test_edit_actor_arguments_are_validated(registry, args) -> None:
    with pytest.raises(ValidationError):
        registry.get("edit_actor").params.model_validate({"actor_id": 1, **args})


# --- laws, ages, diplomacy ------------------------------------------------------------------


async def test_set_law(registry, ctx, fake_world) -> None:
    law = next(law for law in fake_world.laws if law.id == "world_law_hunger")
    result = await run(registry, ctx, "set_law", {"law_id": law.id, "enabled": not law.enabled})
    assert law.enabled is result["enabled"]
    assert result["ok"] is True and result["accepted_count"] == 1


async def test_set_law_unknown_id_is_bad_args(registry, ctx) -> None:
    with pytest.raises(HubError) as error:
        await run(registry, ctx, "set_law", {"law_id": "world_law_hungr", "enabled": True})
    assert error.value.code == HubErrorCode.BAD_ARGS
    assert "world_law_hunger" in error.value.detail["did_you_mean"]


async def test_set_age_now_and_next(registry, ctx, fake_world) -> None:
    result = await run(registry, ctx, "set_age", {"age_id": "age_dark", "when": "next"})
    assert fake_world.next_age_id == "age_dark"
    assert result["next_id"] == "age_dark"
    result = await run(registry, ctx, "set_age", {"age_id": "age_moon", "when": "now"})
    assert fake_world.age_id == "age_moon"
    assert result["current_id"] == "age_moon"
    with pytest.raises(ValidationError):
        registry.get("set_age").params.model_validate({"age_id": "age_moon"})
    with pytest.raises(ValidationError):
        registry.get("set_age").params.model_validate({"age_id": "age_moon", "when": "later"})


async def test_start_and_end_a_war(registry, ctx, fake_world) -> None:
    started = await run(
        registry, ctx, "start_war", {"attacker_kingdom_id": 1, "defender_kingdom_id": 3}
    )
    war = next(war for war in fake_world.wars if war.id == started["war_id"])
    assert (war.attacker_ids, war.defender_ids, war.type_id) == ([1], [3], "normal")
    assert started["accepted_count"] == 1
    ended = await run(registry, ctx, "end_war", {"war_id": war.id, "winner": "nobody"})
    assert ended == {"ok": True, "accepted_count": 1, "year": 1}
    assert war.alive is False


async def test_start_war_between_kingdoms_already_fighting_is_game_rejected(registry, ctx) -> None:
    with pytest.raises(HubError) as error:
        await run(registry, ctx, "start_war", {"attacker_kingdom_id": 1, "defender_kingdom_id": 2})
    assert error.value.code == HubErrorCode.GAME_REJECTED


async def test_war_type_is_limited_to_the_contract_list(registry) -> None:
    spec = registry.get("start_war")
    spec.params.model_validate(
        {"attacker_kingdom_id": 1, "defender_kingdom_id": 3, "type_id": "inspire"}
    )
    with pytest.raises(ValidationError):
        spec.params.model_validate(
            {"attacker_kingdom_id": 1, "defender_kingdom_id": 3, "type_id": "spite"}
        )


async def test_make_and_dissolve_an_alliance(registry, ctx, fake_world) -> None:
    made = await run(registry, ctx, "make_alliance", {"kingdom_ids": [1, 2]})
    alliance = next(item for item in fake_world.alliances if item.id == made["alliance_id"])
    assert alliance.kingdom_ids == [1, 2]
    dissolved = await run(registry, ctx, "dissolve_alliance", {"alliance_id": alliance.id})
    assert dissolved["accepted_count"] == 1
    assert alliance.alive is False


@pytest.mark.parametrize("ids", [[1], [1, 2, 3], [2, 2], [-1, 2]])
def test_make_alliance_needs_two_different_kingdoms(registry, ids) -> None:
    with pytest.raises(ValidationError):
        registry.get("make_alliance").params.model_validate({"kingdom_ids": ids})


async def test_incite_rebellion_starts_a_plot(registry, ctx) -> None:
    result = await run(registry, ctx, "incite_rebellion", {"city_id": 2})
    assert result["ok"] is True
    assert isinstance(result["plot_id"], int)
    with pytest.raises(HubError) as error:
        await run(registry, ctx, "incite_rebellion", {"city_id": 1})
    assert error.value.code == HubErrorCode.GAME_REJECTED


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
        ("cast", {"power_id": "bless", "x": 30, "y": 30}, "invoke_power"),
        ("set_law", {"law_id": "world_law_hunger", "enabled": True}, "aigod_law_set"),
        ("end_war", {"war_id": 1, "winner": "nobody"}, "aigod_war_end"),
        ("edit_actor", {"actor_id": 1, "favorite": True}, "aigod_actor_set"),
        ("edit_actor", {"actor_id": 1, "add_traits": ["wise"]}, "aigod_actor_traits"),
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
    result = await run(registry, ctx, "cast", {"power_id": "bless", "x": 30, "y": 30})
    assert result["ok"] is True and result["year"] is None


async def test_bridge_unavailable_passes_through(registry, ctx, monkeypatch) -> None:
    async def call(name, args=None):
        raise HubError(HubErrorCode.BRIDGE_UNAVAILABLE, "bridge down")

    monkeypatch.setattr(ctx.bridge, "call", call)
    with pytest.raises(HubError) as error:
        await run(registry, ctx, "spawn", {"actor_id": "wolf", "x": 40, "y": 40})
    assert error.value.code == HubErrorCode.BRIDGE_UNAVAILABLE


# --- pipeline: cost_units multiplies the price ----------------------------------------------


GOD_TOKEN = "h05-test-god"


@pytest.fixture
def hub_app(tmp_path: Path, monkeypatch, bridge):
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    (cfg_dir / "gods.toml").write_text(
        """
[[god]]
id = "ignis"
role = "god"
token_env = "H05_GOD_TOKEN"
persona = "gardener"
patron_kingdom = 1
""",
        encoding="utf-8",
    )
    write_test_importance(cfg_dir)
    monkeypatch.setenv("AIGOD_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("H05_GOD_TOKEN", GOD_TOKEN)
    monkeypatch.setenv("H05_BRIDGE_TOKEN", "h05-test-bridge")
    config = HubConfig.model_validate(
        {
            "hub": {
                "host": "127.0.0.1",
                "port": 8730,
                "episodes_dir": str(tmp_path / "episodes"),
                "data_dir": str(tmp_path / "data"),
            },
            "bridge": {"url": "http://127.0.0.1:8723", "token_env": "H05_BRIDGE_TOKEN"},
            "game": {"dir": str(tmp_path / "game"), "stats_db": str(tmp_path / "stats.s3db")},
            "events": {"poll_interval_s": 1.0},
            "snapshots": {"every_years": 25, "keep": 12, "pre_destructive": True},
            "obs": {"enabled": False, "url": "ws://127.0.0.1:4455", "password_env": "OBS_PASSWORD"},
            "tts": {"engine": "kokoro", "live_playback": False},
            "images": {"backend": "local_file"},
        }
    )
    app = build_app(config, episode_slug="act-test", config_dir=cfg_dir)
    app.container.set("bridge_port", bridge)
    return app


class StubLedger:
    """Prices every unit at 5 mana and records what the pipeline asks."""

    UNIT_PRICE = 5

    def __init__(self) -> None:
        self.prices: list[dict[str, Any]] = []
        self.reserved: list[tuple[int, str]] = []
        self.committed: list[str] = []
        self.refunded: list[str] = []

    def price(self, god, tool, args, *, price_key=None, units=1):
        self.prices.append({"tool": tool, "price_key": price_key, "units": units, "args": args})
        return self.UNIT_PRICE * units

    async def reserve(self, god, amount, tool, ref_seq=None):
        self.reserved.append((amount, tool))
        return f"r{len(self.reserved)}"

    async def commit(self, reservation_id):
        self.committed.append(reservation_id)

    async def refund(self, reservation_id):
        self.refunded.append(reservation_id)

    async def balance(self, god):
        return 100 - sum(amount for amount, _ in self.reserved)


@pytest.fixture
def piped(hub_app):
    ledger = StubLedger()
    hub_app.container.set("mana_ledger", ledger)
    identity = hub_app.container.get("god_registry").get("ignis")
    pipeline = hub_app.container.get("tool_pipeline")

    async def call(tool: str, args: dict[str, Any]) -> ToolResult:
        return await pipeline.call(identity, tool, args, via="runner")

    return ledger, call


async def test_cast_path_cost_units_are_the_segment_count(piped, fake_world) -> None:
    ledger, call = piped
    points = [{"x": 10, "y": 10}, {"x": 20, "y": 10}, {"x": 20, "y": 15}, {"x": 25, "y": 15}]
    result = await call(
        "cast_path", {"power_id": "fire", "points": points, "intent": "burn a road"}
    )
    assert [(p["tool"], p["price_key"], p["units"]) for p in ledger.prices] == [
        ("cast_path", "power", 3)
    ]
    assert ledger.reserved == [(15, "cast_path")]
    assert ledger.committed == ["r1"] and ledger.refunded == []
    assert result.data["accepted_count"] == 20 + 10 + 10
    assert result.data["mana_left"] == 85
    assert len(calls(fake_world, "invoke_power")) == 3


async def test_cast_area_cost_units_are_the_stamp_count(piped) -> None:
    ledger, call = piped
    result = await call(
        "cast_area", {"power_id": "rain", "shape": "rect", "x": 20, "y": 30, "w": 10, "h": 10}
    )
    assert [p["units"] for p in ledger.prices] == [9]
    assert ledger.reserved == [(45, "cast_area")]
    assert result.data["stamps"] == 9


async def test_cast_and_other_acting_tools_are_priced_as_one_unit(piped) -> None:
    ledger, call = piped
    await call("cast", {"power_id": "bless", "x": 30, "y": 30})
    await call("set_law", {"law_id": "world_law_hunger", "enabled": False})
    assert [(p["tool"], p["price_key"], p["units"]) for p in ledger.prices] == [
        ("cast", "power", 1),
        ("set_law", "set_law", 1),
    ]


async def test_an_oversized_area_is_refused_before_any_mana_is_reserved(piped, fake_world) -> None:
    ledger, call = piped
    with pytest.raises(HubError) as error:
        await call(
            "cast_area",
            {"power_id": "rain", "shape": "rect", "x": 0, "y": 0, "w": 60, "h": 60, "radius": 1},
        )
    assert error.value.code == HubErrorCode.BAD_ARGS
    assert ledger.prices == [] and ledger.reserved == []
    assert fake_world.power_log == []


async def test_a_failed_cast_refunds_the_reservation(piped) -> None:
    ledger, call = piped
    with pytest.raises(HubError) as error:
        await call("cast", {"power_id": "blesss", "x": 30, "y": 30})
    assert error.value.code == HubErrorCode.BAD_ARGS
    assert ledger.refunded == ["r1"] and ledger.committed == []


async def test_a_partial_cast_path_keeps_the_mana_spent(piped) -> None:
    ledger, call = piped
    result = await call(
        "cast_path",
        {
            "power_id": "bless",
            "points": [{"x": 10, "y": 10}, {"x": 20, "y": 10}, {"x": 500, "y": 10}],
        },
    )
    assert result.data["ok"] is False
    assert ledger.committed == ["r1"] and ledger.refunded == []
