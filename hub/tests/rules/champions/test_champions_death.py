"""Champion death, the ten-year cooldown, `champions()` and restart (E3 r06)."""

from __future__ import annotations

import asyncio

import pytest
from champions_support import (
    ALLY_ACTOR,
    IGNIS_ACTOR,
    bad,
    bad_direct,
    call,
    champion_row,
    direct,
    episode_of,
    events_of,
    kill,
    make_hub,
    manager,
    order_records,
    stored,
    use_fake_time,
)

from aigod.contracts.errors import HubErrorCode
from aigod.core.episode import Episode


async def happen(hub, type: str = "favorite_dead", **fields):
    """Publish an event and hand it to the rules engine, as `run` would."""
    event = await hub.container.get("event_bus").publish_hub(type, text=type, **fields)
    await hub.container.get("rules_engine").dispatch_event(event)
    return event


async def name_ignis_champion(hub) -> None:
    await direct(hub, "ignis", "name_champion", {"actor_id": IGNIS_ACTOR, "title": "the Bold"})


# --- death by event -------------------------------------------------------------------------


async def test_a_favorite_death_marks_the_champion_fallen_once(hub) -> None:
    await name_ignis_champion(hub)

    event = await happen(hub, "favorite_dead", actor_ids=[IGNIS_ACTOR], year=7)

    (fell,) = events_of(hub, "champion_fell")
    assert fell["source"] == "rules"
    assert fell["caused_by"] == "ignis"
    assert fell["year"] == 7
    assert fell["actor_ids"] == [IGNIS_ACTOR]
    assert fell["text"] == "ignis's champion Cael, the Bold fell"
    assert fell["params"] == {
        "god_id": "ignis",
        "actor_id": IGNIS_ACTOR,
        "name": "Cael, the Bold",
        "year": 7,
        "event_seq": event.seq,
    }
    record = stored(hub)["champions"]["gods"]["ignis"]
    assert (record["state"], record["fell_year"]) == ("fallen", 7)
    assert stored(hub)["champions"]["history"] == [
        {
            "god_id": "ignis",
            "actor_id": IGNIS_ACTOR,
            "name": "Cael, the Bold",
            "title": "the Bold",
            "named_year": 1,
            "fell_year": 7,
        }
    ]

    # A second death event for the same champion publishes nothing new.
    await happen(hub, "favorite_killed", actor_ids=[IGNIS_ACTOR], year=8)
    assert len(events_of(hub, "champion_fell")) == 1


async def test_another_units_death_or_another_event_changes_nothing(hub) -> None:
    await name_ignis_champion(hub)

    await happen(hub, "favorite_dead", actor_ids=[ALLY_ACTOR], year=7)
    await happen(hub, "king_killed", actor_ids=[IGNIS_ACTOR], year=7)

    assert events_of(hub, "champion_fell") == []
    assert stored(hub)["champions"]["gods"]["ignis"]["state"] == "alive"


# --- death by the year tick -----------------------------------------------------------------


async def test_the_year_tick_marks_a_dead_champion_fallen_once(hub, fake_world) -> None:
    await name_ignis_champion(hub)
    kill(fake_world, IGNIS_ACTOR)
    engine = hub.container.get("rules_engine")

    await engine.dispatch_year(9)

    (fell,) = events_of(hub, "champion_fell")
    assert fell["params"] == {
        "god_id": "ignis",
        "actor_id": IGNIS_ACTOR,
        "name": "Cael, the Bold",
        "year": 9,
    }
    assert stored(hub)["champions"]["gods"]["ignis"]["fell_year"] == 9

    await engine.dispatch_year(10)
    assert len(events_of(hub, "champion_fell")) == 1


async def test_the_year_tick_cancels_the_order_task_of_the_dead_champion(hub, fake_world) -> None:
    await name_ignis_champion(hub)
    use_fake_time(hub, blocked=True)
    await call(hub, "ignis", "command_champion", {"action": "go_to", "x": 60, "y": 60})
    task = manager(hub).order_tasks["ignis"]

    kill(fake_world, IGNIS_ACTOR)
    await hub.container.get("rules_engine").dispatch_year(4)
    await asyncio.gather(task, return_exceptions=True)

    assert task.cancelled()
    assert manager(hub).order_tasks == {}
    assert len(events_of(hub, "champion_fell")) == 1


# --- the cooldown ---------------------------------------------------------------------------


async def test_a_fallen_god_may_name_a_new_champion_ten_years_later(hub, fake_world) -> None:
    await name_ignis_champion(hub)
    kill(fake_world, IGNIS_ACTOR)
    await hub.container.get("rules_engine").dispatch_year(5)

    fake_world.year = 14
    error = await bad_direct(
        hub,
        "ignis",
        "name_champion",
        {"actor_id": ALLY_ACTOR, "title": "the Second"},
        code=HubErrorCode.GAME_REJECTED,
    )
    assert error.detail == {"allowed_year": 15}
    assert "from year 15" in error.message

    fake_world.year = 15
    data = await direct(
        hub, "ignis", "name_champion", {"actor_id": ALLY_ACTOR, "title": "the Second"}
    )
    assert data["name"] == "Gala, the Second"
    assert champion_row(await call(hub, "ignis", "champions"), "ignis")["state"] == "alive"


async def test_a_fall_in_an_unknown_year_never_unlocks(hub, fake_world) -> None:
    await name_ignis_champion(hub)
    kill(fake_world, IGNIS_ACTOR)
    await hub.container.get("rules_engine").dispatch_year(0)
    assert stored(hub)["champions"]["gods"]["ignis"]["fell_year"] == 0

    fake_world.year = 60
    error = await bad_direct(
        hub,
        "ignis",
        "name_champion",
        {"actor_id": ALLY_ACTOR, "title": "the Second"},
        code=HubErrorCode.GAME_REJECTED,
    )
    assert error.detail == {"allowed_year": None}
    assert "unknown year" in error.message


# --- listing --------------------------------------------------------------------------------


async def test_champions_lists_every_god_and_the_falls(hub, fake_world) -> None:
    page = await call(hub, "watcher", "champions")
    assert [row["god_id"] for row in page["champions"]] == ["ignis", "nix", "watcher"]
    assert {row["state"] for row in page["champions"]} == {"none"}
    assert page["total"] == 3
    assert page["history"] == []

    await name_ignis_champion(hub)
    row = champion_row(await call(hub, "watcher", "champions"), "ignis")
    assert row == {
        "god_id": "ignis",
        "state": "alive",
        "actor_id": IGNIS_ACTOR,
        "name": "Cael, the Bold",
        "title": "the Bold",
        "named_year": 1,
        "fell_year": None,
        "renames_at": None,
    }

    kill(fake_world, IGNIS_ACTOR)
    await hub.container.get("rules_engine").dispatch_year(4)
    page = await call(hub, "watcher", "champions")
    row = champion_row(page, "ignis")
    assert (row["state"], row["fell_year"], row["renames_at"]) == ("fallen", 4, 14)
    assert page["history"] == [
        {
            "god_id": "ignis",
            "actor_id": IGNIS_ACTOR,
            "name": "Cael, the Bold",
            "title": "the Bold",
            "named_year": 1,
            "fell_year": 4,
        }
    ]


async def test_champions_reports_a_human_champion(hub) -> None:
    await direct(hub, "human", "name_champion", {"actor_id": ALLY_ACTOR, "title": "the Mortal"})

    page = await call(hub, "watcher", "champions")
    assert [row["god_id"] for row in page["champions"]] == ["ignis", "nix", "watcher", "human"]
    assert champion_row(page, "human")["name"] == "Gala, the Mortal"


# --- restart --------------------------------------------------------------------------------


@pytest.fixture
def restartable(tmp_path, monkeypatch, bridge, config_dir):
    """A builder for another hub on the same episode folder."""

    def build(hub):
        episode = Episode.open(episode_of(hub).path)
        return make_hub(tmp_path, monkeypatch, bridge, config_dir / "balance.toml", episode=episode)

    return build


async def test_a_restart_keeps_a_living_champion(hub, restartable, fake_world) -> None:
    await name_ignis_champion(hub)

    restarted = restartable(hub)

    assert restarted is not hub
    row = champion_row(await call(restarted, "ignis", "champions"), "ignis")
    assert (row["state"], row["actor_id"], row["name"], row["named_year"]) == (
        "alive",
        IGNIS_ACTOR,
        "Cael, the Bold",
        1,
    )
    # One champion per god still holds after the reload.
    await bad_direct(
        restarted,
        "ignis",
        "name_champion",
        {"actor_id": ALLY_ACTOR, "title": "the Second"},
        code=HubErrorCode.GAME_REJECTED,
    )


async def test_a_restart_keeps_the_cooldown_of_a_fallen_champion(
    hub, restartable, fake_world
) -> None:
    await name_ignis_champion(hub)
    kill(fake_world, IGNIS_ACTOR)
    await hub.container.get("rules_engine").dispatch_year(5)

    restarted = restartable(hub)

    row = champion_row(await call(restarted, "ignis", "champions"), "ignis")
    assert (row["state"], row["fell_year"], row["renames_at"]) == ("fallen", 5, 15)
    fake_world.year = 14
    await bad_direct(
        restarted,
        "ignis",
        "name_champion",
        {"actor_id": ALLY_ACTOR, "title": "the Second"},
        code=HubErrorCode.GAME_REJECTED,
    )
    fake_world.year = 15
    data = await direct(
        restarted, "ignis", "name_champion", {"actor_id": ALLY_ACTOR, "title": "the Second"}
    )
    assert data["actor_id"] == ALLY_ACTOR


async def test_a_fallen_champion_cannot_be_commanded_after_a_restart(
    hub, restartable, fake_world
) -> None:
    await name_ignis_champion(hub)
    kill(fake_world, IGNIS_ACTOR)
    await hub.container.get("rules_engine").dispatch_year(5)

    restarted = restartable(hub)

    await bad(
        restarted,
        "ignis",
        "command_champion",
        {"action": "go_to", "x": 60, "y": 60},
        code=HubErrorCode.NOT_FOUND,
    )
    assert order_records(fake_world) == []
