"""Scenario lookup, world arguments and objective expansion (E3 r05)."""

from __future__ import annotations

from pathlib import Path

import pytest
from scenarios_support import write_scenario

from aigod.contracts.config import GenerateWorld, LoadWorld, ObjectiveCheck, ScenarioConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.rules.scenarios.load import (
    EXAMPLES_DIR,
    NO_PATRON_REASON,
    ZONE_SIZES,
    expand_objectives,
    find_scenario,
    generate_arguments,
    list_scenarios,
    replace_patron,
    scenario_files,
    substitute_patron,
    uses_patron,
    world_command,
)

EXAMPLE_IDS = ("biggest_empire_by_300", "last_pantheon", "sandbox", "save_the_last_people")

SMALL_SCENARIO = """
id = "{id}"
title = "{title}"
world = {{ mode = "generate", template = "default", size = "small", seed = 3 }}
speed = "x2"
max_years = 10
gods = ["ignis", "nix"]
"""


def scenario(directory: Path, scenario_id: str = "small", title: str = "Small") -> Path:
    return write_scenario(
        directory, scenario_id, SMALL_SCENARIO.format(id=scenario_id, title=title)
    )


# --- lookup ---------------------------------------------------------------------------------


def test_the_config_folder_wins_over_the_packaged_example(tmp_path) -> None:
    cfg_dir = tmp_path / "config"
    path = scenario(cfg_dir, "sandbox", "Sandbox at home")

    found = find_scenario(cfg_dir, "sandbox")

    assert found.id == "sandbox"
    assert found.title == "Sandbox at home"
    assert scenario_files(cfg_dir)["sandbox"] == path
    rows = {scenario_id: (title, file) for scenario_id, title, file in list_scenarios(cfg_dir)}
    assert rows["sandbox"] == ("Sandbox at home", path)
    assert len([row for row in rows if row == "sandbox"]) == 1


def test_the_packaged_example_is_the_fallback(tmp_path) -> None:
    found = find_scenario(tmp_path / "config", "last_pantheon")

    assert found.title == "Last Pantheon Standing"
    assert (
        scenario_files(tmp_path / "config")["last_pantheon"] == EXAMPLES_DIR / "last_pantheon.toml"
    )


def test_an_unknown_id_is_not_found_and_lists_the_known_ids(tmp_path) -> None:
    with pytest.raises(HubError) as raised:
        find_scenario(tmp_path / "config", "atlantis")

    assert raised.value.code == HubErrorCode.NOT_FOUND
    assert "atlantis" in raised.value.message
    for scenario_id in EXAMPLE_IDS:
        assert scenario_id in raised.value.message


@pytest.mark.parametrize("scenario_id", ["../secrets", "a/b", "", "x" * 65])
def test_a_path_like_id_is_not_found(tmp_path, scenario_id) -> None:
    scenario(tmp_path / "config", "small")
    with pytest.raises(HubError) as raised:
        find_scenario(tmp_path / "config", scenario_id)
    assert raised.value.code == HubErrorCode.NOT_FOUND


def test_a_file_whose_id_differs_from_its_name_is_bad_args(tmp_path) -> None:
    write_scenario(tmp_path / "config", "small", SMALL_SCENARIO.format(id="other", title="Other"))

    with pytest.raises(HubError) as raised:
        find_scenario(tmp_path / "config", "small")

    assert raised.value.code == HubErrorCode.BAD_ARGS
    assert "other" in raised.value.message


@pytest.mark.parametrize("scenario_id", EXAMPLE_IDS)
def test_the_packaged_examples_load(tmp_path, scenario_id) -> None:
    found = find_scenario(tmp_path / "config", scenario_id)

    assert found.id == scenario_id
    assert found.title != ""
    assert found.max_years >= 1
    assert found.gods


def test_list_scenarios_names_both_places(tmp_path) -> None:
    scenario(tmp_path / "config", "small", "Small")

    ids = [scenario_id for scenario_id, _title, _path in list_scenarios(tmp_path / "config")]

    assert ids == [
        "biggest_empire_by_300",
        "last_pantheon",
        "sandbox",
        "save_the_last_people",
        "small",
    ]


# --- world arguments ------------------------------------------------------------------------


@pytest.mark.parametrize(("size", "zones"), sorted(ZONE_SIZES.items()))
def test_a_size_names_both_zone_counts(size, zones) -> None:
    world = GenerateWorld(mode="generate", template="default", size=size, seed=1)

    assert generate_arguments(world) == {"zone_x": zones[0], "zone_y": zones[1]}
    assert world_command(world) == (
        "generate_world",
        {"zone_x": zones[0], "zone_y": zones[1]},
    )


def test_an_unknown_size_is_bad_args() -> None:
    world = GenerateWorld(mode="generate", template="default", size="huge", seed=1)

    with pytest.raises(HubError) as raised:
        generate_arguments(world)

    assert raised.value.code == HubErrorCode.BAD_ARGS
    assert "huge" in raised.value.message


def test_a_template_other_than_default_is_bad_args() -> None:
    world = GenerateWorld(mode="generate", template="islands", size="medium", seed=1)

    with pytest.raises(HubError) as raised:
        generate_arguments(world)

    assert raised.value.code == HubErrorCode.BAD_ARGS
    assert "islands" in raised.value.message


def test_a_save_world_loads_by_path() -> None:
    assert world_command(LoadWorld(mode="load", save="save3")) == ("load_world", {"path": "save3"})


# --- objective expansion --------------------------------------------------------------------


def bound_scenario(tmp_path, objectives: str) -> ScenarioConfig:
    text = (
        'id = "bound"\ntitle = "Bound"\n'
        'world = { mode = "load", save = "save1" }\n'
        'speed = "x1"\nmax_years = 10\ngods = ["ignis", "mira"]\n'
    ) + objectives
    write_scenario(tmp_path, "bound", text)
    return find_scenario(tmp_path, "bound")


def test_a_star_god_objective_is_one_per_scenario_god(tmp_path) -> None:
    scenario = bound_scenario(
        tmp_path,
        """
[[objectives]]
id = "survive"
god = "*"
predicate = { exists = { meta = "kingdom", id = 1 } }
check = "at_end"
points = 100
""",
    )

    bound = expand_objectives(scenario, {"ignis": 1, "mira": 2})

    assert [(item.god_id, item.objective_id) for item in bound] == [
        ("ignis", "survive"),
        ("mira", "survive"),
    ]
    assert all(item.check is ObjectiveCheck.at_end for item in bound)
    assert all(item.points == 100 for item in bound)
    assert all(item.unscorable is None for item in bound)


def test_a_named_god_gets_only_that_god(tmp_path) -> None:
    scenario = bound_scenario(
        tmp_path,
        """
[[objectives]]
id = "own_king"
god = "mira"
predicate = { year = { op = ">=", value = 5 } }
check = "always"
points = 30
""",
    )

    bound = expand_objectives(scenario, {"ignis": 1, "mira": 2})

    assert [(item.god_id, item.check) for item in bound] == [("mira", ObjectiveCheck.always)]
    assert bound[0].points == 30


def test_the_patron_id_is_replaced_in_exists_and_stat_leaves(tmp_path) -> None:
    scenario = bound_scenario(
        tmp_path,
        """
[[objectives]]
id = "patron_alive"
god = "*"
predicate = { exists = { meta = "kingdom", id = "$patron" } }
check = "at_end"
points = 100

[[objectives]]
id = "three_cities"
god = "*"
predicate = { stat = { meta = "kingdom", id = "$patron", field = "cities", op = ">=", value = 3 } }
check = "always"
points = 20
""",
    )

    bound = expand_objectives(scenario, {"ignis": 7, "mira": 8})
    ids = {(item.god_id, item.objective_id): item for item in bound}

    assert ids[("ignis", "patron_alive")].predicate.model_dump() == {
        "exists": {"meta": "kingdom", "id": 7}
    }
    assert ids[("mira", "three_cities")].predicate.model_dump() == {
        "stat": {"meta": "kingdom", "id": 8, "field": "cities", "op": ">=", "value": 3}
    }
    assert not uses_patron(ids[("ignis", "patron_alive")].predicate)


def test_the_patron_id_is_replaced_in_an_event_leaf() -> None:
    # `ScenarioConfig` refuses a string for `event.kingdom_id` (CONTRACTS 6.1: the
    # singular keys take an int), so the event branch is reached through the dumped
    # form only. It is still replaced there, so a contract that allows it later works.
    dumped = {"event": {"type": "city_destroyed", "kingdom_id": "$patron"}}

    assert replace_patron(dumped, 12) == 1
    assert dumped == {"event": {"type": "city_destroyed", "kingdom_id": 12}}


def test_a_patron_inside_a_combinator_is_replaced(tmp_path) -> None:
    scenario = bound_scenario(
        tmp_path,
        """
[[objectives]]
id = "deep"
god = "*"
check = "always"
points = 10

[[objectives.predicate.not.all]]
exists = { meta = "kingdom", id = "$patron" }

[[objectives.predicate.not.all]]
year = { op = ">=", value = 9 }
""",
    )

    bound = expand_objectives(scenario, {"ignis": 3, "mira": 4})

    assert bound[0].predicate.model_dump() == {
        "not": {
            "all": [
                {"exists": {"meta": "kingdom", "id": 3}},
                {"year": {"op": ">=", "value": 9}},
            ]
        }
    }


def test_a_god_without_a_patron_gets_an_unscorable_objective(tmp_path) -> None:
    scenario = bound_scenario(
        tmp_path,
        """
[[objectives]]
id = "patron_alive"
god = "*"
predicate = { exists = { meta = "kingdom", id = "$patron" } }
check = "at_end"
points = 100
""",
    )

    bound = expand_objectives(scenario, {"ignis": 1, "mira": None})
    ids = {item.god_id: item for item in bound}

    assert ids["ignis"].unscorable is None
    assert ids["mira"].unscorable == NO_PATRON_REASON
    # The placeholder stays in the predicate: nothing may evaluate it.
    assert uses_patron(ids["mira"].predicate)


def test_an_objective_without_patron_ids_stays_scorable_without_a_patron(tmp_path) -> None:
    scenario = bound_scenario(
        tmp_path,
        """
[[objectives]]
id = "grow"
god = "*"
predicate = { year = { op = ">=", value = 10 } }
check = "always"
points = 15
""",
    )

    bound = expand_objectives(scenario, {"ignis": 1, "mira": None})

    assert [(item.god_id, item.unscorable) for item in bound] == [
        ("ignis", None),
        ("mira", None),
    ]


def test_a_predicate_without_the_placeholder_is_returned_unchanged(tmp_path) -> None:
    from aigod.contracts.rules import Predicate

    predicate = Predicate.model_validate({"year": {"op": ">=", "value": 2}})

    assert substitute_patron(predicate, 4) is predicate


def test_substitute_patron_refuses_without_a_patron() -> None:
    from aigod.contracts.rules import Predicate
    from aigod.rules.scenarios.load import PatronRequired

    predicate = Predicate.model_validate(
        {"stat": {"meta": "kingdom", "id": "$patron", "field": "cities", "op": ">=", "value": 1}}
    )

    with pytest.raises(PatronRequired):
        substitute_patron(predicate, None)
