"""The `aigod_plot_*` fake handlers match the real commands (CONTRACTS.md 2.6).

A hub test relies on these handlers behaving like the C# commands on a live
world, so the tests here pin the contract shapes (parsed with the
`aigod.contracts.bridge` models), the error codes and messages, the page
window, and the lifecycle the real `PlotManager` runs.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from fakes.fake_bridge import DEFAULT_TOKEN, make_app
from fakes.fake_world import FakeWorld
from fakes.handlers import aigod_plots
from fakes.world_fixture import make_world
from starlette.applications import Starlette

from aigod.contracts.bridge import (
    PlotCancelResult,
    PlotsPage,
    PlotStartResult,
    PlotTypesResult,
)

# Fixture world: actor 1 is kingdom 1's king, actor 2 leads city 1 of kingdom 1.
KING_ID = 1
LEADER_ID = 2
SECOND_LEADER_ID = 6
# `summon_meteor_rain` is a rite: a king or city leader whose kingdom is at war.
METEOR = "summon_meteor_rain"


async def post(
    app: Starlette, name: str, args: dict[str, Any] | None = None
) -> tuple[int, dict[str, Any]]:
    """One `POST /cmd` through the ASGI app. Returns (status, body)."""
    transport = httpx.ASGITransport(app=app)
    headers = {"Authorization": f"Bearer {DEFAULT_TOKEN}"}
    async with httpx.AsyncClient(transport=transport, base_url="http://fake") as client:
        response = await client.post(
            "/cmd", json={"name": name, "args": args or {}}, headers=headers
        )
    return response.status_code, response.json()


@pytest.fixture
def app(fake_world: FakeWorld) -> Starlette:
    """The fake bridge over the fixture world, with the default token."""
    return make_app(fake_world)


# aigod_plot_types_list.


async def test_plot_types_list_validates_contract(app: Starlette) -> None:
    status, body = await post(app, "aigod_plot_types_list")
    assert status == 200
    result = PlotTypesResult.model_validate(body["result"])
    ids = {entry.id for entry in result.plot_types}
    assert {"rebellion", "new_war", "summon_meteor_rain", "cause_rebellion"} <= ids
    assert len(result.plot_types) == len(ids)


async def test_plot_types_list_carries_groups(app: Starlette) -> None:
    status, body = await post(app, "aigod_plot_types_list")
    assert status == 200
    groups = {entry["id"]: entry["group"] for entry in body["result"]["plot_types"]}
    assert groups["rebellion"] == "diplomacy"
    assert groups["summon_meteor_rain"] == "rites_wrathful"
    assert groups["new_book"] == "plots_others"
    # Every group is a non-empty string: the contract field has min_length 1.
    assert all(group for group in groups.values())


async def test_plot_types_list_works_without_a_world(app: Starlette, fake_world: FakeWorld) -> None:
    """The catalog is loaded before any world; CONTRACTS.md 2.6 marks it no-world."""
    fake_world.world_loaded = False
    status, body = await post(app, "aigod_plot_types_list")
    assert status == 200
    assert len(body["result"]["plot_types"]) > 0


async def test_plot_types_list_is_sorted_by_id(app: Starlette) -> None:
    """The real command sorts with `PlotTypeCatalog.SortedIds`, not library order."""
    status, body = await post(app, "aigod_plot_types_list")
    ids = [entry["id"] for entry in body["result"]["plot_types"]]
    assert ids == sorted(ids)
    assert ids[0] == "alliance_create"


async def test_plot_types_list_rejects_unknown_args(app: Starlette) -> None:
    status, body = await post(app, "aigod_plot_types_list", {"limit": 5})
    assert status == 400
    assert body["error"]["code"] == "BAD_ARGS"


async def test_a_bad_page_window_beats_a_missing_world(
    app: Starlette, fake_world: FakeWorld
) -> None:
    """Arguments are read first, so this is BAD_ARGS, not GAME_REJECTED."""
    fake_world.world_loaded = False
    status, body = await post(app, "aigod_plots_list", {"limit": 0})
    assert status == 400
    assert body["error"]["code"] == "BAD_ARGS"


async def test_a_bad_start_argument_beats_a_missing_world(
    app: Starlette, fake_world: FakeWorld
) -> None:
    fake_world.world_loaded = False
    status, body = await post(app, "aigod_plot_start", {"author_actor_id": 0, "type_id": METEOR})
    assert status == 400
    assert body["error"]["code"] == "BAD_ARGS"


async def test_plot_start_rejects_an_overlong_type_id(app: Starlette) -> None:
    status, body = await post(
        app, "aigod_plot_start", {"author_actor_id": LEADER_ID, "type_id": "x" * 65}
    )
    assert status == 400
    assert body["error"]["code"] == "BAD_ARGS"
    assert "64" in body["error"]["message"]


# aigod_plots_list.


async def test_plots_list_is_empty_on_a_fresh_world(app: Starlette) -> None:
    status, body = await post(app, "aigod_plots_list")
    assert status == 200
    page = PlotsPage.model_validate(body["result"])
    assert page.plots == []
    assert page.has_more is False


async def test_plots_list_needs_a_world(app: Starlette, fake_world: FakeWorld) -> None:
    fake_world.world_loaded = False
    status, body = await post(app, "aigod_plots_list")
    assert status == 422
    assert body["error"]["code"] == "GAME_REJECTED"
    assert body["error"]["message"] == "no world loaded"


async def test_plots_list_shows_a_started_plot(app: Starlette) -> None:
    _, started = await post(
        app, "aigod_plot_start", {"author_actor_id": LEADER_ID, "type_id": METEOR}
    )
    plot_id = started["result"]["plot_id"]

    status, body = await post(app, "aigod_plots_list")
    assert status == 200
    page = PlotsPage.model_validate(body["result"])
    assert [plot.id for plot in page.plots] == [plot_id]
    entry = page.plots[0]
    assert entry.type_id == METEOR
    assert entry.author_actor_id == LEADER_ID
    assert entry.state == "active"
    assert entry.progress == 0.0


async def test_plots_list_carries_a_null_author(app: Starlette, fake_world: FakeWorld) -> None:
    """CONTRACTS.md 2.6: `author_actor_id` is null when the game has no founder id."""
    fake_world.ext[aigod_plots.EXT_KEY] = {
        "plots": [
            {
                "id": 3,
                "type_id": "new_war",
                "author_actor_id": None,
                "state": "unknown",
                "progress_current": 0.0,
                "progress_max": 60.0,
            }
        ],
        "next_plot_id": 4,
    }
    status, body = await post(app, "aigod_plots_list")
    assert status == 200
    page = PlotsPage.model_validate(body["result"])
    assert page.plots[0].author_actor_id is None
    # A state this build does not name is passed through, not invented.
    assert page.plots[0].state == "unknown"


async def test_plots_list_is_sorted_by_id(app: Starlette, fake_world: FakeWorld) -> None:
    fake_world.ext[aigod_plots.EXT_KEY] = {
        "plots": [
            {
                "id": 7,
                "type_id": "new_war",
                "author_actor_id": KING_ID,
                "state": "active",
                "progress_current": 0.0,
                "progress_max": 60.0,
            },
            {
                "id": 2,
                "type_id": "new_culture",
                "author_actor_id": LEADER_ID,
                "state": "active",
                "progress_current": 0.0,
                "progress_max": 60.0,
            },
        ],
        "next_plot_id": 8,
    }
    _, body = await post(app, "aigod_plots_list")
    assert [plot["id"] for plot in body["result"]["plots"]] == [2, 7]


async def test_plots_list_paginates(app: Starlette, fake_world: FakeWorld) -> None:
    fake_world.kingdoms[1].alive = False
    for actor_id in (KING_ID, LEADER_ID):
        status, body = await post(
            app, "aigod_plot_start", {"author_actor_id": actor_id, "type_id": METEOR}
        )
        assert status == 200, body

    status, body = await post(app, "aigod_plots_list", {"limit": 1})
    assert status == 200
    assert len(body["result"]["plots"]) == 1
    assert body["result"]["has_more"] is True

    status, body = await post(app, "aigod_plots_list", {"limit": 1, "offset": 1})
    assert len(body["result"]["plots"]) == 1
    assert body["result"]["has_more"] is False


@pytest.mark.parametrize(("args", "field"), [({"limit": 0}, "limit"), ({"offset": -1}, "offset")])
async def test_plots_list_rejects_a_bad_page_window(
    app: Starlette, args: dict[str, Any], field: str
) -> None:
    status, body = await post(app, "aigod_plots_list", args)
    assert status == 400
    assert body["error"]["code"] == "BAD_ARGS"
    assert field in body["error"]["message"]


async def test_plots_list_accepts_an_integral_float_limit(app: Starlette) -> None:
    """CONTRACTS.md 1: integer arguments accept integral floats."""
    status, body = await post(app, "aigod_plots_list", {"limit": 10.0})
    assert status == 200


# aigod_plot_start.


async def test_plot_start_validates_contract(app: Starlette) -> None:
    status, body = await post(
        app, "aigod_plot_start", {"author_actor_id": LEADER_ID, "type_id": METEOR}
    )
    assert status == 200
    result = PlotStartResult.model_validate(body["result"])
    assert result.plot_id >= 1


async def test_plot_start_does_not_check_the_author_level(
    app: Starlette, fake_world: FakeWorld
) -> None:
    """A forced start is not level-gated: only the plots editor's unforced path is."""
    actor = fake_world.actor(LEADER_ID)
    assert actor is not None
    actor.level = 1
    status, body = await post(
        app, "aigod_plot_start", {"author_actor_id": LEADER_ID, "type_id": METEOR}
    )
    assert status == 200, body


async def test_plot_start_ids_are_unique_per_world(app: Starlette) -> None:
    first = await post(app, "aigod_plot_start", {"author_actor_id": KING_ID, "type_id": METEOR})
    second = await post(app, "aigod_plot_start", {"author_actor_id": LEADER_ID, "type_id": METEOR})
    assert first[1]["result"]["plot_id"] != second[1]["result"]["plot_id"]


async def test_plot_start_needs_a_world(app: Starlette, fake_world: FakeWorld) -> None:
    fake_world.world_loaded = False
    status, body = await post(
        app, "aigod_plot_start", {"author_actor_id": LEADER_ID, "type_id": METEOR}
    )
    assert status == 422
    assert body["error"]["code"] == "GAME_REJECTED"
    assert body["error"]["message"] == "no world loaded"


async def test_plot_start_rejects_a_missing_author(app: Starlette) -> None:
    status, body = await post(app, "aigod_plot_start", {"author_actor_id": 9999, "type_id": METEOR})
    assert status == 400
    assert body["error"]["code"] == "BAD_ARGS"
    assert body["error"]["message"] == "actor 9999 not found"


async def test_plot_start_rejects_a_dead_author(app: Starlette, fake_world: FakeWorld) -> None:
    actor = fake_world.actor(LEADER_ID)
    assert actor is not None
    actor.alive = False
    status, body = await post(
        app, "aigod_plot_start", {"author_actor_id": LEADER_ID, "type_id": METEOR}
    )
    assert status == 422
    assert body["error"]["code"] == "GAME_REJECTED"
    # A gate failure carries the same prefix the real command adds.
    assert f"plot could not start: actor {LEADER_ID} is dead" == body["error"]["message"]


async def test_plot_start_rejects_an_unknown_type_with_suggestions(app: Starlette) -> None:
    status, body = await post(
        app, "aigod_plot_start", {"author_actor_id": LEADER_ID, "type_id": "summon_meteor_ran"}
    )
    assert status == 400
    assert body["error"]["code"] == "UNKNOWN_ASSET"
    assert "summon_meteor_rain" in body["error"]["did_you_mean"]
    assert len(body["error"]["did_you_mean"]) <= 5


async def test_a_missing_author_beats_an_unknown_type(app: Starlette) -> None:
    """The author is resolved first, as the real command does."""
    status, body = await post(
        app, "aigod_plot_start", {"author_actor_id": 9999, "type_id": "no_such_plot"}
    )
    assert status == 400
    assert body["error"]["code"] == "BAD_ARGS"
    assert body["error"]["message"] == "actor 9999 not found"


async def test_an_unknown_type_beats_a_dead_author(app: Starlette, fake_world: FakeWorld) -> None:
    """The type is resolved before the gates, as the real command does."""
    actor = fake_world.actor(LEADER_ID)
    assert actor is not None
    actor.alive = False
    status, body = await post(
        app, "aigod_plot_start", {"author_actor_id": LEADER_ID, "type_id": "no_such_plot"}
    )
    assert status == 400
    assert body["error"]["code"] == "UNKNOWN_ASSET"


async def test_plot_start_refuses_when_the_role_does_not_fit(
    app: Starlette, fake_world: FakeWorld
) -> None:
    """`new_war` is king-only; a city leader cannot start it."""
    actor = fake_world.actor(LEADER_ID)
    assert actor is not None and not actor.is_king
    status, body = await post(
        app, "aigod_plot_start", {"author_actor_id": LEADER_ID, "type_id": "new_war"}
    )
    assert status == 422
    assert body["error"]["code"] == "GAME_REJECTED"
    assert body["error"]["message"] == "plot could not start: author role cannot start this plot"


async def test_plot_start_refuses_an_author_that_already_has_a_plot(
    app: Starlette,
) -> None:
    """CONTRACTS.md 2.6: the author's plot is refused, and not cancelled."""
    first = await post(app, "aigod_plot_start", {"author_actor_id": LEADER_ID, "type_id": METEOR})
    assert first[0] == 200, first
    plot_id = first[1]["result"]["plot_id"]

    status, body = await post(
        app, "aigod_plot_start", {"author_actor_id": LEADER_ID, "type_id": METEOR}
    )
    assert status == 422
    assert body["error"]["code"] == "GAME_REJECTED"
    assert body["error"]["message"] == f"plot could not start: actor {LEADER_ID} already has a plot"
    assert "cancel" not in body["error"]["message"]
    # The refusal left the first plot alone.
    _, listed = await post(app, "aigod_plots_list")
    entry = next(plot for plot in listed["result"]["plots"] if plot["id"] == plot_id)
    assert entry["state"] == "active"


async def test_plot_start_refuses_when_the_kingdom_is_not_at_war(
    app: Starlette, fake_world: FakeWorld
) -> None:
    """A rite needs `kingdom.hasEnemies()`; the fixture's war is between 1 and 2."""
    fake_world.wars = []
    status, body = await post(
        app, "aigod_plot_start", {"author_actor_id": LEADER_ID, "type_id": METEOR}
    )
    assert status == 422
    assert body["error"]["message"] == (
        "plot could not start: the plot force conditions are not met"
    )


async def test_plot_start_refuses_when_a_world_law_is_off(
    app: Starlette, fake_world: FakeWorld
) -> None:
    """`new_war` needs `world_law_diplomacy`; the king is the only valid author."""
    for law in fake_world.laws:
        if law.id == "world_law_diplomacy":
            law.enabled = False
    status, body = await post(
        app, "aigod_plot_start", {"author_actor_id": KING_ID, "type_id": "new_war"}
    )
    assert status == 422
    assert body["error"]["message"] == "plot could not start: a world law this plot needs is off"


async def test_plot_start_refuses_a_wild_actor(app: Starlette, fake_world: FakeWorld) -> None:
    wild = fake_world.add_actor("wolf", 20, 20)
    status, body = await post(
        app, "aigod_plot_start", {"author_actor_id": wild.id, "type_id": METEOR}
    )
    assert status == 422
    assert body["error"]["message"] == "plot could not start: author role cannot start this plot"


async def test_plot_start_refuses_a_wild_actor_when_the_type_allows_clan_members(
    app: Starlette, fake_world: FakeWorld
) -> None:
    """`new_book` lists `clan_member`, which the fake reads as "belongs to a kingdom"."""
    wild = fake_world.add_actor("wolf", 20, 20)
    status, body = await post(
        app, "aigod_plot_start", {"author_actor_id": wild.id, "type_id": "new_book"}
    )
    assert status == 422
    assert body["error"]["message"] == "plot could not start: author role cannot start this plot"


async def test_plot_start_never_leaves_a_plot_after_a_refusal(
    app: Starlette, fake_world: FakeWorld
) -> None:
    status, _ = await post(
        app, "aigod_plot_start", {"author_actor_id": LEADER_ID, "type_id": "new_war"}
    )
    assert status == 422
    status, body = await post(app, "aigod_plots_list")
    assert body["result"]["plots"] == []


# aigod_plot_cancel.


async def test_plot_cancel_validates_contract(app: Starlette) -> None:
    _, started = await post(
        app, "aigod_plot_start", {"author_actor_id": LEADER_ID, "type_id": METEOR}
    )
    plot_id = started["result"]["plot_id"]
    status, body = await post(app, "aigod_plot_cancel", {"plot_id": plot_id})
    assert status == 200
    result = PlotCancelResult.model_validate(body["result"])
    assert result.cancelled is True


async def test_plot_cancel_marks_the_plot_cancelled(app: Starlette) -> None:
    _, started = await post(
        app, "aigod_plot_start", {"author_actor_id": LEADER_ID, "type_id": METEOR}
    )
    plot_id = started["result"]["plot_id"]
    await post(app, "aigod_plot_cancel", {"plot_id": plot_id})

    _, body = await post(app, "aigod_plots_list")
    entry = next(plot for plot in body["result"]["plots"] if plot["id"] == plot_id)
    assert entry["state"] == "cancelled"


async def test_plot_cancel_frees_the_author(app: Starlette) -> None:
    """`Plot.finishPlot` calls `leavePlot`, so the author can start another plot."""
    await post(app, "aigod_plot_start", {"author_actor_id": LEADER_ID, "type_id": METEOR})
    _, started = await post(
        app, "aigod_plot_start", {"author_actor_id": LEADER_ID, "type_id": METEOR}
    )
    assert started["error"]["code"] == "GAME_REJECTED"

    _, listed = await post(app, "aigod_plots_list")
    plot_id = listed["result"]["plots"][0]["id"]
    assert (await post(app, "aigod_plot_cancel", {"plot_id": plot_id}))[0] == 200

    status, body = await post(
        app, "aigod_plot_start", {"author_actor_id": LEADER_ID, "type_id": METEOR}
    )
    assert status == 200, body


async def test_plot_cancel_needs_a_world(app: Starlette, fake_world: FakeWorld) -> None:
    fake_world.world_loaded = False
    status, body = await post(app, "aigod_plot_cancel", {"plot_id": 1})
    assert status == 422
    assert body["error"]["message"] == "no world loaded"


async def test_plot_cancel_rejects_a_missing_plot(app: Starlette) -> None:
    status, body = await post(app, "aigod_plot_cancel", {"plot_id": 42})
    assert status == 400
    assert body["error"]["code"] == "BAD_ARGS"
    assert body["error"]["message"] == "plot 42 not found"


async def test_plot_cancel_twice_is_refused(app: Starlette) -> None:
    _, started = await post(
        app, "aigod_plot_start", {"author_actor_id": LEADER_ID, "type_id": METEOR}
    )
    plot_id = started["result"]["plot_id"]
    assert (await post(app, "aigod_plot_cancel", {"plot_id": plot_id}))[0] == 200

    status, body = await post(app, "aigod_plot_cancel", {"plot_id": plot_id})
    assert status == 422
    assert body["error"]["code"] == "GAME_REJECTED"
    assert "not active" in body["error"]["message"]


# Lifecycle: the fake's plot state follows the world's.


async def test_plots_survive_a_save_and_load(app: Starlette) -> None:
    _, started = await post(
        app, "aigod_plot_start", {"author_actor_id": LEADER_ID, "type_id": METEOR}
    )
    plot_id = started["result"]["plot_id"]
    assert (await post(app, "save_world", {"folder": "plots-test"}))[0] == 200

    await post(app, "aigod_plot_cancel", {"plot_id": plot_id})
    assert (await post(app, "load_world", {"path": "plots-test"}))[0] == 200

    _, body = await post(app, "aigod_plots_list")
    entry = next(plot for plot in body["result"]["plots"] if plot["id"] == plot_id)
    assert entry["state"] == "active"


async def test_a_save_without_plots_clears_the_live_plots(
    app: Starlette, fake_world: FakeWorld
) -> None:
    """The key is registered on any call into the module, so an early save counts.

    The registration must not wait for the first plot: a save taken before any
    plot exists carries no plots entry, and loading it back has to drop the
    plots a later command created.
    """
    # Any handler call registers the key, including the no-world type list.
    await post(app, "aigod_plot_types_list")
    assert aigod_plots.EXT_KEY in fake_world.saved_ext_keys

    assert (await post(app, "save_world", {"folder": "no-plots"}))[0] == 200

    await post(app, "aigod_plot_start", {"author_actor_id": LEADER_ID, "type_id": METEOR})
    _, before = await post(app, "aigod_plots_list")
    assert len(before["result"]["plots"]) == 1

    assert (await post(app, "load_world", {"path": "no-plots"}))[0] == 200
    _, after = await post(app, "aigod_plots_list")
    assert after["result"]["plots"] == []


async def test_a_plot_whose_author_is_gone_is_dropped(
    app: Starlette, fake_world: FakeWorld
) -> None:
    fake_world.ext[aigod_plots.EXT_KEY] = {
        "plots": [
            {
                "id": 1,
                "type_id": "new_war",
                "author_actor_id": 9999,
                "state": "active",
                "progress_current": 0.0,
                "progress_max": 60.0,
            }
        ],
        "next_plot_id": 2,
    }
    _, body = await post(app, "aigod_plots_list")
    assert body["result"]["plots"] == []


async def test_generate_leaves_no_plots(app: Starlette) -> None:
    """A new world has a fresh plot manager, so no plots survive."""
    await post(app, "aigod_plot_start", {"author_actor_id": LEADER_ID, "type_id": METEOR})
    assert (await post(app, "generate_world", {}))[0] == 200

    _, body = await post(app, "aigod_plots_list")
    assert body["result"]["plots"] == []


async def test_capabilities_lists_the_plot_commands(app: Starlette) -> None:
    status, body = await post(app, "aigod_ping")  # a known command to warm the app
    assert status == 200

    transport = httpx.ASGITransport(app=app)
    headers = {"Authorization": f"Bearer {DEFAULT_TOKEN}"}
    async with httpx.AsyncClient(transport=transport, base_url="http://fake") as client:
        response = await client.get("/capabilities", headers=headers)
    commands = {entry["name"]: entry for entry in response.json()["commands"]}
    assert commands["aigod_plot_start"]["category"] == "action"
    assert commands["aigod_plot_types_list"]["category"] == "discovery"
    assert commands["aigod_plots_list"]["category"] == "read"
    assert commands["aigod_plot_cancel"]["category"] == "action"


def test_plot_catalog_covers_every_group() -> None:
    groups = {entry["group"] for entry in aigod_plots.PLOT_TYPES}
    assert groups == {
        "diplomacy",
        "plots_others",
        "language",
        "religion",
        "culture",
        "rites_various",
        "rites_wrathful",
        "rites_summoning",
        "rites_merciful",
    }


def test_plot_catalog_ids_are_unique() -> None:
    ids = [entry["id"] for entry in aigod_plots.PLOT_TYPES]
    assert len(ids) == len(set(ids))


def test_plot_catalog_names_the_world_laws_it_reads() -> None:
    named = {key for entry in aigod_plots.PLOT_TYPES for key in entry.get("world_laws", [])}
    assert named == set(aigod_plots.WORLD_LAW_IDS)


def test_progress_needed_only_names_catalog_ids() -> None:
    known = {entry["id"] for entry in aigod_plots.PLOT_TYPES}
    assert set(aigod_plots.PROGRESS_NEEDED) <= known


def test_a_plot_type_override_replaces_the_catalog() -> None:
    """A test can shrink the catalog without editing this module."""
    world = make_world(seed=1)
    world.ext[aigod_plots.EXT_KEY] = {
        "plots": [],
        "next_plot_id": 1,
        "plot_types": [{"id": "only_plot", "group": "plots_others", "roles": ["king"]}],
    }
    assert aigod_plots.aigod_plot_types_list(world, {}) == {
        "plot_types": [{"id": "only_plot", "group": "plots_others"}]
    }


# The g07 live check runs without the game, against a scripted bridge.


def _live_check_module() -> Any:
    """Import the live check module by path, as `test_smoke` does for f04."""
    import importlib
    import sys
    from pathlib import Path

    hub_dir = str(Path(__file__).resolve().parents[1])
    if hub_dir not in sys.path:
        sys.path.insert(0, hub_dir)
    return importlib.import_module("livecheck.checks.g07_plots")


class _ScriptedBridge:
    """A bridge that answers a fixed sequence of calls, then fails loudly."""

    def __init__(self, *calls: tuple[str, dict[str, Any] | Exception]) -> None:
        self.pending = list(calls)
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        assert self.pending, f"Unexpected call: {name}({args})"
        expected_name, response = self.pending.pop(0)
        assert name == expected_name, f"Expected {expected_name}, got {name}"
        self.calls.append((name, args))
        if isinstance(response, Exception):
            raise response
        return response


def _asker(*answers: bool) -> Any:
    """An `ask` that returns the given answers in order."""
    replies = list(answers)

    def ask(_question: str) -> bool:
        assert replies, "ask() was called more times than the test expected"
        return replies.pop(0)

    return ask


def _types_result() -> dict[str, Any]:
    return {
        "plot_types": [
            {"id": "rebellion", "group": "diplomacy"},
            {"id": "summon_meteor_rain", "group": "rites_wrathful"},
        ]
    }


def _bridge_error(code: str, message: str, **detail: Any) -> Exception:
    """A HubError-shaped exception the check reads the way it reads the real one."""
    error = RuntimeError(message)
    error.code = code  # type: ignore[attr-defined]
    error.detail = {"bridge_code": code, **detail}  # type: ignore[attr-defined]
    return error


_START = ("aigod_plot_start", {"plot_id": 9})
_LIST_AFTER_START = (
    "aigod_plots_list",
    {
        "plots": [
            {
                "id": 9,
                "type_id": "summon_meteor_rain",
                "author_actor_id": 12,
                "state": "active",
                "progress": 0.0,
            }
        ],
        "has_more": False,
    },
)
_CANCEL = ("aigod_plot_cancel", {"cancelled": True})


def _one_plot(author_actor_id: int) -> dict[str, Any]:
    """A listing with one active plot, authored by the given actor."""
    return {
        "plots": [
            {
                "id": 5,
                "type_id": "new_war",
                "author_actor_id": author_actor_id,
                "state": "active",
                "progress": 0.25,
            }
        ],
        "has_more": False,
    }


async def test_live_check_covers_every_command_and_cancels(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AIGOD_PLOT_AUTHOR_ID", "12")
    module = _live_check_module()
    bridge = _ScriptedBridge(
        ("aigod_plot_types_list", _types_result()),
        ("aigod_plots_list", _one_plot(12)),
        # A missing plot id is BAD_ARGS.
        ("aigod_plot_cancel", _bridge_error("BAD_ARGS", "plot 999999 not found")),
        # A typo type is UNKNOWN_ASSET with a suggestion.
        (
            "aigod_plot_start",
            _bridge_error(
                "UNKNOWN_ASSET",
                "unknown plot type 'summon_meteor_ran'",
                did_you_mean=["summon_meteor_rain"],
            ),
        ),
        # The chosen author already leads plot 5, so the check frees it first.
        ("aigod_plots_list", _one_plot(12)),
        _CANCEL,
        _START,
        _LIST_AFTER_START,
        _CANCEL,
        # The second cancel is refused.
        (
            "aigod_plot_cancel",
            _bridge_error("GAME_REJECTED", "plot 9 is not active (state cancelled)"),
        ),
        (
            "aigod_plots_list",
            {
                "plots": [
                    {
                        "id": 9,
                        "type_id": "summon_meteor_rain",
                        "author_actor_id": 12,
                        "state": "cancelled",
                        "progress": 1.0,
                    }
                ],
                "has_more": False,
            },
        ),
    )

    steps = await module.run(bridge, _asker(True, True))

    assert bridge.pending == []
    names = [name for name, _ in bridge.calls]
    assert names == [
        "aigod_plot_types_list",
        "aigod_plots_list",
        "aigod_plot_cancel",
        "aigod_plot_start",
        "aigod_plots_list",
        "aigod_plot_cancel",
        "aigod_plot_start",
        "aigod_plots_list",
        "aigod_plot_cancel",
        "aigod_plot_cancel",
        "aigod_plots_list",
    ]
    assert ("Freed a plot's author", True, "cancelled plot 5 of actor 12") in steps
    assert all(passed for _, passed, _ in steps), steps


async def test_live_check_cancels_when_the_list_after_the_start_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The cancel runs in a finally: a failed read still cleans the world up."""
    monkeypatch.setenv("AIGOD_PLOT_AUTHOR_ID", "12")
    module = _live_check_module()
    bridge = _ScriptedBridge(
        ("aigod_plot_types_list", _types_result()),
        ("aigod_plots_list", {"plots": [], "has_more": False}),
        ("aigod_plot_cancel", _bridge_error("BAD_ARGS", "plot 999999 not found")),
        (
            "aigod_plot_start",
            _bridge_error("UNKNOWN_ASSET", "unknown plot type", did_you_mean=[]),
        ),
        # The author step reads the plots; this world holds none to free.
        ("aigod_plots_list", {"plots": [], "has_more": False}),
        _START,
        ("aigod_plots_list", _bridge_error("GAME_REJECTED", "no world loaded")),
        _CANCEL,
        # The check stops before the second cancel and the final list.
    )

    steps = await module.run(bridge, _asker(True, True))

    assert bridge.pending == []
    names = [name for name, _ in bridge.calls]
    # The failing read is reported, and the cancel still ran after it.
    assert "aigod_plots_list after start" in [step for step, _, _ in steps]
    assert names[-2:] == ["aigod_plots_list", "aigod_plot_cancel"]
    cancel_steps = [step for step in steps if step[0] == "aigod_plot_cancel"]
    assert cancel_steps and cancel_steps[0][1] is True


async def test_live_check_cancels_even_when_the_human_says_no(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The plot is cancelled whatever the visual answer is, so the world is clean."""
    monkeypatch.setenv("AIGOD_PLOT_AUTHOR_ID", "12")
    module = _live_check_module()
    bridge = _ScriptedBridge(
        ("aigod_plot_types_list", _types_result()),
        ("aigod_plots_list", {"plots": [], "has_more": False}),
        ("aigod_plot_cancel", _bridge_error("BAD_ARGS", "plot 999999 not found")),
        (
            "aigod_plot_start",
            _bridge_error(
                "UNKNOWN_ASSET", "unknown plot type", did_you_mean=["summon_meteor_rain"]
            ),
        ),
        ("aigod_plots_list", {"plots": [], "has_more": False}),
        _START,
        _LIST_AFTER_START,
        _CANCEL,
        ("aigod_plot_cancel", _bridge_error("GAME_REJECTED", "plot 9 is not active")),
        ("aigod_plots_list", {"plots": [], "has_more": False}),
    )

    steps = await module.run(bridge, _asker(True, False))

    assert bridge.pending == []
    assert ("aigod_plot_cancel", True, "plot_id=9") in steps
    assert any(step == "Visible in the plots window" for step, _, _ in steps)
    failed = [step for step, passed, _ in steps if not passed]
    assert failed == ["Visible in the plots window"]


async def test_live_check_frees_the_author_of_an_existing_plot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An author cannot start a second plot, so an existing one is cancelled first."""
    monkeypatch.delenv("AIGOD_PLOT_AUTHOR_ID", raising=False)
    module = _live_check_module()
    one_plot = {
        "plots": [
            {
                "id": 5,
                "type_id": "new_war",
                "author_actor_id": 12,
                "state": "active",
                "progress": 0.25,
            }
        ],
        "has_more": False,
    }
    bridge = _ScriptedBridge(
        ("aigod_plot_types_list", _types_result()),
        # Step 2 lists the world.
        ("aigod_plots_list", one_plot),
        ("aigod_plot_cancel", _bridge_error("BAD_ARGS", "plot 999999 not found")),
        ("aigod_plot_start", _bridge_error("UNKNOWN_ASSET", "unknown plot type", did_you_mean=[])),
        # The author search lists the world again and finds the plot to free.
        ("aigod_plots_list", one_plot),
        ("aigod_plot_cancel", {"cancelled": True}),
        _START,
        _LIST_AFTER_START,
        _CANCEL,
        ("aigod_plot_cancel", _bridge_error("GAME_REJECTED", "plot 9 is not active")),
        ("aigod_plots_list", {"plots": [], "has_more": False}),
    )

    steps = await module.run(bridge, _asker(True, True))

    assert bridge.pending == []
    assert ("Freed a plot's author", True, "cancelled plot 5 of actor 12") in steps


async def test_live_check_stops_when_the_catalog_is_broken() -> None:
    module = _live_check_module()
    bridge = _ScriptedBridge(("aigod_plot_types_list", {"plot_types": []}))

    steps = await module.run(bridge, _asker())

    assert steps[0][0] == "aigod_plot_types_list"
    assert steps[0][1] is False


async def test_live_check_reports_a_start_refusal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A refusal names its reason, and the check stops without a cancel call."""
    monkeypatch.setenv("AIGOD_PLOT_AUTHOR_ID", "12")
    module = _live_check_module()
    refusal = _bridge_error(
        "GAME_REJECTED", "plot could not start: the plot force conditions are not met"
    )
    bridge = _ScriptedBridge(
        ("aigod_plot_types_list", _types_result()),
        ("aigod_plots_list", {"plots": [], "has_more": False}),
        ("aigod_plot_cancel", _bridge_error("BAD_ARGS", "plot 999999 not found")),
        ("aigod_plot_start", _bridge_error("UNKNOWN_ASSET", "unknown plot type", did_you_mean=[])),
        ("aigod_plots_list", {"plots": [], "has_more": False}),
        ("aigod_plot_start", refusal),
    )

    steps = await module.run(bridge, _asker(True))

    assert bridge.pending == []
    last_step = steps[-1]
    assert last_step[1] is False
    assert "GAME_REJECTED" in last_step[2]
    assert "could not start" in last_step[2]
    # Nothing was started, so nothing needed cancelling: the only cancel calls
    # are the missing-plot probe above.
    cancels = [args for name, args in bridge.calls if name == "aigod_plot_cancel"]
    assert cancels == [{"plot_id": module.MISSING_PLOT_ID}]


def test_live_check_declares_its_identity() -> None:
    module = _live_check_module()
    assert module.WP_ID == "g07"
    assert module.TITLE == "Plots"
