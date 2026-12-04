"""Reserve, commit, refund, cooldowns, grants, and the mana log. h06-mana item 3."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from pathlib import Path

import pytest
from mana_support import (
    BrokenModelWriter,
    CollectingBus,
    FailingBus,
    FailingWriter,
    FakeMonotonic,
    mana_lines,
)

from aigod.contracts.config import ManaPool
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.logs import ManaEntry
from aigod.core.episode import JsonlReader
from aigod.mana.ledger import SETTLED_MEMORY, ManaLedger


async def test_price_uses_the_tool_price_key(ledger: ManaLedger) -> None:
    assert ledger.price("ignis", "cast", {"power_id": "bless"}, price_key="power") == 5
    assert ledger.price("ignis", "cast", {"power_id": "meteorite"}, price_key="power") == 120
    assert ledger.price("ignis", "set_law", {}) == 20
    assert ledger.price("ignis", "world_overview", {}) == 0


async def test_reserve_commit_takes_the_mana_once(ledger: ManaLedger, mana_log: Path) -> None:
    reservation = await ledger.reserve("ignis", 20, "cast", ref_seq=7)
    assert await ledger.balance("ignis") == 80
    await ledger.commit(reservation)
    assert await ledger.balance("ignis") == 80
    assert len(mana_lines(mana_log)) == 1
    entry = ManaEntry.model_validate(mana_lines(mana_log)[0])
    assert (entry.god_id, entry.kind.value, entry.amount, entry.balance_after) == (
        "ignis",
        "reserve",
        20,
        80,
    )
    assert entry.ref_seq == 7
    assert entry.year is None


async def test_refund_returns_the_mana(ledger: ManaLedger, mana_log: Path) -> None:
    reservation = await ledger.reserve("ignis", 20, "cast")
    await ledger.refund(reservation)
    assert await ledger.balance("ignis") == 100
    lines = mana_lines(mana_log)
    assert [line["kind"] for line in lines] == ["reserve", "refund"]
    assert lines[1]["balance_after"] == 100


async def test_refund_after_commit_raises(ledger: ManaLedger) -> None:
    reservation = await ledger.reserve("ignis", 20, "cast")
    await ledger.commit(reservation)
    with pytest.raises(HubError) as raised:
        await ledger.refund(reservation)
    assert raised.value.code is HubErrorCode.BAD_ARGS
    assert raised.value.detail == {"state": "committed", "tool": "cast"}
    assert await ledger.balance("ignis") == 80


async def test_refund_twice_raises(ledger: ManaLedger) -> None:
    reservation = await ledger.reserve("ignis", 20, "cast")
    await ledger.refund(reservation)
    with pytest.raises(HubError) as raised:
        await ledger.refund(reservation)
    assert raised.value.code is HubErrorCode.BAD_ARGS
    assert await ledger.balance("ignis") == 100


async def test_commit_twice_raises(ledger: ManaLedger) -> None:
    reservation = await ledger.reserve("ignis", 20, "cast")
    await ledger.commit(reservation)
    with pytest.raises(HubError) as raised:
        await ledger.commit(reservation)
    assert raised.value.code is HubErrorCode.BAD_ARGS


async def test_an_unknown_reservation_raises_not_found(ledger: ManaLedger) -> None:
    for call in (ledger.commit, ledger.refund):
        with pytest.raises(HubError) as raised:
            await call("mana-does-not-exist")
        assert raised.value.code is HubErrorCode.NOT_FOUND


async def test_insufficient_mana_names_the_gap(ledger: ManaLedger, mana_log: Path) -> None:
    with pytest.raises(HubError) as raised:
        await ledger.reserve("ignis", 150, "cast", ref_seq=3)
    assert raised.value.code is HubErrorCode.INSUFFICIENT_MANA
    assert raised.value.detail == {"needed": 150, "balance": 100}
    assert await ledger.balance("ignis") == 100
    assert mana_lines(mana_log) == []


async def test_cooldown_blocks_the_same_tier(ledger: ManaLedger, monotonic: FakeMonotonic) -> None:
    await ledger.grant("ignis", 200, "grant")  # 100 -> 300 for two cataclysms
    assert ledger.price("ignis", "cast", {"power_id": "meteorite"}, price_key="power") == 120
    first = await ledger.reserve("ignis", 120, "cast")
    await ledger.commit(first)

    # Every retry prices first, as the pipeline does.
    price = {"power_id": "meteorite"}
    ledger.price("ignis", "cast", price, price_key="power")
    with pytest.raises(HubError) as raised:
        await ledger.reserve("ignis", 120, "cast")
    assert raised.value.code is HubErrorCode.COOLDOWN
    assert raised.value.detail == {"retry_after_s": 120, "tier": "cataclysm"}
    assert await ledger.balance("ignis") == 180

    monotonic.advance(60)
    ledger.price("ignis", "cast", price, price_key="power")
    with pytest.raises(HubError) as waiting:
        await ledger.reserve("ignis", 120, "cast")
    assert waiting.value.detail["retry_after_s"] == 60

    monotonic.advance(60)
    ledger.price("ignis", "cast", price, price_key="power")
    again = await ledger.reserve("ignis", 120, "cast")
    await ledger.commit(again)
    assert await ledger.balance("ignis") == 60


async def test_the_major_cooldown_is_thirty_seconds(
    ledger: ManaLedger, monotonic: FakeMonotonic
) -> None:
    price = {"power_id": "dragon"}
    assert ledger.price("ignis", "cast", price, price_key="power") == 50
    await ledger.reserve("ignis", 50, "cast")
    ledger.price("ignis", "cast", price, price_key="power")
    with pytest.raises(HubError) as raised:
        await ledger.reserve("ignis", 50, "cast")
    assert raised.value.detail == {"retry_after_s": 30, "tier": "major"}
    monotonic.advance(30)
    ledger.price("ignis", "cast", price, price_key="power")
    await ledger.reserve("ignis", 50, "cast")


async def test_a_free_tier_never_cools_down(ledger: ManaLedger) -> None:
    assert ledger.price("ignis", "world_overview", {}) == 0
    for _ in range(3):
        reservation = await ledger.reserve("ignis", 0, "world_overview")
        await ledger.commit(reservation)
    assert ledger.cooldowns_left("ignis") == {"major": 0, "cataclysm": 0}


async def test_a_cooldown_belongs_to_one_god(ledger: ManaLedger) -> None:
    ledger.price("ignis", "cast", {"power_id": "dragon"}, price_key="power")
    await ledger.reserve("ignis", 50, "cast")
    ledger.price("ignis", "cast", {"power_id": "dragon"}, price_key="power")
    with pytest.raises(HubError) as raised:
        await ledger.reserve("ignis", 50, "cast")
    assert raised.value.code is HubErrorCode.COOLDOWN
    # nix has its own major tier, and 50 mana to spend on it.
    ledger.price("nix", "cast", {"power_id": "dragon"}, price_key="power")
    await ledger.reserve("nix", 50, "cast")
    assert await ledger.balance("nix") == 0


async def test_cooldowns_left_counts_down_in_whole_seconds(
    ledger: ManaLedger, monotonic: FakeMonotonic
) -> None:
    assert ledger.cooldowns_left("ignis") == {"major": 0, "cataclysm": 0}
    ledger.price("ignis", "cast", {"power_id": "dragon"}, price_key="power")
    await ledger.reserve("ignis", 50, "cast")
    assert ledger.cooldowns_left("ignis") == {"major": 30, "cataclysm": 0}
    monotonic.advance(12.5)
    assert ledger.cooldowns_left("ignis") == {"major": 18, "cataclysm": 0}
    monotonic.advance(20)
    assert ledger.cooldowns_left("ignis") == {"major": 0, "cataclysm": 0}


async def test_the_human_is_free_and_gets_a_no_op_reservation(
    ledger: ManaLedger, mana_log: Path
) -> None:
    assert ledger.price("human", "cast", {"power_id": "meteorite"}, price_key="power") == 0
    reservation = await ledger.reserve("human", 0, "cast")
    await ledger.commit(reservation)
    assert await ledger.balance("human") == 0
    assert mana_lines(mana_log) == []


async def test_the_human_pays_when_human_uses_mana_is_on(
    make_ledger: Callable[..., ManaLedger], mana_log: Path
) -> None:
    pool = ManaPool(start=100, max=300, regen_per_year=10)
    ledger = make_ledger(human_uses_mana=True, human_pool=pool)
    assert ledger.price("human", "cast", {"power_id": "fire"}, price_key="power") == 20
    reservation = await ledger.reserve("human", 20, "cast")
    await ledger.commit(reservation)
    assert await ledger.balance("human") == 80
    assert mana_lines(mana_log)[0]["god_id"] == "human"


async def test_an_observer_has_no_mana(ledger: ManaLedger) -> None:
    assert await ledger.balance("watcher") == 0
    assert ledger.price("watcher", "cast", {"power_id": "fire"}, price_key="power") == 0
    reservation = await ledger.reserve("watcher", 0, "cast")
    await ledger.commit(reservation)
    assert await ledger.balance("watcher") == 0


async def test_a_god_without_a_pool_is_free(ledger: ManaLedger) -> None:
    assert await ledger.balance("ash") == 0
    assert ledger.price("ash", "cast", {"power_id": "fire"}, price_key="power") == 0
    assert await ledger.status("ash") == {
        "balance": 0,
        "max": 0,
        "regen_per_year": 0,
        "cooldowns": {"major": 0, "cataclysm": 0},
    }


async def test_an_unknown_god_raises_not_found(ledger: ManaLedger) -> None:
    with pytest.raises(HubError) as raised:
        await ledger.balance("nobody")
    assert raised.value.code is HubErrorCode.NOT_FOUND


async def test_grant_stops_at_the_maximum(ledger: ManaLedger, mana_log: Path) -> None:
    await ledger.grant("ignis", 500, "grant")
    assert await ledger.balance("ignis") == 300
    await ledger.grant("ignis", 40, "grant")
    assert await ledger.balance("ignis") == 300
    line = mana_lines(mana_log)[0]
    assert (line["kind"], line["amount"], line["balance_after"]) == ("grant", 200, 300)


async def test_a_bad_grant_raises(ledger: ManaLedger) -> None:
    with pytest.raises(HubError) as negative:
        await ledger.grant("ignis", -5, "grant")
    assert negative.value.code is HubErrorCode.BAD_ARGS
    with pytest.raises(HubError) as unknown_kind:
        await ledger.grant("ignis", 5, "not_a_kind")
    assert unknown_kind.value.code is HubErrorCode.BAD_ARGS


async def test_every_change_publishes_mana_changed(
    make_ledger: Callable[..., ManaLedger],
) -> None:
    bus = CollectingBus()
    ledger = make_ledger(bus=bus)
    reservation = await ledger.reserve("ignis", 20, "cast", ref_seq=4)
    await ledger.commit(reservation)
    await ledger.grant("nix", 5, "grant")

    assert [event.type for event in bus.events] == ["mana_changed", "mana_changed"]
    first = bus.events[0]
    assert first.source.value == "hub"
    assert first.caused_by == "ignis"
    assert first.params == {
        "god_id": "ignis",
        "kind": "reserve",
        "amount": 20,
        "balance_after": 80,
    }
    assert "20" in first.text


async def test_a_broken_bus_does_not_block_a_spend(
    make_ledger: Callable[..., ManaLedger],
) -> None:
    ledger = make_ledger(bus=FailingBus())
    reservation = await ledger.reserve("ignis", 20, "cast")
    await ledger.commit(reservation)
    assert await ledger.balance("ignis") == 80


async def test_the_log_reads_back_as_mana_entries(ledger: ManaLedger, mana_log: Path) -> None:
    first = await ledger.reserve("ignis", 20, "cast")
    await ledger.commit(first)
    await ledger.grant("nix", 5, "grant")
    entries = list(JsonlReader(mana_log, ManaEntry))
    assert [(entry.god_id, entry.kind.value) for entry in entries] == [
        ("ignis", "reserve"),
        ("nix", "grant"),
    ]
    assert entries[0].wall_time.year == 2026


async def test_two_tasks_cannot_spend_the_same_mana(ledger: ManaLedger) -> None:
    async def spend() -> str:
        return await ledger.reserve("ignis", 60, "cast")

    outcomes = await asyncio.gather(spend(), spend(), return_exceptions=True)
    reserved = [outcome for outcome in outcomes if isinstance(outcome, str)]
    failures = [outcome for outcome in outcomes if isinstance(outcome, HubError)]
    assert len(reserved) == 1
    assert len(failures) == 1
    assert failures[0].code is HubErrorCode.INSUFFICIENT_MANA
    assert await ledger.balance("ignis") == 40


async def test_a_ledger_without_a_log_or_bus_still_works(
    make_ledger: Callable[..., ManaLedger],
) -> None:
    ledger = make_ledger(writer=None, bus=None, clock=None)
    reservation = await ledger.reserve("ignis", 20, "cast")
    await ledger.commit(reservation)
    assert await ledger.balance("ignis") == 80


async def test_status_reports_the_pool(ledger: ManaLedger) -> None:
    assert await ledger.status("ignis") == {
        "balance": 100,
        "max": 300,
        "regen_per_year": 10,
        "cooldowns": {"major": 0, "cataclysm": 0},
    }


async def test_a_tier_follows_its_amount_not_the_last_price(
    ledger: ManaLedger, monotonic: FakeMonotonic
) -> None:
    """Two calls for one god and tool interleave: each reserve takes its own tier."""
    await ledger.grant("ignis", 200, "grant")  # 100 -> 300
    assert ledger.price("ignis", "cast", {"power_id": "dragon"}, price_key="power") == 50
    assert ledger.price("ignis", "cast", {"power_id": "meteorite"}, price_key="power") == 120

    # Reserved in the reverse order of the prices.
    cataclysm = await ledger.reserve("ignis", 120, "cast")
    await ledger.commit(cataclysm)
    assert ledger.cooldowns_left("ignis") == {"major": 0, "cataclysm": 120}

    major = await ledger.reserve("ignis", 50, "cast")
    await ledger.commit(major)
    assert ledger.cooldowns_left("ignis") == {"major": 30, "cataclysm": 120}
    assert await ledger.balance("ignis") == 130
    assert monotonic.now == 0.0


async def test_quote_leaves_the_remembered_tier_alone(
    ledger: ManaLedger, monotonic: FakeMonotonic
) -> None:
    assert ledger.price("ignis", "cast", {"power_id": "dragon"}, price_key="power") == 50
    # A quote is what mana_status uses: same price, no memory.
    assert ledger.quote("ignis", "cast", {"power_id": "meteorite"}, price_key="power") == 120
    await ledger.reserve("ignis", 50, "cast")
    assert ledger.cooldowns_left("ignis") == {"major": 30, "cataclysm": 0}


async def test_a_failed_log_write_does_not_lose_mana(
    make_ledger: Callable[..., ManaLedger], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING)
    ledger = make_ledger(writer=FailingWriter())
    reservation = await ledger.reserve("ignis", 20, "cast")
    assert await ledger.balance("ignis") == 80
    await ledger.refund(reservation)  # the reservation exists, so the mana comes back
    assert await ledger.balance("ignis") == 100
    assert "mana.jsonl line dropped" in caplog.text


async def test_a_refund_gives_the_cooldown_back(
    ledger: ManaLedger, monotonic: FakeMonotonic
) -> None:
    await ledger.grant("ignis", 200, "grant")
    price = {"power_id": "meteorite"}
    ledger.price("ignis", "cast", price, price_key="power")
    reservation = await ledger.reserve("ignis", 120, "cast")
    assert ledger.cooldowns_left("ignis")["cataclysm"] == 120
    await ledger.refund(reservation)
    assert ledger.cooldowns_left("ignis")["cataclysm"] == 0
    # The failed call costs nothing, so the god may cast again at once.
    ledger.price("ignis", "cast", price, price_key="power")
    again = await ledger.reserve("ignis", 120, "cast")
    await ledger.commit(again)


async def test_a_refund_leaves_another_tier_cooling(ledger: ManaLedger) -> None:
    ledger.price("ignis", "cast", {"power_id": "dragon"}, price_key="power")
    await ledger.reserve("ignis", 50, "cast")  # major: 30 s, stays
    ledger.price("ignis", "cast", {"power_id": "meteorite"}, price_key="power")
    later = await ledger.reserve("ignis", 40, "cast")
    await ledger.refund(later)
    assert ledger.cooldowns_left("ignis") == {"major": 30, "cataclysm": 0}


async def test_a_refund_logs_the_mana_actually_credited(ledger: ManaLedger, mana_log: Path) -> None:
    reservation = await ledger.reserve("ignis", 20, "cast", ref_seq=9)
    await ledger.grant("ignis", 215, "grant")  # 80 -> 295, five short of the maximum
    await ledger.refund(reservation)  # capped at 300: only 5 come back
    line = mana_lines(mana_log)[-1]
    assert (line["kind"], line["amount"], line["ref_seq"]) == ("refund", 5, 9)
    assert await ledger.balance("ignis") == 300


async def test_commit_writes_no_mana_entry(ledger: ManaLedger, mana_log: Path) -> None:
    reservation = await ledger.reserve("ignis", 20, "cast")
    assert len(mana_lines(mana_log)) == 1
    await ledger.commit(reservation)
    assert [line["kind"] for line in mana_lines(mana_log)] == ["reserve"]


async def test_settled_reservations_are_dropped(ledger: ManaLedger) -> None:
    reservation = await ledger.reserve("ignis", 0, "cast")
    await ledger.commit(reservation)
    assert ledger.open_reservations() == 0
    assert ledger.settled_ids() == 1
    with pytest.raises(HubError) as raised:
        await ledger.commit(reservation)
    assert raised.value.code is HubErrorCode.BAD_ARGS
    assert raised.value.detail == {"state": "committed", "tool": "cast"}


async def test_the_settled_memory_is_bounded(ledger: ManaLedger) -> None:
    settled = ledger.settled_ids()
    assert settled == 0
    ids = []
    for _ in range(SETTLED_MEMORY + 5):
        reservation = await ledger.reserve("ignis", 0, "cast")
        ids.append(reservation)
        await ledger.commit(reservation)
    assert ledger.settled_ids() == SETTLED_MEMORY
    assert ledger.open_reservations() == 0
    with pytest.raises(HubError) as forgotten:
        await ledger.commit(ids[0])
    assert forgotten.value.code is HubErrorCode.NOT_FOUND
    with pytest.raises(HubError) as recent:
        await ledger.commit(ids[-1])
    assert recent.value.code is HubErrorCode.BAD_ARGS


async def test_an_unreadable_line_does_not_lose_mana(
    make_ledger: Callable[..., ManaLedger], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING)
    ledger = make_ledger(writer=BrokenModelWriter())
    await ledger.grant("ignis", 10, "grant")
    assert await ledger.balance("ignis") == 110
    assert "mana.jsonl line dropped" in caplog.text
