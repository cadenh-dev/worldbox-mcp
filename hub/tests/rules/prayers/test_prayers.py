"""Prayer creation, expiry, patron renown and the listing (E3 r03)."""

from __future__ import annotations

import logging
from typing import Any

import pytest
from prayers_support import (
    StubStats,
    call,
    episode_of,
    events_of,
    kingdom_row,
    make_hub,
    mana_rows,
    manager_of,
    prayers_state,
    stats_port,
    stored,
    year_tick,
)

from aigod.contracts.common import Role
from aigod.contracts.rules import PrayerNeed


@pytest.fixture
def hub(tmp_path, monkeypatch, bridge, config_dir):
    """A hub app with the fake bridge, real mana and the rules services."""
    return make_hub(tmp_path, monkeypatch, bridge, config_dir / "balance.toml")


def starving(kingdom_id: int = 1, **kwargs: Any) -> StubStats:
    """A stats stub where one kingdom is at the start of a famine (severity 1)."""
    row = kingdom_row(kingdom_id, starving=kwargs.pop("starving", 10), **kwargs)
    return StubStats(kingdoms=[kingdom_id], rows={kingdom_id: row})


async def listing(hub, god: str = "ignis", **args: Any) -> dict[str, Any]:
    return await call(hub, god, "prayers", args or None)


def views(page: dict[str, Any]) -> list[dict[str, Any]]:
    return page["prayers"]


# --- registration ---------------------------------------------------------------------------


async def test_the_prayer_tools_are_registered_in_the_rules_group(hub) -> None:
    registry = hub.container.get("tool_registry")
    listing_spec = registry.get("prayers")
    assert listing_spec.group == "rules"
    assert listing_spec.acting is False
    assert listing_spec.price_key is None
    assert listing_spec.roles == frozenset(Role)
    answer_spec = registry.get("answer_prayer")
    assert answer_spec.group == "rules"
    assert answer_spec.acting is False  # the inner action takes the turn and is logged
    assert answer_spec.price_key is None  # the pipeline charges nothing for the call


# --- creation --------------------------------------------------------------------------------


async def test_kingdoms_only_pray_on_years_divisible_by_five(hub) -> None:
    stats_port(hub, starving())
    await year_tick(hub, 4)
    assert events_of(hub, "prayer") == []
    assert prayers_state(hub) == {}

    await year_tick(hub, 5)
    assert len(events_of(hub, "prayer")) == 1
    await year_tick(hub, 6)
    assert len(events_of(hub, "prayer")) == 1


async def test_a_prayer_names_the_kingdom_its_need_and_its_patron(hub) -> None:
    stats_port(hub, starving())
    await year_tick(hub, 5)

    (event,) = events_of(hub, "prayer")
    assert event["source"] == "rules"
    assert event["importance"] == 30  # config/importance.toml
    assert event["kingdom_ids"] == [1]
    assert event["text"] == "Aletalda starves; its people pray for food."
    assert event["params"] == {
        "prayer_id": "pr000001",
        "kingdom_id": 1,
        "need": "famine",
        "severity": 1,
        "patron_god_id": "ignis",
    }

    item = prayers_state(hub)["items"]["pr000001"]
    assert item["answered_year"] is None
    assert item["prayer"] == {
        "prayer_id": "pr000001",
        "kingdom_id": 1,
        "city_id": None,
        "need": "famine",
        "severity": 1,
        "text": "Aletalda starves; its people pray for food.",
        "patron_god_id": "ignis",
        "created_year": 5,
        "expires_year": 15,
        "state": "open",
        "answered_by": None,
    }
    assert prayers_state(hub)["next_id"] == 2
    assert prayers_state(hub)["renown"] == {}


async def test_a_kingdom_without_a_patron_prays_without_one(hub) -> None:
    stats_port(hub, starving(3))
    await year_tick(hub, 5)
    (event,) = events_of(hub, "prayer")
    assert "patron_god_id" not in event["params"]
    assert views(await listing(hub))[0]["patron_god_id"] is None
    assert views(await listing(hub))[0]["text"].startswith("Irondeep")


async def test_the_highest_severity_need_wins(hub) -> None:
    row = kingdom_row(1, starving=10, sick=40)
    stats_port(hub, StubStats(kingdoms=[1], rows={1: row}))
    await year_tick(hub, 5)
    (prayer,) = views(await listing(hub))
    assert (prayer["need"], prayer["severity"]) == ("plague", 5)


async def test_a_kingdom_with_an_open_prayer_does_not_pray_again(hub) -> None:
    stats_port(hub, starving())
    await year_tick(hub, 5)
    await year_tick(hub, 10)
    page = await listing(hub, open_only=False)
    assert page["total"] == 1
    assert len(events_of(hub, "prayer")) == 1


async def test_twenty_open_prayers_at_most(hub) -> None:
    kingdoms = list(range(1, 26))
    rows = {kingdom_id: kingdom_row(kingdom_id, starving=10) for kingdom_id in kingdoms}
    stats_port(hub, StubStats(kingdoms=kingdoms, rows=rows))

    await year_tick(hub, 5)
    page = await listing(hub, limit=50)
    assert page["total"] == 20
    assert [prayer["kingdom_id"] for prayer in views(page)] == [
        kingdom_id for kingdom_id in range(20, 0, -1)
    ]
    # The worst need first: all are severity 1, so the lower kingdom ids come first.
    assert sorted(prayer["kingdom_id"] for prayer in views(page)) == list(range(1, 21))

    await year_tick(hub, 10)
    assert (await listing(hub, limit=50))["total"] == 20


async def test_war_and_monster_deaths_use_the_last_five_years(hub) -> None:
    rows = {2: kingdom_row(2), 3: kingdom_row(3)}
    series = {
        (2, "deaths_weapon"): [(1, 2), (2, 2), (3, 2), (4, 2), (5, 2)],
        (3, "deaths_eaten"): [(1, 2), (2, 2), (3, 2), (4, 2), (5, 1)],
    }
    stats_port(hub, StubStats(kingdoms=[2, 3], rows=rows, series_rows=series))
    await year_tick(hub, 5)
    by_kingdom = {prayer["kingdom_id"]: prayer for prayer in views(await listing(hub))}
    assert (by_kingdom[2]["need"], by_kingdom[2]["severity"]) == ("war", 1)  # 10 / 100
    assert (by_kingdom[3]["need"], by_kingdom[3]["severity"]) == ("monsters", 1)  # 9 / 100


async def test_a_disaster_naming_the_kingdom_makes_it_pray(hub) -> None:
    bus = hub.container.get("event_bus")
    engine = hub.container.get("rules_engine")
    stats_port(hub, StubStats(kingdoms=[3], rows={3: kingdom_row(3)}))
    await year_tick(hub, 5)
    assert events_of(hub, "prayer") == []

    event = await bus.publish_hub(
        "worldlog_disaster_meteorite", text="A meteorite hit Irondeep", kingdom_ids=[3], year=8
    )
    await engine.dispatch_event(event)
    await year_tick(hub, 10)

    (prayer,) = views(await listing(hub))
    assert (prayer["kingdom_id"], prayer["need"], prayer["severity"]) == (3, "disaster", 2)


async def test_a_god_action_tagged_disaster_counts_too(hub) -> None:
    bus = hub.container.get("event_bus")
    engine = hub.container.get("rules_engine")
    stats_port(hub, StubStats(kingdoms=[4], rows={4: kingdom_row(4)}))
    event = await bus.publish_hub(
        "god_action", text="A flood", kingdom_ids=[4], params={"category": "disaster"}, year=8
    )
    await engine.dispatch_event(event)
    await year_tick(hub, 10)

    (prayer,) = views(await listing(hub))
    assert (prayer["kingdom_id"], prayer["need"]) == (4, "disaster")


async def test_a_disaster_older_than_five_years_is_forgotten(hub) -> None:
    bus = hub.container.get("event_bus")
    engine = hub.container.get("rules_engine")
    stats_port(hub, StubStats(kingdoms=[3], rows={3: kingdom_row(3)}))
    event = await bus.publish_hub(
        "worldlog_disaster_bandits", text="Bandits", kingdom_ids=[3], year=8
    )
    await engine.dispatch_event(event)
    await year_tick(hub, 10)
    assert len(views(await listing(hub))) == 1

    await year_tick(hub, 20)
    page = await listing(hub, open_only=False)
    assert [prayer["state"] for prayer in views(page)] == ["expired"]


# --- expiry ------------------------------------------------------------------------------------


async def test_an_expired_prayer_lets_the_kingdom_pray_again(hub) -> None:
    stats_port(hub, starving())
    await year_tick(hub, 5)
    await year_tick(hub, 15)

    page = await listing(hub, open_only=False)
    states = {prayer["prayer_id"]: prayer["state"] for prayer in views(page)}
    assert states == {"pr000001": "expired", "pr000002": "open"}
    assert views(await listing(hub))[0]["prayer_id"] == "pr000002"


async def test_expiry_after_ten_years_lowers_the_patron_renown(hub) -> None:
    stats_port(hub, starving())
    await year_tick(hub, 5)
    manager = manager_of(hub)
    manager._renown["ignis"] = 2  # a previous answer; the +1 itself is tested with the tool

    await year_tick(hub, 15)
    assert manager_of(hub).renown() == {"ignis": 1}
    assert prayers_state(hub)["renown"] == {"ignis": 1}
    assert mana_rows(hub) == []  # expiry pays nothing


async def test_expiry_never_lowers_renown_below_zero(hub) -> None:
    stats_port(hub, starving())
    await year_tick(hub, 5)
    await year_tick(hub, 15)
    assert manager_of(hub).renown() == {"ignis": 0}
    assert [prayer["state"] for prayer in views(await listing(hub, open_only=False))] == [
        "open",
        "expired",
    ]


# --- listing -----------------------------------------------------------------------------------


async def test_prayers_lists_newest_first_with_paging_and_renown(hub) -> None:
    rows = {1: kingdom_row(1, starving=10), 2: kingdom_row(2, sick=40)}
    stats_port(hub, StubStats(kingdoms=[1, 2], rows=rows))
    await year_tick(hub, 5)
    manager_of(hub)._renown["ignis"] = 1

    page = await call(hub, "ignis", "prayers", {"limit": 1})
    assert page["total"] == 2
    assert page["has_more"] is True
    assert page["renown"] == {"ignis": 1}
    # The worst need is created first, so the newest prayer of the page is the famine.
    assert [prayer["need"] for prayer in page["prayers"]] == ["famine"]

    second = await call(hub, "ignis", "prayers", {"limit": 1, "offset": 1})
    assert second["has_more"] is False
    assert [prayer["need"] for prayer in second["prayers"]] == ["plague"]


async def test_prayers_shows_only_open_ones_by_default(hub) -> None:
    stats_port(hub, starving())
    await year_tick(hub, 5)
    await year_tick(hub, 15)
    assert len(views(await listing(hub))) == 1
    assert len(views(await listing(hub, open_only=False))) == 2


async def test_an_observer_can_list_prayers(hub) -> None:
    stats_port(hub, starving())
    await year_tick(hub, 5)
    page = await listing(hub, "watcher")
    assert page["total"] == 1
    with pytest.raises(Exception) as raised:
        await call(hub, "watcher", "answer_prayer", {"prayer_id": "pr000001", "tool": "cast"})
    assert getattr(raised.value, "code", None) == "FORBIDDEN_ROLE"


async def test_prayers_and_renown_survive_a_restart(
    hub, tmp_path, monkeypatch, bridge, config_dir
) -> None:
    stats_port(hub, starving())
    await year_tick(hub, 5)
    manager_of(hub)._renown["ignis"] = 3
    await year_tick(hub, 15)  # saves the renown with the expiry

    second = make_hub(
        tmp_path, monkeypatch, bridge, config_dir / "balance.toml", episode=episode_of(hub)
    )
    stats_port(second, StubStats())
    assert second.container.get("prayer_manager").renown() == {"ignis": 2}
    page = await listing(second, open_only=False)
    assert page["total"] == 2
    assert page["renown"] == {"ignis": 2}
    assert stored(second)["prayers"]["next_id"] == 3


# --- without stats -------------------------------------------------------------------------------


async def test_no_stats_reader_means_no_prayers_and_one_warning(hub, caplog) -> None:
    caplog.set_level(logging.WARNING)
    stats_port(hub, None)
    await year_tick(hub, 5)
    await year_tick(hub, 10)
    assert events_of(hub, "prayer") == []
    warnings = [row for row in caplog.records if "no stats reader" in row.getMessage()]
    assert len(warnings) == 1


async def test_an_unreadable_stats_database_creates_no_prayer(hub, caplog) -> None:
    caplog.set_level(logging.DEBUG)

    class Broken:
        def top(self, *args: Any, **kwargs: Any) -> list[dict[str, Any]]:
            from aigod.contracts.errors import HubError, HubErrorCode

            raise HubError(HubErrorCode.INTERNAL, "stats.s3db is missing")

    stats_port(hub, Broken())
    await year_tick(hub, 5)
    assert events_of(hub, "prayer") == []
    assert any("kingdom list unavailable" in row.getMessage() for row in caplog.records)


def test_a_prayer_carries_the_contract_need_names() -> None:
    # Guards the enum values the templates and the events use.
    assert [need.value for need in PrayerNeed] == [
        "famine",
        "plague",
        "war",
        "monsters",
        "disaster",
    ]
