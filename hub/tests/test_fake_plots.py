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
# `summon_meteor_rain` wants level 13 and a king or city leader.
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


def raise_level(world: FakeWorld, actor_id: int, level: int = 13) -> Any:
    """Give one fixture actor the level a rite needs, and return it."""
    actor = world.actor(actor_id)
    assert actor is not None
    actor.level = level
    return actor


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
    status, body = await post(app, "aigod_plot_types_list")
    ids = [entry["id"] for entry in body["result"]["plot_types"]]
    assert ids == sorted(ids)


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


async def test_plots_list_shows_a_started_plot(app: Starlette, fake_world: FakeWorld) -> None:
    raise_level(fake_world, LEADER_ID)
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


async def test_plots_list_paginates(app: Starlette, fake_world: FakeWorld) -> None:
    raise_level(fake_world, KING_ID)
    raise_level(fake_world, LEADER_ID)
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


async def test_plot_start_validates_contract(app: Starlette, fake_world: FakeWorld) -> None:
    raise_level(fake_world, LEADER_ID)
    status, body = await post(
        app, "aigod_plot_start", {"author_actor_id": LEADER_ID, "type_id": METEOR}
    )
    assert status == 200
    result = PlotStartResult.model_validate(body["result"])
    assert result.plot_id >= 1


async def test_plot_start_ids_are_unique_per_world(app: Starlette, fake_world: FakeWorld) -> None:
    raise_level(fake_world, KING_ID)
    raise_level(fake_world, LEADER_ID)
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
    actor = raise_level(fake_world, LEADER_ID)
    actor.alive = False
    status, body = await post(
        app, "aigod_plot_start", {"author_actor_id": LEADER_ID, "type_id": METEOR}
    )
    assert status == 422
    assert body["error"]["code"] == "GAME_REJECTED"
    assert f"actor {LEADER_ID} is dead" == body["error"]["message"]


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


async def test_plot_start_refuses_when_the_role_does_not_fit(
    app: Starlette, fake_world: FakeWorld
) -> None:
    """`new_war` is king-only; a city leader cannot start it."""
    actor = raise_level(fake_world, LEADER_ID)
    assert not actor.is_king
    status, body = await post(
        app, "aigod_plot_start", {"author_actor_id": LEADER_ID, "type_id": "new_war"}
    )
    assert status == 422
    assert body["error"]["code"] == "GAME_REJECTED"
    assert body["error"]["message"].startswith("plot could not start")
    assert "role" in body["error"]["message"]


async def test_plot_start_refuses_a_level_below_the_minimum(
    app: Starlette, fake_world: FakeWorld
) -> None:
    actor = fake_world.actor(LEADER_ID)
    assert actor is not None
    actor.level = 3
    status, body = await post(
        app, "aigod_plot_start", {"author_actor_id": LEADER_ID, "type_id": METEOR}
    )
    assert status == 422
    assert "below 13" in body["error"]["message"]


async def test_plot_start_refuses_a_wild_actor(app: Starlette, fake_world: FakeWorld) -> None:
    wild = fake_world.add_actor("wolf", 20, 20)
    wild.level = 13
    status, body = await post(
        app, "aigod_plot_start", {"author_actor_id": wild.id, "type_id": METEOR}
    )
    assert status == 422
    assert "has no kingdom" in body["error"]["message"]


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


async def test_plot_cancel_validates_contract(app: Starlette, fake_world: FakeWorld) -> None:
    raise_level(fake_world, LEADER_ID)
    _, started = await post(
        app, "aigod_plot_start", {"author_actor_id": LEADER_ID, "type_id": METEOR}
    )
    plot_id = started["result"]["plot_id"]
    status, body = await post(app, "aigod_plot_cancel", {"plot_id": plot_id})
    assert status == 200
    result = PlotCancelResult.model_validate(body["result"])
    assert result.cancelled is True


async def test_plot_cancel_marks_the_plot_cancelled(app: Starlette, fake_world: FakeWorld) -> None:
    raise_level(fake_world, LEADER_ID)
    _, started = await post(
        app, "aigod_plot_start", {"author_actor_id": LEADER_ID, "type_id": METEOR}
    )
    plot_id = started["result"]["plot_id"]
    await post(app, "aigod_plot_cancel", {"plot_id": plot_id})

    _, body = await post(app, "aigod_plots_list")
    entry = next(plot for plot in body["result"]["plots"] if plot["id"] == plot_id)
    assert entry["state"] == "cancelled"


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


async def test_plot_cancel_twice_is_refused(app: Starlette, fake_world: FakeWorld) -> None:
    raise_level(fake_world, LEADER_ID)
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


async def test_plots_survive_a_save_and_load(app: Starlette, fake_world: FakeWorld) -> None:
    raise_level(fake_world, LEADER_ID)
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


async def test_generate_leaves_no_plots(app: Starlette, fake_world: FakeWorld) -> None:
    """A new world has no actors and a fresh plot manager, so no plots survive."""
    raise_level(fake_world, LEADER_ID)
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


async def test_live_check_covers_every_command_and_cancels(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AIGOD_PLOT_AUTHOR_ID", "12")
    module = _live_check_module()
    bridge = _ScriptedBridge(
        ("aigod_plot_types_list", _types_result()),
        (
            "aigod_plots_list",
            {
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
            },
        ),
        ("aigod_plot_start", {"plot_id": 9}),
        (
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
        ),
        ("aigod_plot_cancel", {"cancelled": True}),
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
        "aigod_plot_start",
        "aigod_plots_list",
        "aigod_plot_cancel",
        "aigod_plots_list",
    ]
    assert all(passed for _, passed, _ in steps), steps


async def test_live_check_cancels_even_when_the_human_says_no(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The plot is cancelled whatever the visual answer is, so the world is clean."""
    monkeypatch.setenv("AIGOD_PLOT_AUTHOR_ID", "12")
    module = _live_check_module()
    bridge = _ScriptedBridge(
        ("aigod_plot_types_list", _types_result()),
        ("aigod_plots_list", {"plots": [], "has_more": False}),
        ("aigod_plot_start", {"plot_id": 9}),
        (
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
        ),
        ("aigod_plot_cancel", {"cancelled": True}),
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

    steps = await module.run(bridge, _asker(True, False))

    assert bridge.pending == []
    assert ("aigod_plot_cancel", True, "plot_id=9") in steps
    assert any(step == "Visible in the plots window" for step, _, _ in steps)
    failed = [step for step, passed, _ in steps if not passed]
    assert failed == ["Visible in the plots window"]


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
    refusal = RuntimeError("plot could not start: the plot conditions are not met")
    refusal.detail = {"bridge_code": "GAME_REJECTED"}  # type: ignore[attr-defined]
    bridge = _ScriptedBridge(
        ("aigod_plot_types_list", _types_result()),
        ("aigod_plots_list", {"plots": [], "has_more": False}),
        ("aigod_plot_start", refusal),
    )

    steps = await module.run(bridge, _asker(True))

    assert bridge.pending == []
    last_step = steps[-1]
    assert last_step[1] is False
    assert "GAME_REJECTED" in last_step[2]
    assert "could not start" in last_step[2]


def test_live_check_declares_its_identity() -> None:
    module = _live_check_module()
    assert module.WP_ID == "g07"
    assert module.TITLE == "Plots"
