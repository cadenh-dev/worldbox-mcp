"""Fake diplomacy commands match CONTRACTS.md section 2.5 on FakeWorld."""

from __future__ import annotations

from typing import Any

import pytest
from fakes.fake_world import City, FakeWorld, Kingdom, War

from aigod.contracts.bridge import (
    AllianceCreateResult,
    AllianceDissolveResult,
    AllianceJoinResult,
    AlliancesResult,
    RebelResult,
    WarEndResult,
    WarsPage,
    WarStartResult,
)
from aigod.contracts.errors import HubError, HubErrorCode


async def _call(bridge: Any, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    return await bridge.call(name, args or {})


async def _error(bridge: Any, name: str, args: dict[str, Any] | None = None) -> HubError:
    with pytest.raises(HubError) as caught:
        await bridge.call(name, args or {})
    return caught.value


async def test_wars_list_returns_the_fixture_war(bridge: Any) -> None:
    page = WarsPage.model_validate(await _call(bridge, "aigod_wars_list"))
    assert page.has_more is False
    assert len(page.wars) == 1
    war = page.wars[0]
    assert war.id == 1
    assert war.name == "Aletalda-Eldergrove War"
    assert war.type_id == "normal"
    assert war.attackers == [1]
    assert war.defenders == [2]
    assert war.started_year == 1


async def test_wars_list_paginates(bridge: Any, fake_world: FakeWorld) -> None:
    fake_world.wars.append(
        War(id=2, name="Second War", attacker_ids=[1], defender_ids=[3], started_year=2)
    )
    fake_world.wars.append(
        War(id=3, name="Third War", attacker_ids=[1], defender_ids=[4], started_year=3)
    )
    first = WarsPage.model_validate(
        await _call(bridge, "aigod_wars_list", {"limit": 2, "offset": 0})
    )
    second = WarsPage.model_validate(
        await _call(bridge, "aigod_wars_list", {"limit": 2.0, "offset": 2})
    )
    assert [war.id for war in first.wars] == [1, 2]
    assert first.has_more is True
    assert [war.id for war in second.wars] == [3]
    assert second.has_more is False


async def test_war_start_and_end_round_trip(bridge: Any) -> None:
    started = WarStartResult.model_validate(
        await _call(
            bridge,
            "aigod_war_start",
            {"attacker_kingdom_id": 1, "defender_kingdom_id": 3, "type_id": "whisper_of_war"},
        )
    )
    page = WarsPage.model_validate(await _call(bridge, "aigod_wars_list", {"limit": 50}))
    created = next(war for war in page.wars if war.id == started.war_id)
    assert created.type_id == "whisper_of_war"
    assert created.attackers == [1]
    assert created.defenders == [3]

    ended = WarEndResult.model_validate(
        await _call(bridge, "aigod_war_end", {"war_id": started.war_id, "winner": "attackers"})
    )
    assert ended.ended is True
    again = WarsPage.model_validate(await _call(bridge, "aigod_wars_list"))
    assert started.war_id not in [war.id for war in again.wars]
    error = await _error(bridge, "aigod_war_end", {"war_id": started.war_id, "winner": "nobody"})
    assert error.detail["bridge_code"] == "GAME_REJECTED"
    assert error.message == f"war {started.war_id} has already ended"


async def test_war_start_rejects_bad_kingdoms(bridge: Any, fake_world: FakeWorld) -> None:
    same = await _error(
        bridge, "aigod_war_start", {"attacker_kingdom_id": 1, "defender_kingdom_id": 1}
    )
    assert same.message == "kingdoms must be different"

    missing = await _error(
        bridge, "aigod_war_start", {"attacker_kingdom_id": 99, "defender_kingdom_id": 1}
    )
    assert missing.detail["bridge_code"] == "BAD_ARGS"
    assert missing.message == "kingdom 99 not found"

    fighting = await _error(
        bridge, "aigod_war_start", {"attacker_kingdom_id": 2.0, "defender_kingdom_id": 1}
    )
    assert fighting.message == "kingdoms 2 and 1 are already at war"

    fake_world.kingdoms.append(Kingdom(id=8, name="Wolves", wild=True))
    wild = await _error(
        bridge, "aigod_war_start", {"attacker_kingdom_id": 8, "defender_kingdom_id": 1}
    )
    assert wild.message == "kingdom 8 is not civilized"

    fake_world.kingdoms.append(Kingdom(id=9, name="Fallen", alive=False))
    dead = await _error(
        bridge, "aigod_war_start", {"attacker_kingdom_id": 1, "defender_kingdom_id": 9}
    )
    assert dead.message == "kingdom 9 is not alive"


async def test_unknown_war_type_suggests_normal(bridge: Any) -> None:
    error = await _error(
        bridge,
        "aigod_war_start",
        {"attacker_kingdom_id": 1, "defender_kingdom_id": 3, "type_id": "norml"},
    )
    assert error.code == HubErrorCode.BAD_ARGS
    assert error.detail["bridge_code"] == "UNKNOWN_ASSET"
    assert error.message == "unknown war type 'norml'"
    assert error.detail["did_you_mean"][0] == "normal"


async def test_war_end_validates_winner_and_id(bridge: Any) -> None:
    missing = await _error(bridge, "aigod_war_end", {"war_id": 40, "winner": "nobody"})
    assert missing.message == "war 40 not found"
    bad = await _error(bridge, "aigod_war_end", {"war_id": 1, "winner": "peace"})
    assert bad.detail["bridge_code"] == "BAD_ARGS"
    assert "must be one of: attackers, defenders, nobody" in bad.message
    assert "Did you mean:" in bad.message


async def test_alliances_create_join_and_dissolve(bridge: Any, fake_world: FakeWorld) -> None:
    listed = AlliancesResult.model_validate(await _call(bridge, "aigod_alliances_list"))
    assert [(item.id, item.kingdom_ids) for item in listed.alliances] == [(1, [3, 4])]

    created = AllianceCreateResult.model_validate(
        await _call(bridge, "aigod_alliance_create", {"kingdom_ids": [1, 2]})
    )
    fake_world.kingdoms.append(Kingdom(id=6, name="Freehold"))
    joined = AllianceJoinResult.model_validate(
        await _call(
            bridge,
            "aigod_alliance_join",
            {"alliance_id": created.alliance_id, "kingdom_id": 6},
        )
    )
    assert joined.kingdom_ids == [1, 2, 6]
    busy = await _error(
        bridge,
        "aigod_alliance_join",
        {"alliance_id": created.alliance_id, "kingdom_id": 3},
    )
    assert busy.message == "kingdom 3 is already in an alliance"
    after = AlliancesResult.model_validate(await _call(bridge, "aigod_alliances_list"))
    found = next(item for item in after.alliances if item.id == created.alliance_id)
    assert found.kingdom_ids == [1, 2, 6]

    dissolved = AllianceDissolveResult.model_validate(
        await _call(bridge, "aigod_alliance_dissolve", {"alliance_id": created.alliance_id})
    )
    assert dissolved.dissolved is True
    gone = await _error(bridge, "aigod_alliance_dissolve", {"alliance_id": created.alliance_id})
    assert gone.message == f"alliance {created.alliance_id} not found"


async def test_alliance_create_rejects_members_and_shape(bridge: Any) -> None:
    same = await _error(bridge, "aigod_alliance_create", {"kingdom_ids": [3, 3]})
    assert same.message == "kingdoms must be different"
    member = await _error(bridge, "aigod_alliance_create", {"kingdom_ids": [3, 1]})
    assert member.message == "kingdom 3 is already in an alliance"
    short = await _error(bridge, "aigod_alliance_create", {"kingdom_ids": [1]})
    assert short.message == "kingdom_ids: must have at least 2 items"
    missing = await _error(bridge, "aigod_alliance_create", {"kingdom_ids": [1, 99]})
    assert missing.message == "kingdom 99 not found"


async def test_alliance_join_rejects_a_member(bridge: Any) -> None:
    error = await _error(bridge, "aigod_alliance_join", {"alliance_id": 1, "kingdom_id": 4})
    assert error.message == "kingdom 4 is already in alliance 1"
    other = await _error(bridge, "aigod_alliance_join", {"alliance_id": 1, "kingdom_id": 3})
    assert other.message == "kingdom 3 is already in alliance 1"
    absent = await _error(bridge, "aigod_alliance_join", {"alliance_id": 9, "kingdom_id": 1})
    assert absent.message == "alliance 9 not found"


async def test_city_rebel_records_the_plot_and_returns_null(
    bridge: Any, fake_world: FakeWorld
) -> None:
    result = RebelResult.model_validate(await _call(bridge, "aigod_city_rebel", {"city_id": 2.0}))
    assert result.new_kingdom_id is None
    leader_id = fake_world.cities[1].leader_actor_id
    recorded = fake_world.ext["diplomacy"]["rebellions"]
    assert recorded == [{"city_id": 2, "leader_actor_id": leader_id, "kingdom_id": 1}]
    assert fake_world.kingdoms_ever_created == 4


async def test_city_rebel_requires_a_leader_and_a_city(bridge: Any, fake_world: FakeWorld) -> None:
    fake_world.cities.append(
        City(id=20, name="Empty", kingdom_id=1, x=20, y=20, leader_actor_id=None)
    )
    leaderless = await _error(bridge, "aigod_city_rebel", {"city_id": 20})
    assert leaderless.message == "city 20 has no leader"
    missing = await _error(bridge, "aigod_city_rebel", {"city_id": 50})
    assert missing.message == "city 50 not found"


async def test_commands_reject_a_missing_world(bridge: Any, fake_world: FakeWorld) -> None:
    fake_world.world_loaded = False
    for name, args in (
        ("aigod_wars_list", {}),
        ("aigod_war_start", {"attacker_kingdom_id": 1, "defender_kingdom_id": 3}),
        ("aigod_war_end", {"war_id": 1, "winner": "nobody"}),
        ("aigod_alliances_list", {}),
        ("aigod_alliance_create", {"kingdom_ids": [1, 2]}),
        ("aigod_alliance_join", {"alliance_id": 1, "kingdom_id": 1}),
        ("aigod_alliance_dissolve", {"alliance_id": 1}),
        ("aigod_city_rebel", {"city_id": 2}),
    ):
        error = await _error(bridge, name, args)
        assert error.detail["bridge_code"] == "GAME_REJECTED", name
        assert error.message == "no world loaded"


async def test_fractional_id_is_bad_args(bridge: Any) -> None:
    error = await _error(
        bridge, "aigod_war_start", {"attacker_kingdom_id": 1.5, "defender_kingdom_id": 3}
    )
    assert error.message == "attacker_kingdom_id: must be an integer"
