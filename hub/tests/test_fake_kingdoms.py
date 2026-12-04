"""Tests for `aigod_kingdom_set` and `aigod_city_set` (CONTRACTS.md section 2.13).

The fake handlers copy the game's kingdom and city windows, so these tests check
the behaviour the hub depends on: the contract result shape, the name rule, the
color range, the not-found messages, and that the summary matches `aigod_meta_get`.

The second half runs the g14 live check (`hub/livecheck/checks/g14_kingdoms.py`)
against the fake bridge. The check is written for the real game, but its structure
is testable: it must find a kingdom and a city, rename and recolor, ask the human,
and restore every original value even when a call fails.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from fakes.fake_world import FakeWorld
from fakes.handlers.aigod_kingdoms import KINGDOM_COLORS, KINGDOM_COLORS_KEY

from aigod.contracts.bridge import MetaSummary
from aigod.contracts.errors import HubError

SUMMARY_KEYS = {"type", "id", "name", "population", "created_year", "color_hex"}
LONG_MAX = 9223372036854775807


def _bridge_code(error: pytest.ExceptionInfo[HubError]) -> str | None:
    return error.value.detail.get("bridge_code")


def _summary(result: dict[str, Any], meta_type: str, object_id: int) -> MetaSummary:
    """The result must be a valid MetaSummary for that object."""
    assert set(result) == SUMMARY_KEYS
    summary = MetaSummary.model_validate(result)
    assert summary.type == meta_type
    assert summary.id == object_id
    return summary


async def test_kingdom_rename_returns_summary(bridge: Any, fake_world: FakeWorld) -> None:
    result = await bridge.call("aigod_kingdom_set", {"kingdom_id": 1, "name": "Ashvale"})

    summary = _summary(result, "kingdom", 1)
    assert summary.name == "Ashvale"
    assert fake_world.kingdom(1).name == "Ashvale"
    assert summary.population == len(fake_world.kingdom_actors(1))


async def test_kingdom_summary_matches_meta_get(bridge: Any) -> None:
    renamed = await bridge.call("aigod_kingdom_set", {"kingdom_id": 2, "name": "Greenholt"})
    detail = await bridge.call("aigod_meta_get", {"type": "kingdom", "id": 2})

    assert renamed == {key: detail[key] for key in SUMMARY_KEYS}


async def test_kingdom_name_is_trimmed(bridge: Any, fake_world: FakeWorld) -> None:
    result = await bridge.call("aigod_kingdom_set", {"kingdom_id": 3, "name": "  Deepholm  "})

    assert result["name"] == "Deepholm"
    assert fake_world.kingdom(3).name == "Deepholm"


async def test_kingdom_recolor_sets_the_palette_color(bridge: Any, fake_world: FakeWorld) -> None:
    result = await bridge.call("aigod_kingdom_set", {"kingdom_id": 1, "color_index": 4})

    assert result["color_hex"] == KINGDOM_COLORS[4]
    assert fake_world.kingdom(1).color_hex == KINGDOM_COLORS[4]


async def test_kingdom_recolor_reports_the_city_color(bridge: Any, fake_world: FakeWorld) -> None:
    await bridge.call("aigod_kingdom_set", {"kingdom_id": 1, "color_index": 6})
    city = await bridge.call("aigod_city_set", {"city_id": 1})

    # City.getColor() returns the kingdom color.
    assert city["color_hex"] == KINGDOM_COLORS[6]


async def test_rename_and_recolor_in_one_call(bridge: Any, fake_world: FakeWorld) -> None:
    result = await bridge.call(
        "aigod_kingdom_set", {"kingdom_id": 4, "name": "Redmarch", "color_index": 1}
    )

    summary = _summary(result, "kingdom", 4)
    assert summary.name == "Redmarch"
    assert summary.color_hex == KINGDOM_COLORS[1]
    assert fake_world.kingdom(4).name == "Redmarch"
    assert fake_world.kingdom(4).color_hex == KINGDOM_COLORS[1]


async def test_a_call_without_a_change_keeps_everything(bridge: Any, fake_world: FakeWorld) -> None:
    before = await bridge.call("aigod_meta_get", {"type": "kingdom", "id": 1})
    tick = fake_world.tick
    result = await bridge.call("aigod_kingdom_set", {"kingdom_id": 1})

    assert result == {key: before[key] for key in SUMMARY_KEYS}
    # No change means no `touch`, so a hub polling `tick` sees nothing either.
    assert fake_world.tick == tick


async def test_renaming_to_the_same_name_is_a_no_op(bridge: Any, fake_world: FakeWorld) -> None:
    tick = fake_world.tick
    result = await bridge.call("aigod_kingdom_set", {"kingdom_id": 1, "name": "Aletalda"})

    assert result["name"] == "Aletalda"
    assert fake_world.tick == tick


async def test_city_rename_returns_summary(bridge: Any, fake_world: FakeWorld) -> None:
    result = await bridge.call("aigod_city_set", {"city_id": 2, "name": "Brimhold"})

    summary = _summary(result, "city", 2)
    assert summary.name == "Brimhold"
    assert fake_world.city(2).name == "Brimhold"
    assert summary.population == len(
        [actor for actor in fake_world.actors if actor.alive and actor.city_id == 2]
    )


async def test_city_summary_matches_meta_get(bridge: Any) -> None:
    renamed = await bridge.call("aigod_city_set", {"city_id": 5, "name": "Stonekeep"})
    detail = await bridge.call("aigod_meta_get", {"type": "city", "id": 5})

    assert renamed == {key: detail[key] for key in SUMMARY_KEYS}


async def test_city_without_a_name_is_a_read(bridge: Any, fake_world: FakeWorld) -> None:
    tick = fake_world.tick
    result = await bridge.call("aigod_city_set", {"city_id": 3})

    assert result["name"] == fake_world.city(3).name
    assert fake_world.tick == tick


@pytest.mark.parametrize("name", ["", "   ", "line\nbreak", "tab\there"])
async def test_bad_kingdom_names_are_rejected(bridge: Any, name: str) -> None:
    with pytest.raises(HubError) as error:
        await bridge.call("aigod_kingdom_set", {"kingdom_id": 1, "name": name})
    assert _bridge_code(error) == "BAD_ARGS"


@pytest.mark.parametrize("name", ["", "   ", "nul\x00here"])
async def test_bad_city_names_are_rejected(bridge: Any, name: str) -> None:
    with pytest.raises(HubError) as error:
        await bridge.call("aigod_city_set", {"city_id": 1, "name": name})
    assert _bridge_code(error) == "BAD_ARGS"


async def test_a_name_of_41_characters_is_rejected(bridge: Any) -> None:
    with pytest.raises(HubError) as error:
        await bridge.call("aigod_kingdom_set", {"kingdom_id": 1, "name": "a" * 41})
    assert _bridge_code(error) == "BAD_ARGS"


async def test_a_name_of_40_characters_is_accepted(bridge: Any) -> None:
    name = "a" * 40
    result = await bridge.call("aigod_kingdom_set", {"kingdom_id": 1, "name": name})
    assert result["name"] == name


@pytest.mark.parametrize("index", [-LONG_MAX - 1, -1, len(KINGDOM_COLORS), LONG_MAX])
async def test_color_index_out_of_range_is_rejected(
    bridge: Any, fake_world: FakeWorld, index: int
) -> None:
    before = fake_world.kingdom(1).color_hex
    with pytest.raises(HubError) as error:
        await bridge.call("aigod_kingdom_set", {"kingdom_id": 1, "color_index": index})
    assert _bridge_code(error) == "BAD_ARGS"
    assert error.value.message == f"color_index: must be between 0 and {len(KINGDOM_COLORS) - 1}"
    assert fake_world.kingdom(1).color_hex == before


async def test_a_bad_color_stops_the_rename_too(bridge: Any, fake_world: FakeWorld) -> None:
    with pytest.raises(HubError):
        await bridge.call(
            "aigod_kingdom_set", {"kingdom_id": 1, "name": "Ashvale", "color_index": 999}
        )
    assert fake_world.kingdom(1).name == "Aletalda"


async def test_a_smaller_palette_changes_the_range(bridge: Any, fake_world: FakeWorld) -> None:
    fake_world.ext[KINGDOM_COLORS_KEY] = ["#111111", "#222222"]
    result = await bridge.call("aigod_kingdom_set", {"kingdom_id": 1, "color_index": 1})
    assert result["color_hex"] == "#222222"

    with pytest.raises(HubError) as error:
        await bridge.call("aigod_kingdom_set", {"kingdom_id": 1, "color_index": 2})
    assert _bridge_code(error) == "BAD_ARGS"
    assert "between 0 and 1" in error.value.message


@pytest.mark.parametrize("kingdom_id", [0, 99, 9223372036854775807])
async def test_missing_kingdoms_are_not_found(bridge: Any, kingdom_id: int) -> None:
    with pytest.raises(HubError) as error:
        await bridge.call("aigod_kingdom_set", {"kingdom_id": kingdom_id, "name": "Ghost"})
    assert _bridge_code(error) == "BAD_ARGS"
    assert error.value.message == f"kingdom {kingdom_id} not found"


@pytest.mark.parametrize("kingdom_id", [-1, -100])
async def test_a_negative_kingdom_id_is_out_of_range(bridge: Any, kingdom_id: int) -> None:
    with pytest.raises(HubError) as error:
        await bridge.call("aigod_kingdom_set", {"kingdom_id": kingdom_id, "name": "Ghost"})
    assert _bridge_code(error) == "BAD_ARGS"
    assert "not found" not in error.value.message


async def test_a_wild_kingdom_is_not_found(bridge: Any, fake_world: FakeWorld) -> None:
    fake_world.kingdom(1).wild = True
    with pytest.raises(HubError) as error:
        await bridge.call("aigod_kingdom_set", {"kingdom_id": 1, "name": "Ghost"})
    assert _bridge_code(error) == "BAD_ARGS"
    assert error.value.message == "kingdom 1 not found"


async def test_a_dead_kingdom_is_not_found(bridge: Any, fake_world: FakeWorld) -> None:
    fake_world.kingdom(2).alive = False
    with pytest.raises(HubError) as error:
        await bridge.call("aigod_kingdom_set", {"kingdom_id": 2, "name": "Ghost"})
    assert error.value.message == "kingdom 2 not found"


@pytest.mark.parametrize("city_id", [0, 99, LONG_MAX])
async def test_missing_cities_are_not_found(bridge: Any, city_id: int) -> None:
    with pytest.raises(HubError) as error:
        await bridge.call("aigod_city_set", {"city_id": city_id, "name": "Ghost"})
    assert _bridge_code(error) == "BAD_ARGS"
    assert error.value.message == f"city {city_id} not found"


@pytest.mark.parametrize("city_id", [-1, -100])
async def test_a_negative_city_id_is_out_of_range(bridge: Any, city_id: int) -> None:
    with pytest.raises(HubError) as error:
        await bridge.call("aigod_city_set", {"city_id": city_id, "name": "Ghost"})
    assert _bridge_code(error) == "BAD_ARGS"
    assert "not found" not in error.value.message


async def test_a_dead_city_is_not_found(bridge: Any, fake_world: FakeWorld) -> None:
    fake_world.city(1).alive = False
    with pytest.raises(HubError) as error:
        await bridge.call("aigod_city_set", {"city_id": 1, "name": "Ghost"})
    assert error.value.message == "city 1 not found"


@pytest.mark.parametrize(
    "command,args",
    [
        ("aigod_kingdom_set", {"kingdom_id": 1}),
        ("aigod_city_set", {"city_id": 1}),
    ],
)
async def test_no_world_is_game_rejected(
    bridge: Any, fake_world: FakeWorld, command: str, args: dict[str, Any]
) -> None:
    fake_world.loading = True
    with pytest.raises(HubError) as error:
        await bridge.call(command, args)
    assert _bridge_code(error) == "GAME_REJECTED"
    assert error.value.message == "no world loaded"


@pytest.mark.parametrize(
    "command,args",
    [
        ("aigod_kingdom_set", {"kingdom_id": 1}),
        ("aigod_city_set", {"city_id": 1}),
    ],
)
async def test_unknown_arguments_are_rejected(
    bridge: Any, command: str, args: dict[str, Any]
) -> None:
    with pytest.raises(HubError) as error:
        await bridge.call(command, {**args, "color": "#ffffff"})
    assert _bridge_code(error) == "BAD_ARGS"


async def test_ids_accept_integral_floats(bridge: Any, fake_world: FakeWorld) -> None:
    result = await bridge.call("aigod_kingdom_set", {"kingdom_id": 1.0, "color_index": 2.0})
    assert result["id"] == 1
    assert result["color_hex"] == KINGDOM_COLORS[2]
    assert fake_world.kingdom(1).color_hex == KINGDOM_COLORS[2]


@pytest.mark.parametrize("value", ["1", 1.5, True, None])
async def test_bad_ids_are_rejected(bridge: Any, value: object) -> None:
    args: dict[str, Any] = {"name": "Ashvale"}
    if value is not None:
        args["kingdom_id"] = value
    with pytest.raises(HubError) as error:
        await bridge.call("aigod_kingdom_set", args)
    assert _bridge_code(error) == "BAD_ARGS"


# ---------------------------------------------------------------------------
# The live check.
# ---------------------------------------------------------------------------


@pytest.fixture
def g14(hub_dir: Path) -> ModuleType:
    """The live check module, loaded by path the way `aigod livecheck` loads it."""
    path = hub_dir / "livecheck" / "checks" / "g14_kingdoms.py"
    spec = importlib.util.spec_from_file_location("aigod_livecheck.g14_kingdoms", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Flaky:
    """Bridge wrapper that raises for chosen calls."""

    def __init__(self, bridge: Any, failures: list[tuple[Any, str]]) -> None:
        self.bridge = bridge
        self.failures = failures

    async def call(self, command: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        for matches, message in self.failures:
            if matches(command, args or {}):
                raise RuntimeError(message)
        return await self.bridge.call(command, args)


def _is_rename(command: str, args: dict[str, Any]) -> bool:
    return command == "aigod_kingdom_set" and args.get("name") == "AiGod Kingdom"


def _is_city_restore(command: str, args: dict[str, Any]) -> bool:
    return command == "aigod_city_set" and args.get("name") == "Aleta"


def _is_color_restore(command: str, args: dict[str, Any]) -> bool:
    return command == "aigod_kingdom_set" and args.get("color_index") == 0


async def test_livecheck_runs_and_restores(
    bridge: Any, fake_world: FakeWorld, g14: ModuleType
) -> None:
    original_kingdom_name = fake_world.kingdom(1).name
    original_city_name = fake_world.city(1).name
    original_color = fake_world.kingdom(1).color_hex
    questions: list[str] = []

    def ask(question: str) -> bool:
        questions.append(question)
        return True

    steps = await g14.run(bridge, ask)

    assert all(passed for _name, passed, _detail in steps), steps
    assert fake_world.kingdom(1).name == original_kingdom_name
    assert fake_world.city(1).name == original_city_name
    assert fake_world.kingdom(1).color_hex == original_color
    assert any("kingdom" in question.lower() for question in questions)
    assert any("color" in question.lower() for question in questions)
    assert any("city" in question.lower() for question in questions)
    assert steps[-1][0] == "Restore the kingdom and city"
    assert steps[-1][1] is True


async def test_livecheck_finds_the_palette(
    bridge: Any, fake_world: FakeWorld, g14: ModuleType
) -> None:
    visited: list[int] = []

    def record_index(command: str, args: dict[str, Any]) -> bool:
        if command == "aigod_kingdom_set" and "color_index" in args:
            visited.append(args["color_index"])
        return False

    fake_world.kingdom(1).color_hex = KINGDOM_COLORS[0].upper()
    steps = await g14.run(_Flaky(bridge, [(record_index, "")]), lambda question: True)

    assert visited[1 : 1 + len(KINGDOM_COLORS)] == list(range(len(KINGDOM_COLORS)))
    assert visited[-1] == 0
    assert "nearest" not in steps[-1][2]

    names = [name for name, _passed, _detail in steps]
    assert "find the kingdom color" in names
    detail = next(detail for name, _passed, detail in steps if name == "find the kingdom color")
    assert "color index" in detail
    assert "aigod_kingdom_set color" in names
    assert "color_index out of range is rejected" in names
    assert "a missing kingdom is not found" in names


async def test_livecheck_stops_without_a_kingdom(
    bridge: Any, fake_world: FakeWorld, g14: ModuleType
) -> None:
    fake_world.kingdoms.clear()
    fake_world.cities.clear()

    steps = await g14.run(bridge, lambda question: True)

    assert steps == [("find a kingdom", False, "aigod_meta_list kingdom returned nothing")]


async def test_livecheck_stops_without_a_city(
    bridge: Any, fake_world: FakeWorld, g14: ModuleType
) -> None:
    fake_world.cities.clear()

    steps = await g14.run(bridge, lambda question: True)

    assert steps[0] == ("find a kingdom", True, "kingdom 1 'Aletalda'")
    assert steps[-1][0] == "find a city"
    assert steps[-1][1] is False


async def test_livecheck_restores_after_a_failed_rename(
    bridge: Any, fake_world: FakeWorld, g14: ModuleType
) -> None:
    original_kingdom_name = fake_world.kingdom(1).name
    flaky = _Flaky(bridge, [(_is_rename, "rename failed")])

    steps = await g14.run(flaky, lambda question: True)

    assert "aigod_kingdom_set name" in [name for name, passed, _detail in steps if not passed]
    assert fake_world.kingdom(1).name == original_kingdom_name
    assert any(name == "Restore the kingdom and city" and passed for name, passed, _d in steps)


async def test_livecheck_reports_no_reachable_swatch(
    bridge: Any, fake_world: FakeWorld, g14: ModuleType
) -> None:
    # The palette walk is how the check learns the starting index, so failing it
    # also means the color cannot be restored automatically. Both are reported.
    flaky = _Flaky(bridge, [(_is_color_restore, "no route")])

    steps = await g14.run(flaky, lambda question: True)

    discovery = next(detail for name, _passed, detail in steps if name == "find the kingdom color")
    assert "no route" in discovery
    name, passed, detail = steps[-1]
    assert (name, passed) == ("Restore the kingdom and city", False)
    assert "no usable swatch was reachable" in detail


@pytest.mark.parametrize("interrupted", [False, True])
async def test_livecheck_restores_nearest_reachable_swatch(
    bridge: Any, fake_world: FakeWorld, g14: ModuleType, interrupted: bool
) -> None:
    fake_world.kingdom(1).color_hex = "#001003"
    fake_world.ext[KINGDOM_COLORS_KEY] = ["#ffffff", "#001000", "#001004", "#000000"]
    if interrupted:
        bridge = _Flaky(bridge, [(lambda cmd, args: args.get("color_index") == 2, "no route")])

    steps = await g14.run(bridge, lambda _: True)

    index, color = (1, "#001000") if interrupted else (2, "#001004")
    assert all(passed for _, passed, _ in steps), steps
    assert fake_world.kingdom(1).color_hex == color
    assert f"restored to swatch {index} ({color}), nearest to original #001003" in steps[-1][2]


async def test_livecheck_reports_a_failed_city_restore(
    bridge: Any, fake_world: FakeWorld, g14: ModuleType
) -> None:
    flaky = _Flaky(bridge, [(_is_city_restore, "city route down")])

    steps = await g14.run(flaky, lambda question: True)

    name, passed, detail = steps[-1]
    assert (name, passed) == ("Restore the kingdom and city", False)
    assert "city route down" in detail


async def test_livecheck_a_no_answer_fails_the_confirmation(
    bridge: Any, fake_world: FakeWorld, g14: ModuleType
) -> None:
    steps = await g14.run(bridge, lambda question: False)

    confirmed = [passed for name, passed, _detail in steps if name.startswith("map and banners")]
    assert confirmed and not any(confirmed)
    # A human saying no does not block the restore.
    assert steps[-1][1] is True


async def test_livecheck_palette_probe_changes_nothing(
    bridge: Any, fake_world: FakeWorld, g14: ModuleType
) -> None:
    original = fake_world.kingdom(1).color_hex

    count = await g14._palette_count(bridge, 1)

    assert count == len(KINGDOM_COLORS)
    assert fake_world.kingdom(1).color_hex == original
