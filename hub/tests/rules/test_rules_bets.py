"""Bet tools, escrow, settlement, and restart (E3 r04)."""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

import pytest
import rules_support
from rules_support import StubBridge, StubStats, jsonl, make_hub

from aigod.contracts.common import Role
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.app import _run_shutdown_hooks
from aigod.core.episode import Episode
from aigod.gods.registry import DASHBOARD_TOKEN_ENV

# Two gods with a mana pool (ignis, mira), one too poor to bet (nix), one
# without a pool at all (pauper), and an observer (watcher).
BETS_GODS_TOML = """
[[god]]
id = "ignis"
role = "god"
token_env = "R04_IGNIS_TOKEN"
persona = "gardener"
patron_kingdom = 1
mana = { start = 100, max = 300, regen_per_year = 10 }

[[god]]
id = "mira"
role = "god"
token_env = "R04_MIRA_TOKEN"
persona = "healer"
patron_kingdom = 2
mana = { start = 100, max = 300, regen_per_year = 10 }

[[god]]
id = "nix"
role = "god"
token_env = "R04_NIX_TOKEN"
persona = "trickster"
patron_kingdom = 3
mana = { start = 3, max = 10, regen_per_year = 1 }

[[god]]
id = "pauper"
role = "god"
token_env = "R04_PAUPER_TOKEN"
persona = "beggar"

[[god]]
id = "watcher"
role = "observer"
token_env = "R04_WATCHER_TOKEN"
persona = "observer"
"""

BETS_TOKENS = {
    "R04_IGNIS_TOKEN": "r04-test-ignis",
    "R04_MIRA_TOKEN": "r04-test-mira",
    "R04_NIX_TOKEN": "r04-test-nix",
    "R04_PAUPER_TOKEN": "r04-test-pauper",
    "R04_WATCHER_TOKEN": "r04-test-watcher",
    DASHBOARD_TOKEN_ENV: "r04-test-dashboard",
    "R04_BRIDGE_TOKEN": "r04-test-bridge",
}

KING = {"event": {"type": "king_killed"}}
CLAIM = "A king dies before year 20"


@pytest.fixture
def hub(tmp_path, monkeypatch, bridge, config_dir):
    """A hub app with the fake bridge, real mana and the rules services."""
    monkeypatch.setattr(rules_support, "GODS_TOML", BETS_GODS_TOML)
    monkeypatch.setattr(rules_support, "TOKENS", BETS_TOKENS)
    return make_hub(tmp_path, monkeypatch, bridge, config_dir / "balance.toml")


def identity(hub, god_id: str):
    registry = hub.container.get("god_registry")
    if god_id == "human":
        return registry.human_identity()
    return registry.get(god_id)


async def call(hub, god_id: str, tool: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    pipeline = hub.container.get("tool_pipeline")
    result = await pipeline.call(identity(hub, god_id), tool, args or {}, "mcp")
    return result.data


async def propose(
    hub,
    *,
    god: str = "ignis",
    claim: str = CLAIM,
    condition: dict[str, Any] = KING,
    deadline: int = 20,
    stake: int = 5,
    to_god: str | None = None,
) -> str:
    args: dict[str, Any] = {
        "claim_text": claim,
        "condition": condition,
        "deadline_year": deadline,
        "stake": stake,
    }
    if to_god is not None:
        args["to_god"] = to_god
    return (await call(hub, god, "bet_propose", args))["bet_id"]


async def accept(hub, bet_id: str, *, god: str = "mira") -> dict[str, Any]:
    return await call(hub, god, "bet_accept", {"bet_id": bet_id})


async def fails(
    hub,
    god: str,
    tool: str,
    args: dict[str, Any],
    code=HubErrorCode.BAD_ARGS,
) -> HubError:
    with pytest.raises(HubError) as raised:
        await call(hub, god, tool, args)
    assert raised.value.code == code
    return raised.value


async def happen(hub, type: str = "king_killed", **fields: Any):
    """Publish an event on the bus and hand it to the engine, like `run` would."""
    event = await hub.container.get("event_bus").publish_hub(type, text=type, **fields)
    await hub.container.get("rules_engine").dispatch_event(event)
    return event


async def balance(hub, god_id: str = "ignis") -> int:
    return await hub.container.get("mana_ledger").balance(god_id)


def episode_of(hub) -> Episode:
    return hub.container.get("episode")


def stored(hub) -> dict[str, Any]:
    return json.loads((Path(episode_of(hub).path) / "rules.json").read_text(encoding="utf-8"))


def events_of(hub, type: str) -> list[dict[str, Any]]:
    path = Path(episode_of(hub).path) / "events.jsonl"
    return [row for row in jsonl(path) if row["type"] == type]


def settled_events(hub) -> list[dict[str, Any]]:
    return events_of(hub, "bet_settled")


def mana_rows(hub, god_id: str | None = None) -> list[dict[str, Any]]:
    rows = jsonl(Path(episode_of(hub).path) / "mana.jsonl")
    return rows if god_id is None else [row for row in rows if row["god_id"] == god_id]


def decisions(hub, tool: str) -> list[dict[str, Any]]:
    path = Path(episode_of(hub).path) / "decisions.jsonl"
    return [row for row in jsonl(path) if row["tool"] == tool]


async def listed(hub, god: str = "watcher", **args: Any) -> dict[str, Any]:
    return await call(hub, god, "bets", args)


def view_of(hub, bet_id: str) -> dict[str, Any]:
    return hub.container.get("bet_manager").get(bet_id).view()


def propose_args() -> dict[str, Any]:
    return {"claim_text": CLAIM, "condition": KING, "deadline_year": 20, "stake": 5}


# --- the tools -----------------------------------------------------------------------------


async def test_the_bet_tools_are_registered_in_the_rules_group(hub) -> None:
    registry = hub.container.get("tool_registry")
    for name in ("bet_propose", "bet_accept"):
        spec = registry.get(name)
        assert spec.group == "rules"
        assert spec.acting is True
        assert spec.price_key is None
        assert spec.input_schema()["type"] == "object"
    listing = registry.get("bets")
    assert listing.group == "rules"
    assert listing.acting is False
    assert listing.roles == frozenset(Role)
    assert listing.params.model_fields["limit"].default == 20


async def test_only_gods_and_the_human_may_bet(hub) -> None:
    await fails(hub, "watcher", "bet_propose", propose_args(), code=HubErrorCode.FORBIDDEN_ROLE)
    await fails(hub, "watcher", "bet_accept", {"bet_id": "bet_1"}, code=HubErrorCode.FORBIDDEN_ROLE)
    assert (await listed(hub, "watcher"))["total"] == 0


# --- propose: escrow and validation --------------------------------------------------------


async def test_propose_escrows_the_stake_and_returns_the_bet(hub) -> None:
    result = await call(hub, "ignis", "bet_propose", {**propose_args(), "stake": 10})
    assert (result["bet_id"], result["state"], result["stake"], result["to_god"]) == (
        "bet_1",
        "proposed",
        10,
        None,
    )
    assert result["deadline_year"] == 20
    assert await balance(hub) == 90  # escrowed at once
    (reserve,) = mana_rows(hub, "ignis")
    assert (reserve["kind"], reserve["amount"], reserve["balance_after"]) == ("reserve", 10, 90)
    (record,) = decisions(hub, "bet_propose")
    assert (record["god_id"], record["ok"], record["cost"]) == ("ignis", True, 0)
    assert view_of(hub, "bet_1") == {
        "bet_id": "bet_1",
        "proposer": "ignis",
        "acceptor": None,
        "claim_text": CLAIM,
        "condition": KING,
        "deadline_year": 20,
        "stake": 10,
        "state": "proposed",
        "to_god": None,
        "created_year": 1,
        "winner": None,
        "payout": None,
    }
    assert stored(hub)["bets"]["items"]["bet_1"]["bet"]["state"] == "proposed"


async def test_bet_ids_count_up(hub) -> None:
    assert [await propose(hub), await propose(hub)] == ["bet_1", "bet_2"]


async def test_propose_refuses_a_bad_claim_text(hub) -> None:
    for claim in ("", " ", "x" * 201):
        error = await fails(hub, "ignis", "bet_propose", {**propose_args(), "claim_text": claim})
        assert "claim_text" in error.message or "claim_text" in str(error.detail)
    assert await propose(hub, claim="x" * 200)  # 200 is fine


async def test_propose_refuses_a_stake_out_of_bounds(hub) -> None:
    for stake in (4, 101, -5):
        await fails(hub, "ignis", "bet_propose", {**propose_args(), "stake": stake})


async def test_propose_refuses_a_deadline_out_of_range(hub, fake_world) -> None:
    fake_world.advance(4)  # year 5
    await fails(hub, "ignis", "bet_propose", {**propose_args(), "deadline_year": 5})
    await fails(hub, "ignis", "bet_propose", {**propose_args(), "deadline_year": 106})
    assert await propose(hub, deadline=6)
    assert await propose(hub, deadline=105)


async def test_propose_needs_a_world_to_read_the_year_from(hub, fake_world) -> None:
    fake_world.settle_pending_load()
    fake_world.age_id = ""  # the bridge says "no world loaded"
    await fails(hub, "ignis", "bet_propose", propose_args(), code=HubErrorCode.GAME_REJECTED)


async def test_propose_refuses_a_bad_to_god(hub) -> None:
    error = await fails(hub, "ignis", "bet_propose", {**propose_args(), "to_god": "ignis"})
    assert "another god" in error.message
    error = await fails(hub, "ignis", "bet_propose", {**propose_args(), "to_god": "zeus"})
    assert "unknown god" in error.message
    hub.container.get("god_registry").disable("mira")
    error = await fails(hub, "ignis", "bet_propose", {**propose_args(), "to_god": "mira"})
    assert "not enabled" in error.message
    hub.container.get("god_registry").enable("mira")
    assert await propose(hub, to_god="mira")  # an enabled god is fine


async def test_propose_refuses_a_condition_that_is_already_true(hub) -> None:
    for condition in (
        {"year": {"op": ">=", "value": 1}},
        {"exists": {"meta": "kingdom", "id": 1}},
    ):
        error = await fails(hub, "ignis", "bet_propose", {**propose_args(), "condition": condition})
        assert "already true" in error.message


async def test_propose_refuses_an_invalid_or_unresolved_condition(hub) -> None:
    for condition in ({}, {"nonsense": 1}, {"event": {}}, {"at_year": 5}, {"in_years": 5}):
        await fails(hub, "ignis", "bet_propose", {**propose_args(), "condition": condition})
    error = await fails(
        hub,
        "ignis",
        "bet_propose",
        {**propose_args(), "condition": {"exists": {"meta": "kingdom", "id": "$home"}}},
    )
    assert "$home" in error.message


async def test_propose_needs_a_mana_pool(hub) -> None:
    for god in ("pauper", "human"):
        error = await fails(hub, god, "bet_propose", propose_args())
        assert "mana pool" in error.message
    assert (await listed(hub))["total"] == 0


async def test_propose_without_enough_mana_changes_nothing(hub) -> None:
    await fails(hub, "nix", "bet_propose", propose_args(), code=HubErrorCode.INSUFFICIENT_MANA)
    assert await balance(hub, "nix") == 3
    assert (await listed(hub))["total"] == 0
    assert mana_rows(hub, "nix") == []


async def test_at_most_three_open_bets_per_god(hub) -> None:
    for _ in range(3):
        await propose(hub)
    error = await fails(hub, "ignis", "bet_propose", propose_args(), code=HubErrorCode.RATE_LIMITED)
    assert "at most 3" in error.message
    await accept(hub, "bet_1")  # an active bet keeps its slot
    await fails(hub, "ignis", "bet_propose", propose_args(), code=HubErrorCode.RATE_LIMITED)
    await hub.container.get("rules_engine").dispatch_year(21)  # settles every open bet
    assert await propose(hub)  # the slots are free again
    assert await propose(hub, god="mira")  # the cap is per god


# --- accept ---------------------------------------------------------------------------------


async def test_accept_escrows_and_publishes_bet_placed(hub) -> None:
    bet_id = await propose(hub, stake=7, to_god="mira")
    result = await accept(hub, bet_id)
    assert (result["bet_id"], result["state"], result["acceptor"]) == ("bet_1", "active", "mira")
    assert await balance(hub, "mira") == 93  # the equal stake is escrowed
    assert mana_rows(hub, "mira")[0]["kind"] == "reserve"
    (placed,) = events_of(hub, "bet_placed")
    assert placed["source"] == "rules"
    assert placed["caused_by"] == "mira"
    assert placed["params"] == {
        "bet_id": bet_id,
        "proposer": "ignis",
        "acceptor": "mira",
        "stake": 7,
        "deadline_year": 20,
        "claim_text": CLAIM,
    }
    assert decisions(hub, "bet_accept")[0]["ok"] is True
    assert view_of(hub, bet_id)["state"] == "active"


async def test_accept_refusals(hub) -> None:
    error = await fails(
        hub, "mira", "bet_accept", {"bet_id": "bet_99"}, code=HubErrorCode.NOT_FOUND
    )
    assert "not found" in error.message

    bet_id = await propose(hub, to_god="mira")
    error = await fails(hub, "ignis", "bet_accept", {"bet_id": bet_id})
    assert "own bet" in error.message
    error = await fails(hub, "nix", "bet_accept", {"bet_id": bet_id})
    assert "offered to" in error.message

    open_bet = await propose(hub)
    await accept(hub, open_bet)
    error = await fails(hub, "mira", "bet_accept", {"bet_id": open_bet})
    assert "not proposed" in error.message

    voided = await propose(hub)
    await hub.container.get("rules_engine").dispatch_year(21)
    error = await fails(hub, "mira", "bet_accept", {"bet_id": voided})
    assert "not proposed" in error.message


async def test_accept_refuses_a_bet_past_its_deadline(hub, fake_world) -> None:
    bet_id = await propose(hub, deadline=20)  # proposed at year 1
    fake_world.advance(25)  # the game is at year 26; the engine has not ticked
    error = await fails(hub, "mira", "bet_accept", {"bet_id": bet_id})
    assert "deadline" in error.message
    assert view_of(hub, bet_id)["state"] == "proposed"


async def test_accept_needs_a_mana_pool_and_enough_mana(hub) -> None:
    bet_id = await propose(hub)
    error = await fails(hub, "pauper", "bet_accept", {"bet_id": bet_id})
    assert "mana pool" in error.message
    error = await fails(
        hub, "nix", "bet_accept", {"bet_id": bet_id}, code=HubErrorCode.INSUFFICIENT_MANA
    )
    assert view_of(hub, bet_id)["state"] == "proposed"
    assert await balance(hub, "ignis") == 95  # nothing extra was taken
    await accept(hub, bet_id)  # a god with mana still can


# --- settlement -----------------------------------------------------------------------------


def pause_first_escrow(hub, monkeypatch, god_id, tool_name):
    ledger = hub.container.get("mana_ledger")
    manager = hub.container.get("bet_manager")
    original_reserve = ledger.reserve
    method = tool_name.removeprefix("bet_")
    original_method = getattr(manager, method)
    entered = asyncio.Event()
    competing = asyncio.Event()
    release = asyncio.Event()

    async def reserve(god, amount, tool, ref_seq=None):
        if god == god_id and tool == tool_name and amount > 0 and not entered.is_set():
            entered.set()
            await release.wait()
        return await original_reserve(god, amount, tool, ref_seq)

    async def signal_contender(identity, args):
        if entered.is_set():
            competing.set()
        return await original_method(identity, args)

    monkeypatch.setattr(ledger, "reserve", reserve)
    monkeypatch.setattr(manager, method, signal_contender)
    return entered, competing, release


async def test_concurrent_proposals_share_the_open_bet_limit(hub, monkeypatch) -> None:
    for _ in range(2):
        await propose(hub)
    entered, competing, release = pause_first_escrow(hub, monkeypatch, "ignis", "bet_propose")
    first = asyncio.create_task(propose(hub))
    await entered.wait()
    second = asyncio.create_task(
        fails(hub, "ignis", "bet_propose", propose_args(), code=HubErrorCode.RATE_LIMITED)
    )
    await competing.wait()
    release.set()
    result, _ = await asyncio.gather(first, second)
    assert result == "bet_3"
    assert (await listed(hub, state="proposed"))["total"] == 3
    assert await balance(hub) == 85


async def test_concurrent_accepts_escrow_only_the_winning_acceptors_stake(hub, monkeypatch) -> None:
    bet_id = await propose(hub)
    await hub.container.get("mana_ledger").grant("nix", 7, "grant")
    entered, competing, release = pause_first_escrow(hub, monkeypatch, "mira", "bet_accept")
    first = asyncio.create_task(accept(hub, bet_id, god="mira"))
    await entered.wait()
    second = asyncio.create_task(fails(hub, "nix", "bet_accept", {"bet_id": bet_id}))
    await competing.wait()
    release.set()
    winner, _ = await asyncio.gather(first, second)
    assert winner["acceptor"] == "mira"
    assert await balance(hub, "mira") == 95
    assert await balance(hub, "nix") == 10
    assert [row["god_id"] for row in mana_rows(hub) if row["kind"] == "reserve"] == [
        "ignis",
        "mira",
    ]
    (placed,) = events_of(hub, "bet_placed")
    assert placed["params"]["acceptor"] == "mira"


def pause_stake_write(hub, monkeypatch):
    ledger = hub.container.get("mana_ledger")
    original = ledger._writer.append
    entered = asyncio.Event()
    release = asyncio.Event()

    async def append(entry):
        if entry.kind == "reserve":
            entered.set()
            await release.wait()
        await original(entry)

    monkeypatch.setattr(ledger._writer, "append", append)
    return entered, release


@pytest.mark.parametrize("accept_first", [True, False])
async def test_accept_racing_void_tick_never_activates_and_voids(
    hub, fake_world, monkeypatch, accept_first
) -> None:
    bet_id = await propose(hub)
    engine = hub.container.get("rules_engine")
    entered, release = pause_stake_write(hub, monkeypatch)
    acceptance = asyncio.create_task(accept(hub, bet_id))
    await entered.wait()
    if not accept_first:
        fake_world.advance(20)  # The fresh bridge read sees year 21 during acceptance.
    # An event can move the engine's year ahead of the bridge used by current_year().
    tick = asyncio.create_task(engine.dispatch_year(21))
    await asyncio.sleep(0)
    release.set()
    result, _ = await asyncio.gather(acceptance, tick, return_exceptions=True)
    if accept_first:
        assert result["state"] == "active"
        assert view_of(hub, bet_id)["state"] == "active"
        assert len(events_of(hub, "bet_placed")) == 1
        assert settled_events(hub) == []
        assert await balance(hub, "mira") == 95
    else:
        assert isinstance(result, HubError)
        assert result.code == HubErrorCode.BAD_ARGS
        assert "deadline" in result.message
        assert view_of(hub, bet_id)["state"] == "void"
        assert events_of(hub, "bet_placed") == []
        assert [row["params"]["outcome"] for row in settled_events(hub)] == ["void"]
        assert await balance(hub, "mira") == await balance(hub) == 100
        assert [row["kind"] for row in mana_rows(hub, "mira")] == ["reserve", "refund"]


@pytest.mark.parametrize("tool", ["bet_propose", "bet_accept"])
async def test_cancellation_during_reserve_log_refunds_stake(hub, monkeypatch, tool) -> None:
    accepting = tool == "bet_accept"
    god = "mira" if accepting else "ignis"
    bet_id = await propose(hub) if accepting else None
    args = {"bet_id": bet_id} if accepting else propose_args()
    entered, release = pause_stake_write(hub, monkeypatch)
    task = asyncio.create_task(call(hub, god, tool, args))
    await entered.wait()
    assert await balance(hub, god) == 95
    task.cancel()
    await asyncio.sleep(0)
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert await balance(hub, god) == 100
    assert hub.container.get("mana_ledger")._reservations == {}
    assert [row["kind"] for row in mana_rows(hub, god)] == ["reserve", "refund"]
    assert events_of(hub, "bet_placed") == []
    if accepting:
        assert view_of(hub, bet_id)["state"] == "proposed"
    else:
        assert (await listed(hub))["total"] == 0


async def test_the_proposer_wins_on_another_gods_event(hub) -> None:
    bet_id = await propose(hub, stake=10)
    await accept(hub, bet_id, god="mira")
    await happen(hub, "city_destroyed")  # does not match
    assert settled_events(hub) == []
    event = await happen(hub, caused_by="nix", kingdom_ids=[3])
    assert await balance(hub) == 110  # 90 escrowed + 20 payout
    assert await balance(hub, "mira") == 90  # the acceptor loses its stake
    (settled,) = settled_events(hub)
    assert settled["source"] == "rules"
    assert settled["params"] == {
        "bet_id": bet_id,
        "proposer": "ignis",
        "acceptor": "mira",
        "winner": "ignis",
        "outcome": "won",
        "payout": 20,
    }
    (payout,) = [row for row in mana_rows(hub, "ignis") if row["kind"] == "bet_payout"]
    assert (payout["amount"], payout["balance_after"], payout["ref_seq"]) == (
        20,
        110,
        event.seq,
    )
    assert view_of(hub, bet_id)["state"] == "won"


async def test_the_proposers_own_event_does_not_settle_the_bet(hub) -> None:
    bet_id = await propose(hub)
    await accept(hub, bet_id)
    await happen(hub, caused_by="ignis")  # ignored
    assert settled_events(hub) == []
    assert view_of(hub, bet_id)["state"] == "active"
    await happen(hub, caused_by="mira")  # the acceptor may well cause it
    assert len(settled_events(hub)) == 1
    assert view_of(hub, bet_id)["state"] == "won"


async def test_the_proposer_wins_on_stat_and_year_leaves(hub) -> None:
    engine = hub.container.get("rules_engine")
    engine.evaluator._stats = StubStats(rows={("kingdom", 1): {"population": 10}})
    stat_bet = await propose(
        hub,
        condition={
            "all": [
                KING,
                {
                    "stat": {
                        "meta": "kingdom",
                        "id": 1,
                        "field": "population",
                        "op": "<",
                        "value": 50,
                    }
                },
            ]
        },
    )
    year_bet = await propose(hub, condition={"year": {"op": ">=", "value": 5}})
    for bet_id in (stat_bet, year_bet):
        await accept(hub, bet_id)
    await happen(hub, "city_destroyed", year=5)  # the year bet settles, the stat bet not
    assert {row["params"]["bet_id"] for row in settled_events(hub)} == {year_bet}
    await happen(hub)  # king_killed: the stat bet settles too
    outcomes = {row["params"]["bet_id"]: row["params"]["outcome"] for row in settled_events(hub)}
    assert outcomes == {stat_bet: "won", year_bet: "won"}
    year_payout, event_payout = [row for row in mana_rows(hub) if row["kind"] == "bet_payout"]
    assert year_payout["ref_seq"] is None
    assert event_payout["ref_seq"] is not None


async def test_events_below_the_acceptance_sequence_are_ignored(hub) -> None:
    bus = hub.container.get("event_bus")
    engine = hub.container.get("rules_engine")
    stale = await bus.publish_hub("king_killed", text="king_killed")
    bet_id = await propose(hub)
    await accept(hub, bet_id)
    await engine.dispatch_event(stale)  # queued before the acceptance
    assert settled_events(hub) == []
    await happen(hub)
    (settled,) = settled_events(hub)
    assert settled["params"]["bet_id"] == bet_id


async def test_the_acceptor_wins_after_the_deadline(hub) -> None:
    bet_id = await propose(hub, stake=10)
    await accept(hub, bet_id)
    engine = hub.container.get("rules_engine")
    await engine.dispatch_year(20)  # the deadline year itself: still open
    assert settled_events(hub) == []
    await engine.dispatch_year(21)
    assert await balance(hub, "mira") == 110  # 90 escrowed + 20 payout
    assert await balance(hub) == 90  # the proposer loses its stake
    (settled,) = settled_events(hub)
    assert settled["params"] == {
        "bet_id": bet_id,
        "proposer": "ignis",
        "acceptor": "mira",
        "winner": "mira",
        "outcome": "lost",
        "payout": 20,
    }
    assert view_of(hub, bet_id)["state"] == "lost"


@pytest.mark.parametrize("to_god", [None, "mira"])
async def test_an_unaccepted_bet_voids_and_returns_the_stake(hub, to_god) -> None:
    bet_id = await propose(hub, stake=10, to_god=to_god)
    engine = hub.container.get("rules_engine")
    await engine.dispatch_year(20)
    assert view_of(hub, bet_id)["state"] == "proposed"
    await engine.dispatch_year(21)
    assert await balance(hub) == 100  # the stake came back
    (settled,) = settled_events(hub)
    assert settled["params"] == {
        "bet_id": bet_id,
        "proposer": "ignis",
        "acceptor": None,
        "winner": None,
        "outcome": "void",
        "payout": 10,
    }
    (payout,) = [row for row in mana_rows(hub, "ignis") if row["kind"] == "bet_payout"]
    assert (payout["amount"], payout["balance_after"]) == (10, 100)
    assert view_of(hub, bet_id)["state"] == "void"


async def test_the_settlement_is_saved_before_the_payout(hub, monkeypatch) -> None:
    bet_id = await propose(hub)
    await accept(hub, bet_id)
    seen: dict[str, Any] = {}
    ledger = hub.container.get("mana_ledger")

    async def spy(god, amount, kind, ref_seq=None):
        seen["stored"] = stored(hub)["bets"]["items"][bet_id]
        seen["grant"] = (god, amount, kind, ref_seq)

    monkeypatch.setattr(ledger, "grant", spy)
    event = await happen(hub)
    assert seen["stored"]["bet"]["state"] == "won"
    assert seen["stored"]["winner"] == "ignis"
    assert seen["grant"] == ("ignis", 10, "bet_payout", event.seq)


@pytest.mark.parametrize("retry", ["year", "shutdown"])
async def test_failed_save_defers_payout_until_retry(hub, monkeypatch, retry) -> None:
    bet_id = await propose(hub)
    await accept(hub, bet_id)
    state = hub.container.get("rules_state")
    engine = hub.container.get("rules_engine")

    async def fail_save(episode):
        raise OSError("disk unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(state, "asave", fail_save)
        event = await happen(hub)
        assert view_of(hub, bet_id)["state"] == "won"
        assert stored(hub)["bets"]["items"][bet_id]["bet"]["state"] == "active"
        assert await balance(hub) == 95
        assert settled_events(hub) == []

    if retry == "year":
        await engine.dispatch_year(5)
    else:
        await _run_shutdown_hooks(hub.container)
    assert stored(hub)["bets"]["items"][bet_id]["bet"]["state"] == "won"
    assert await balance(hub) == 105
    await engine.dispatch_year(6)
    await _run_shutdown_hooks(hub.container)
    assert await balance(hub) == 105
    (payout,) = [row for row in mana_rows(hub) if row["kind"] == "bet_payout"]
    assert payout["ref_seq"] == event.seq
    (settled,) = settled_events(hub)
    assert settled["params"]["bet_id"] == bet_id


async def test_grant_failure_is_logged_and_later_settlements_continue(
    hub, monkeypatch, caplog
) -> None:
    first = await propose(hub, stake=5)
    second = await propose(hub, stake=6)
    ledger = hub.container.get("mana_ledger")
    original = ledger.grant

    async def grant(god, amount, kind, ref_seq=None):
        await original(god, amount, kind, ref_seq)
        if amount == 5:
            raise OSError("grant failed after crediting mana")

    monkeypatch.setattr(ledger, "grant", grant)
    engine = hub.container.get("rules_engine")
    await engine.dispatch_year(21)
    assert f"payout failed for bet {first}" in caplog.text
    assert [row["params"]["bet_id"] for row in settled_events(hub)] == [first, second]
    await engine.dispatch_year(22)
    assert await balance(hub) == 100
    assert len(settled_events(hub)) == 2


async def test_a_proposal_during_void_scan_is_deferred_to_the_next_tick(hub, monkeypatch) -> None:
    old_bet = await propose(hub)
    manager = hub.container.get("bet_manager")
    original = manager._settle
    entered = asyncio.Event()
    release = asyncio.Event()

    async def settle(record, outcome, ref_seq=None):
        entered.set()
        await release.wait()
        await original(record, outcome, ref_seq)

    monkeypatch.setattr(manager, "_settle", settle)
    tick = asyncio.create_task(manager.on_year(21))
    await entered.wait()
    new_bet = await propose(hub)
    release.set()
    await tick
    assert view_of(hub, old_bet)["state"] == "void"
    assert view_of(hub, new_bet)["state"] == "proposed"
    await manager.on_year(22)
    assert view_of(hub, new_bet)["state"] == "void"


async def test_a_predicate_error_leaves_the_bet_open_and_warns_once(hub, caplog) -> None:
    bet_id = await propose(hub, condition={"all": [KING, {"exists": {"meta": "kingdom", "id": 1}}]})
    await accept(hub, bet_id)
    engine = hub.container.get("rules_engine")
    stub = StubBridge()
    engine.evaluator._bridge = stub
    logger = "aigod.rules.bets.manager"
    for code in (HubErrorCode.BRIDGE_UNAVAILABLE, HubErrorCode.GAME_REJECTED):
        stub.handlers["aigod_meta_get"] = HubError(code, "the predicate check failed")
        with caplog.at_level(logging.DEBUG, logger=logger):
            await happen(hub)
            await happen(hub)
    for code in (HubErrorCode.BRIDGE_UNAVAILABLE, HubErrorCode.GAME_REJECTED):
        prefix = f"bet {bet_id} could not be checked ({code})"
        assert [r.levelno for r in caplog.records if r.getMessage().startswith(prefix)] == [
            logging.WARNING,
            logging.DEBUG,
        ]
    assert settled_events(hub) == []
    assert view_of(hub, bet_id)["state"] == "active"


# --- restart --------------------------------------------------------------------------------


def restart_hub(hub, tmp_path, monkeypatch, bridge, config_dir):
    """A second hub on the same episode folder, with the same bet gods."""
    monkeypatch.setattr(rules_support, "GODS_TOML", BETS_GODS_TOML)
    monkeypatch.setattr(rules_support, "TOKENS", BETS_TOKENS)
    episode = Episode.open(episode_of(hub).path)
    return make_hub(tmp_path, monkeypatch, bridge, config_dir / "balance.toml", episode=episode)


async def test_open_bets_survive_a_restart_and_settle_once(
    hub, tmp_path, monkeypatch, bridge, config_dir
) -> None:
    bus = hub.container.get("event_bus")
    stale = await bus.publish_hub("king_killed", text="king_killed")
    directed = await propose(hub, to_god="mira")
    plain = await propose(hub)
    await accept(hub, plain, god="mira")

    restarted = restart_hub(hub, tmp_path, monkeypatch, bridge, config_dir)
    views = {row["bet_id"]: row for row in (await listed(restarted))["bets"]}
    assert views[plain]["state"] == "active"
    assert views[plain]["acceptor"] == "mira"
    assert views[directed]["state"] == "proposed"
    assert views[directed]["to_god"] == "mira"

    error = await fails(restarted, "nix", "bet_accept", {"bet_id": directed})
    assert "offered to" in error.message  # to_god survived the restart

    engine = restarted.container.get("rules_engine")
    await engine.dispatch_event(stale)  # queued before the acceptance
    assert settled_events(restarted) == []
    await happen(restarted)
    assert len(settled_events(restarted)) == 1
    assert await balance(restarted) == 110  # fresh start (100) + one payout of 10
    await engine.dispatch_event(stale)
    await happen(restarted, "city_destroyed")
    assert len(settled_events(restarted)) == 1  # a bet settles exactly once
    assert await balance(restarted) == 110
    # New ids continue where the old hub stopped.
    assert await propose(restarted) == "bet_3"


async def test_bet_settled_before_restart_is_never_paid_again(
    hub, tmp_path, monkeypatch, bridge, config_dir
) -> None:
    bet_id = await propose(hub)
    await accept(hub, bet_id)
    await happen(hub)
    assert await balance(hub) == 105

    restarted = restart_hub(hub, tmp_path, monkeypatch, bridge, config_dir)
    assert view_of(restarted, bet_id)["state"] == "won"
    await happen(restarted)
    await restarted.container.get("rules_engine").dispatch_year(21)
    assert await balance(restarted) == 100  # The new ledger starts at the configured balance.
    assert len([row for row in mana_rows(restarted) if row["kind"] == "bet_payout"]) == 1
    assert len(settled_events(restarted)) == 1


async def test_null_match_values_survive_a_restart(
    hub, tmp_path, monkeypatch, bridge, config_dir
) -> None:
    condition = {"event": {"type": "king_killed", "caused_by": None, "params.k": None}}
    bet_id = await propose(hub, condition=condition)
    await accept(hub, bet_id, god="mira")
    assert stored(hub)["bets"]["items"][bet_id]["bet"]["condition"] == condition

    restarted = restart_hub(hub, tmp_path, monkeypatch, bridge, config_dir)
    (row,) = (await listed(restarted))["bets"]
    assert row["condition"] == condition

    await happen(restarted, x=7)  # missing params.k does not match null
    assert settled_events(restarted) == []
    await happen(restarted, params={"k": None})  # caused_by is null by default
    assert [row["params"]["outcome"] for row in settled_events(restarted)] == ["won"]


async def test_an_invalid_saved_bet_is_skipped_not_fatal(
    hub, tmp_path, monkeypatch, bridge, config_dir, caplog
) -> None:
    await propose(hub)
    path = Path(episode_of(hub).path) / "rules.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["bets"]["items"]["bet_9"] = {"bet": {"bet_id": "bet_9"}}
    data["bets"]["items"]["bet_8"] = "garbage"
    path.write_text(json.dumps(data), encoding="utf-8")

    restarted = restart_hub(hub, tmp_path, monkeypatch, bridge, config_dir)
    rows = (await listed(restarted))["bets"]
    assert [row["bet_id"] for row in rows] == ["bet_1"]
    assert "invalid and was skipped" in caplog.text


# --- listing --------------------------------------------------------------------------------


async def test_bets_lists_all_bets_newest_first(hub) -> None:
    for _ in range(3):
        await propose(hub)
    await propose(hub, god="mira")
    result = await listed(hub, "watcher")
    assert [row["bet_id"] for row in result["bets"]] == ["bet_4", "bet_3", "bet_2", "bet_1"]
    assert (result["total"], result["has_more"]) == (4, False)
    # All bets are public: the proposer sees the other gods' bets too.
    assert {row["proposer"] for row in (await listed(hub, "ignis"))["bets"]} == {"ignis", "mira"}


async def test_bets_filters_by_state(hub) -> None:
    for _ in range(3):
        await propose(hub)
    await hub.container.get("rules_engine").dispatch_year(21)  # everything voids
    result = await listed(hub, state="void")
    assert result["total"] == 3
    assert result["has_more"] is False
    assert await listed(hub, state="proposed") == {"bets": [], "total": 0, "has_more": False}


async def test_bets_paginates(hub) -> None:
    for _ in range(3):
        await propose(hub)
    await propose(hub, god="mira")
    page = await listed(hub, limit=2, offset=0)
    assert [row["bet_id"] for row in page["bets"]] == ["bet_4", "bet_3"]
    assert (page["total"], page["has_more"]) == (4, True)
    page = await listed(hub, limit=2, offset=2)
    assert [row["bet_id"] for row in page["bets"]] == ["bet_2", "bet_1"]
    assert (page["total"], page["has_more"]) == (4, False)
    page = await listed(hub, limit=2, offset=4)
    assert (page["bets"], page["total"], page["has_more"]) == ([], 4, False)
