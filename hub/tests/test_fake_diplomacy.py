"""Fake diplomacy commands match CONTRACTS.md section 2.5 on FakeWorld."""

from __future__ import annotations

from importlib import import_module
from pathlib import Path
from types import ModuleType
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


@pytest.mark.parametrize(
    ("winner", "type_args", "type_id"),
    [
        ("attackers", {"type_id": "whisper_of_war"}, "whisper_of_war"),
        ("defenders", {}, "normal"),
        ("nobody", {"type_id": None}, "normal"),
    ],
)
async def test_war_start_and_end_round_trip(
    bridge: Any, fake_world: FakeWorld, winner: str, type_args: dict[str, Any], type_id: str
) -> None:
    started = WarStartResult.model_validate(
        await _call(
            bridge,
            "aigod_war_start",
            {"attacker_kingdom_id": 1, "defender_kingdom_id": 3, **type_args},
        )
    )
    page = WarsPage.model_validate(await _call(bridge, "aigod_wars_list", {"limit": 50}))
    created = next(war for war in page.wars if war.id == started.war_id)
    assert created.type_id == type_id
    assert created.attackers == [1]
    assert created.defenders == [3]

    ended = WarEndResult.model_validate(
        await _call(bridge, "aigod_war_end", {"war_id": started.war_id, "winner": winner})
    )
    assert ended.ended is True
    assert fake_world.ext["diplomacy"]["war_winners"] == {started.war_id: winner}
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
    assert dead.detail["bridge_code"] == "BAD_ARGS"
    assert dead.message == "kingdom 9 not found"


@pytest.mark.parametrize(
    ("type_id", "code", "message"),
    [
        ("spite", "GAME_REJECTED", "war type 'spite' is a total war and takes no defender"),
        ("", "BAD_ARGS", "type_id: length must be at least 1"),
    ],
)
async def test_rejected_war_types(
    bridge: Any, fake_world: FakeWorld, type_id: str, code: str, message: str
) -> None:
    error = await _error(
        bridge,
        "aigod_war_start",
        {"attacker_kingdom_id": 1, "defender_kingdom_id": 3, "type_id": type_id},
    )
    assert error.detail["bridge_code"] == code
    assert error.message == message
    assert len(fake_world.wars) == 1


async def test_named_rows_keep_explicit_nulls(bridge: Any, fake_world: FakeWorld) -> None:
    fake_world.wars[0].name = ""
    fake_world.wars[0].type_id = ""
    fake_world.alliances[0].name = ""
    war = (await _call(bridge, "aigod_wars_list"))["wars"][0]
    alliance = (await _call(bridge, "aigod_alliances_list"))["alliances"][0]
    assert war["name"] is None
    assert war["type_id"] is None
    assert alliance["name"] is None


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


async def test_alliance_join_respects_opinion(bridge: Any, fake_world: FakeWorld) -> None:
    fake_world.ext["alliance_join_refusals"] = {(1, 1), (4, 1)}
    error = await _error(bridge, "aigod_alliance_join", {"alliance_id": 1, "kingdom_id": 1})
    assert error.detail["bridge_code"] == "GAME_REJECTED"
    assert error.message == "kingdom 1 does not like the alliance's members"
    assert fake_world.alliances[0].kingdom_ids == [3, 4]
    member = await _error(bridge, "aigod_alliance_join", {"alliance_id": 1, "kingdom_id": 4})
    assert member.message == "kingdom 4 is already in alliance 1"


async def test_alliance_join_leaves_wars_against_members(
    bridge: Any, fake_world: FakeWorld
) -> None:
    fake_world.wars.append(
        War(id=2, name="Northern war", attacker_ids=[3], defender_ids=[2, 1], started_year=1)
    )
    await _call(bridge, "aigod_alliance_join", {"alliance_id": 1, "kingdom_id": 1})
    page = await _call(bridge, "aigod_wars_list")
    war = next(row for row in page["wars"] if row["id"] == 2)
    assert war["attackers"] == [1, 3]
    assert war["defenders"] == [2]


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
    payload = await _call(bridge, "aigod_city_rebel", {"city_id": 2.0})
    result = RebelResult.model_validate(payload)
    assert result.plot_id > 0
    assert payload["new_kingdom_id"] is None
    leader_id = fake_world.cities[1].leader_actor_id
    recorded = fake_world.ext["diplomacy"]["rebellions"]
    assert recorded == [
        {"plot_id": result.plot_id, "city_id": 2, "leader_actor_id": leader_id, "kingdom_id": 1}
    ]
    repeat = await _error(bridge, "aigod_city_rebel", {"city_id": 2})
    assert repeat.detail["bridge_code"] == "GAME_REJECTED"
    assert repeat.message == "city 2's leader already has a plot"
    assert fake_world.kingdoms_ever_created == 4


@pytest.mark.parametrize(
    ("condition", "message"),
    [
        ("dead city", "city 2 is not alive"),
        ("dead leader", "city 2 has no leader"),
        ("no kingdom", "city 2 has no kingdom"),
        ("wild", "kingdom 1 is not civilized"),
        ("dead kingdom", "kingdom 1 is not alive"),
        ("king", "city 2's leader is the king"),
        ("capital", "city 2 is the capital"),
        ("one city", "kingdom 1 has only one city"),
        ("plot", "city 2's leader already has a plot"),
        ("world_law_rebellions", "rebellions are switched off by a world law"),
        ("world_law_diplomacy", "rebellions are switched off by a world law"),
        ("clanless", "city 2's leader has no clan"),
        ("uncivilized leader", "city 2's leader is not a unit of its civilized kingdom"),
        ("different city", "city 2's leader is not assigned to the city"),
    ],
)
async def test_city_rebel_preconditions(
    bridge: Any, fake_world: FakeWorld, condition: str, message: str
) -> None:
    city = fake_world.cities[1]
    kingdom = fake_world.kingdoms[0]
    leader = fake_world.actor(city.leader_actor_id)
    assert leader is not None
    match condition:
        case "dead city":
            city.alive = False
        case "dead leader":
            leader.alive = False
        case "no kingdom":
            city.kingdom_id = 999
        case "wild":
            kingdom.wild = True
        case "dead kingdom":
            kingdom.alive = False
        case "king":
            leader.is_king = True
        case "capital":
            kingdom.capital_city_id = city.id
        case "one city":
            fake_world.cities.remove(fake_world.cities[0])
        case "plot":
            fake_world.ext["actors_with_plots"] = {leader.id}
        case "world_law_rebellions" | "world_law_diplomacy":
            next(law for law in fake_world.laws if law.id == condition).enabled = False
        case "clanless":
            fake_world.ext["clanless_actors"] = {leader.id}
        case "uncivilized leader":
            leader.kingdom_id = None
        case "different city":
            leader.city_id = 1
    error = await _error(bridge, "aigod_city_rebel", {"city_id": city.id})
    assert error.detail["bridge_code"] == "GAME_REJECTED"
    assert error.message == message
    assert not fake_world.ext.get("diplomacy", {}).get("rebellions")


async def test_city_rebel_requires_a_leader_and_a_city(bridge: Any, fake_world: FakeWorld) -> None:
    fake_world.cities.append(
        City(id=20, name="Empty", kingdom_id=1, x=20, y=20, leader_actor_id=None)
    )
    leaderless = await _error(bridge, "aigod_city_rebel", {"city_id": 20})
    assert leaderless.message == "city 20 has no leader"
    missing = await _error(bridge, "aigod_city_rebel", {"city_id": 50})
    assert missing.message == "city 50 not found"


async def test_loading_an_older_save_restores_diplomacy(bridge: Any, fake_world: FakeWorld) -> None:
    first_plot = await _call(bridge, "aigod_city_rebel", {"city_id": 2})
    await _call(bridge, "aigod_war_end", {"war_id": 1, "winner": "attackers"})
    await _call(bridge, "save_world", {"folder": "before"})

    second_plot = await _call(bridge, "aigod_city_rebel", {"city_id": 4})
    started = await _call(
        bridge, "aigod_war_start", {"attacker_kingdom_id": 1, "defender_kingdom_id": 3}
    )
    await _call(bridge, "aigod_war_end", {"war_id": started["war_id"], "winner": "defenders"})
    assert first_plot["plot_id"] != second_plot["plot_id"]

    await _call(bridge, "load_world", {"path": "/saves/before"})
    await _call(bridge, "get_world_state")

    state = fake_world.ext["diplomacy"]
    assert state["war_winners"] == {1: "attackers"}
    assert [plot["plot_id"] for plot in state["rebellions"]] == [first_plot["plot_id"]]
    assert [war.id for war in fake_world.wars] == [1]
    await _call(bridge, "aigod_city_rebel", {"city_id": 4})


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


@pytest.fixture
def g06_diplomacy(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    return import_module("livecheck.checks.g06_diplomacy")


async def test_live_check_polls_after_approved_rebellion(
    bridge: Any, fake_world: FakeWorld, g06_diplomacy: ModuleType
) -> None:
    fake_world.kingdoms.append(Kingdom(id=5, name="Freehold"))
    fake_world.ext["alliance_join_refusals"] = {(5, 2)}
    fake_world.paused = False
    events: list[str] = []

    def ask(question: str) -> bool:
        events.append(question)
        return True

    class ReportingBridge:
        async def call(self, command: str, args: dict[str, Any]) -> dict[str, Any]:
            result = await bridge.call(command, args)
            events.append(command)
            if command == "aigod_city_rebel":
                fake_world.kingdoms.append(Kingdom(id=6, name="New kingdom"))
            return result

    steps = await g06_diplomacy.run(ReportingBridge(), ask)
    assert all(passed for _, passed, _ in steps), steps
    assert any(
        command == "aigod_alliance_join" and detail.startswith("skipped")
        for command, _, detail in steps
    )
    assert [alliance.id for alliance in fake_world.alliances if alliance.alive] == [1]
    permission = next(i for i, event in enumerate(events) if "permanently split" in event)
    rebel = events.index("aigod_city_rebel")
    poll = events.index("list_kingdoms", rebel)
    visible = next(i for i, event in enumerate(events) if "Do you see the new kingdom" in event)
    assert permission < rebel < poll < visible


async def test_live_check_dissolves_alliance_after_failed_join(
    bridge: Any, fake_world: FakeWorld, g06_diplomacy: ModuleType
) -> None:
    class JoinFailureBridge:
        async def call(self, command: str, args: dict[str, Any]) -> dict[str, Any]:
            if command == "aigod_alliance_join":
                raise RuntimeError("join failed")
            return await bridge.call(command, args)

    steps: list[tuple[str, bool, str]] = []
    await g06_diplomacy._check_alliance(
        JoinFailureBridge(), lambda _: True, [(1, "A"), (2, "B"), (5, "C")], steps
    )
    assert ("aigod_alliance_join", False, "join failed") in steps
    assert ("aigod_alliance_dissolve", True, "alliance 2 dissolved") in steps
    assert [alliance.id for alliance in fake_world.alliances if alliance.alive] == [1]


async def test_live_check_fails_when_no_city_meets_preconditions(
    bridge: Any, g06_diplomacy: ModuleType
) -> None:
    steps: list[tuple[str, bool, str]] = []
    await g06_diplomacy._check_rebellion(bridge, lambda _: False, steps)
    assert steps == [("aigod_city_rebel", False, "no eligible city was found or verified in-game")]
