"""Scenario scoring: objectives, awards, the end of the run and the scoreboard (E3 r05)."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pytest
from rules_support import StubBridge
from scenarios_support import (
    TESTLAND,
    episode_of,
    happen,
    make_scenario_hub,
    manager_of,
    scoreboard_file,
    stored,
    tick,
)

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.app import HubApp
from aigod.core.episode import Episode


def text(*, objectives: str = "", max_years: int = 5, gods: str = '"ignis", "nix"') -> str:
    """A scenario file for `testland`, with the objectives given."""
    return (
        'id = "testland"\ntitle = "Testland"\n'
        'world = { mode = "generate", template = "default", size = "medium", seed = 5 }\n'
        f'speed = "x3"\nmax_years = {max_years}\ngods = [{gods}]\ndirector = "helio"\n'
    ) + objectives


GROW_AT_TWO = """
[[objectives]]
id = "grow"
god = "ignis"
predicate = { year = { op = ">=", value = 2 } }
check = "always"
points = 40
"""


@pytest.fixture
def balance(config_dir: Path) -> Path:
    """The committed `balance.toml`."""
    return config_dir / "balance.toml"


@pytest.fixture
def hub(tmp_path, monkeypatch, bridge, balance) -> HubApp:
    """A hub on a `testland` episode: 5 years, ignis (kingdom 1) and nix (kingdom 2)."""
    return make_scenario_hub(
        tmp_path,
        monkeypatch,
        bridge,
        balance,
        scenario_id="testland",
        scenario=TESTLAND,
    )


def restart(hub: HubApp, tmp_path, monkeypatch, bridge, balance, scenario: str) -> HubApp:
    """A second hub on the same episode folder and config, as after a hub restart."""
    folder = episode_of(hub).path
    return make_scenario_hub(
        tmp_path,
        monkeypatch,
        bridge,
        balance,
        scenario_id="testland",
        scenario=scenario,
        episode=Episode.open(folder),
    )


def progress_events(hub: HubApp) -> list[dict[str, Any]]:
    from rules_support import jsonl

    rows = jsonl(Path(episode_of(hub).path) / "events.jsonl")
    return [row for row in rows if row["type"] == "objective_progress"]


# --- registration ---------------------------------------------------------------------------


def test_a_scenario_episode_registers_the_manager_with_the_engine(hub) -> None:
    manager = manager_of(hub)

    assert manager.scenario_id == "testland"
    assert hub.container.get("rules_engine").handlers["scenario"] is manager
    assert manager.finished is False


def test_an_episode_without_a_scenario_gets_no_manager(
    tmp_path, monkeypatch, bridge, balance
) -> None:
    plain = make_scenario_hub(tmp_path, monkeypatch, bridge, balance)

    assert plain.container.contains("scenario_manager") is False
    assert "scenario" not in plain.container.get("rules_engine").handlers


# --- start ----------------------------------------------------------------------------------


async def test_the_start_year_is_the_first_known_year(hub) -> None:
    await tick(hub, 1)

    assert stored(hub)["scenario"]["start_year"] == 1
    assert stored(hub)["scenario"]["scenario_id"] == "testland"
    assert stored(hub)["scenario"]["finished"] is False

    await tick(hub, 3)
    assert stored(hub)["scenario"]["start_year"] == 1


async def test_a_year_of_zero_is_not_a_start_year(hub) -> None:
    await happen(hub, "world_loaded")

    assert stored(hub).get("scenario", {}).get("start_year") is None


# --- always ---------------------------------------------------------------------------------


async def test_an_always_objective_is_awarded_once_with_its_year(
    hub, tmp_path, monkeypatch, bridge, balance
) -> None:
    build = make_scenario_hub(
        tmp_path / "always",
        monkeypatch,
        bridge,
        balance,
        scenario_id="testland",
        scenario=text(objectives=GROW_AT_TWO),
    )
    await tick(build, 1)
    assert progress_events(build) == []

    await tick(build, 2)
    await tick(build, 3)
    await tick(build, 4)

    (event,) = progress_events(build)
    assert event["source"] == "rules"
    assert event["caused_by"] == "ignis"
    assert event["year"] == 2
    assert event["params"] == {
        "objective_id": "grow",
        "god_id": "ignis",
        "points": 40,
        "achieved": True,
        "year": 2,
        "final": False,
    }
    award = stored(build)["scenario"]["awards"]["ignis"]["grow"]
    assert award == {"points": 40, "year": 2}


async def test_an_always_objective_is_awarded_on_a_matching_event(
    hub, tmp_path, monkeypatch, bridge, balance
) -> None:
    build = make_scenario_hub(
        tmp_path / "event",
        monkeypatch,
        bridge,
        balance,
        scenario_id="testland",
        scenario=text(
            objectives="""
[[objectives]]
id = "first_kill"
god = "nix"
predicate = { event = { type = "king_killed" } }
check = "always"
points = 25
"""
        ),
    )
    await tick(build, 1)
    await happen(build, "city_destroyed")
    assert progress_events(build) == []

    await happen(build, "king_killed")

    (event,) = progress_events(build)
    assert (event["params"]["god_id"], event["params"]["year"]) == ("nix", 1)
    assert event["params"]["final"] is False


async def test_an_always_award_survives_a_restart(
    hub, tmp_path, monkeypatch, bridge, balance
) -> None:
    scenario = text(objectives=GROW_AT_TWO)
    build = make_scenario_hub(
        tmp_path / "again",
        monkeypatch,
        bridge,
        balance,
        scenario_id="testland",
        scenario=scenario,
    )
    await tick(build, 2)
    before = len(progress_events(build))

    second = restart(build, tmp_path / "again", monkeypatch, bridge, balance, scenario)
    await tick(second, 4)

    assert len(progress_events(second)) == before
    assert stored(second)["scenario"]["awards"]["ignis"]["grow"] == {"points": 40, "year": 2}
    assert manager_of(second).scoreboard()["gods"][0]["points"] == 40


# --- at_end ---------------------------------------------------------------------------------


async def test_an_at_end_objective_is_not_awarded_before_the_end(hub) -> None:
    await tick(hub, 1)
    await tick(hub, 5)

    assert progress_events(hub) == []
    assert stored(hub)["scenario"]["awards"] == {}
    assert manager_of(hub).finished is False


async def test_the_end_scores_the_scoreboard_and_pauses_the_game(hub, fake_world) -> None:
    await tick(hub, 1)
    for year in range(2, 6):
        await tick(hub, year)
    assert fake_world.paused is False

    await tick(hub, 6)

    assert fake_world.paused is True
    assert manager_of(hub).finished is True
    assert stored(hub)["scenario"] == {
        "scenario_id": "testland",
        "start_year": 1,
        "finished": True,
        "end_year": 6,
        "awards": {
            "ignis": {"survive": {"points": 100, "year": 6}},
            "nix": {"survive": {"points": 100, "year": 6}},
        },
    }
    assert scoreboard_file(hub) == {
        "scenario_id": "testland",
        "title": "Testland",
        "start_year": 1,
        "end_year": 6,
        "finished": True,
        "gods": [
            {
                "god_id": "ignis",
                "points": 100,
                "rank": 1,
                "objectives": [
                    {"objective_id": "survive", "points": 100, "achieved": True, "year": 6}
                ],
            },
            {
                "god_id": "nix",
                "points": 100,
                "rank": 2,
                "objectives": [
                    {"objective_id": "survive", "points": 100, "achieved": True, "year": 6}
                ],
            },
        ],
    }
    finals = [event for event in progress_events(hub) if event["params"]["final"] is True]
    assert [(event["params"]["god_id"], event["params"]["points"]) for event in finals] == [
        ("ignis", 100),
        ("nix", 100),
    ]
    assert all(event["params"]["achieved"] is True for event in finals)
    assert all(event["params"]["year"] == 6 for event in finals)
    # The final events belong to the end year, and only to it.
    assert all(event["year"] == 6 for event in finals)


async def test_the_end_runs_once_and_survives_a_restart(
    hub, tmp_path, monkeypatch, bridge, balance
) -> None:
    await tick(hub, 1)
    await tick(hub, 6)
    finals = len([event for event in progress_events(hub) if event["params"]["final"] is True])

    await tick(hub, 7)

    assert (
        len([event for event in progress_events(hub) if event["params"]["final"] is True]) == finals
    )
    assert len(progress_events(hub)) == finals

    second = restart(hub, tmp_path, monkeypatch, bridge, balance, TESTLAND)
    await tick(second, 8)

    assert len(progress_events(second)) == finals
    assert manager_of(second).finished is True
    assert scoreboard_file(second)["end_year"] == 6
    assert second.container.get("clock") is not None


async def test_a_predicate_that_cannot_be_answered_leaves_the_objective_unawarded(
    hub, tmp_path, monkeypatch, bridge, balance, caplog
) -> None:
    build = make_scenario_hub(
        tmp_path / "stat",
        monkeypatch,
        bridge,
        balance,
        scenario_id="testland",
        scenario=text(
            objectives="""
[[objectives]]
id = "three_cities"
god = "ignis"
predicate = { stat = { meta = "kingdom", id = 1, field = "cities", op = ">=", value = 3 } }
check = "always"
points = 20
"""
        ),
    )
    caplog.set_level(logging.WARNING, logger="aigod.rules.scenarios.manager")

    await tick(build, 1)
    await tick(build, 2)

    assert progress_events(build) == []
    assert manager_of(build).scoreboard()["gods"][0]["points"] == 0
    seen = [
        record
        for record in caplog.records
        if record.name == "aigod.rules.scenarios.manager"
        and "could not be checked" in record.message
    ]
    assert len(seen) == 1


async def test_the_end_still_writes_the_scoreboard_when_the_pause_fails(
    hub, tmp_path, monkeypatch, balance
) -> None:
    scenario = text(
        max_years=2,
        objectives="""
[[objectives]]
id = "far"
god = "*"
predicate = { year = { op = ">=", value = 900 } }
check = "at_end"
points = 10
""",
    )
    build = make_scenario_hub(
        tmp_path / "pause",
        monkeypatch,
        StubBridge(pause=HubError(HubErrorCode.GAME_REJECTED, "no world loaded")),
        balance,
        scenario_id="testland",
        scenario=scenario,
    )

    await tick(build, 1)
    await tick(build, 3)

    assert manager_of(build).finished is True
    board = scoreboard_file(build)
    assert board["end_year"] == 3
    assert [row["points"] for row in board["gods"]] == [0, 0]
    assert all(row["objectives"][0]["achieved"] is False for row in board["gods"])


# --- scoreboard -----------------------------------------------------------------------------


def two_objective_scenario(
    *, first: str, second: str, points_first: int, points_second: int
) -> str:
    return (
        'id = "testland"\ntitle = "Testland"\n'
        'world = { mode = "load", save = "save1" }\n'
        'speed = "x1"\nmax_years = 5\ngods = ["ignis", "nix"]\n'
        f"""
[[objectives]]
id = "first"
god = "{first}"
predicate = {{ year = {{ op = ">=", value = 1 }} }}
check = "always"
points = {points_first}

[[objectives]]
id = "second"
god = "{second}"
predicate = {{ year = {{ op = ">=", value = 1 }} }}
check = "always"
points = {points_second}
"""
    )


async def test_more_points_win(tmp_path, monkeypatch, bridge, balance) -> None:
    build = make_scenario_hub(
        tmp_path / "points",
        monkeypatch,
        bridge,
        balance,
        scenario_id="testland",
        scenario=two_objective_scenario(
            first="ignis", second="nix", points_first=10, points_second=90
        ),
    )
    await tick(build, 1)

    rows = manager_of(build).scoreboard()["gods"]

    assert [(row["god_id"], row["points"], row["rank"]) for row in rows] == [
        ("nix", 90, 1),
        ("ignis", 10, 2),
    ]


async def test_equal_points_go_to_the_earlier_last_award(
    tmp_path, monkeypatch, bridge, balance
) -> None:
    scenario = (
        'id = "testland"\ntitle = "Testland"\n'
        'world = { mode = "load", save = "save1" }\n'
        'speed = "x1"\nmax_years = 5\ngods = ["ignis", "nix"]\n'
        """
[[objectives]]
id = "early"
god = "ignis"
predicate = { year = { op = ">=", value = 1 } }
check = "always"
points = 50

[[objectives]]
id = "late"
god = "nix"
predicate = { year = { op = ">=", value = 3 } }
check = "always"
points = 50
"""
    )
    build = make_scenario_hub(
        tmp_path / "years",
        monkeypatch,
        bridge,
        balance,
        scenario_id="testland",
        scenario=scenario,
    )
    await tick(build, 1)
    await tick(build, 3)

    rows = manager_of(build).scoreboard()["gods"]

    assert [(row["god_id"], row["rank"]) for row in rows] == [("ignis", 1), ("nix", 2)]


async def test_equal_points_and_year_go_by_god_id(tmp_path, monkeypatch, bridge, balance) -> None:
    build = make_scenario_hub(
        tmp_path / "ids",
        monkeypatch,
        bridge,
        balance,
        scenario_id="testland",
        scenario=two_objective_scenario(
            first="nix", second="ignis", points_first=50, points_second=50
        ),
    )
    await tick(build, 1)

    rows = manager_of(build).scoreboard()["gods"]

    assert [row["god_id"] for row in rows] == ["ignis", "nix"]
    assert [row["rank"] for row in rows] == [1, 2]


async def test_a_god_with_no_objectives_still_appears(
    hub, tmp_path, monkeypatch, bridge, balance
) -> None:
    build = make_scenario_hub(
        tmp_path / "silent",
        monkeypatch,
        bridge,
        balance,
        scenario_id="testland",
        scenario=text(gods='"ignis", "nix", "mira"'),
    )
    await tick(build, 1)

    rows = manager_of(build).scoreboard()["gods"]

    assert [row["god_id"] for row in rows] == ["ignis", "mira", "nix"]
    assert rows[2] == {"god_id": "nix", "points": 0, "rank": 3, "objectives": []}


async def test_the_end_reports_the_reason_for_an_unscorable_objective(
    tmp_path, monkeypatch, bridge, balance
) -> None:
    scenario = text(
        gods='"ignis", "mira"',
        max_years=2,
        objectives="""
[[objectives]]
id = "patron_alive"
god = "*"
predicate = { exists = { meta = "kingdom", id = "$patron" } }
check = "at_end"
points = 100
""",
    )
    build = make_scenario_hub(
        tmp_path / "unscorable",
        monkeypatch,
        bridge,
        balance,
        scenario_id="testland",
        scenario=scenario,
    )
    await tick(build, 1)
    await tick(build, 3)

    board = scoreboard_file(build)
    ignis, mira = board["gods"]
    assert (ignis["points"], ignis["objectives"][0]["achieved"]) == (100, True)
    assert mira["points"] == 0
    assert mira["objectives"] == [
        {
            "objective_id": "patron_alive",
            "points": 0,
            "achieved": False,
            "unscorable": "no patron kingdom",
        }
    ]
    finals = [event for event in progress_events(build) if event["params"]["final"] is True]
    assert [event["params"]["god_id"] for event in finals] == ["ignis"]
