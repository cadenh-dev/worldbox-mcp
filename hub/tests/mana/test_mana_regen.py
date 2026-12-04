"""Yearly regeneration: the baseline, the cap, and the polling task. h06-mana item 4."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

import pytest
from fakes.client import FakeBridgeClient
from fakes.fake_world import FakeWorld
from mana_support import StubBridge, mana_lines, wait_until

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.gods.registry import GodRegistry
from aigod.mana.ledger import ManaLedger
from aigod.mana.regen import regen_forever, regen_once


async def test_the_first_poll_only_sets_the_baseline(
    ledger: ManaLedger, bridge: FakeBridgeClient
) -> None:
    assert await regen_once(ledger, bridge) == 0
    assert await ledger.balance("ignis") == 100
    assert ledger.year() is not None


async def test_a_new_year_pays_regen(
    ledger: ManaLedger, bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    await regen_once(ledger, bridge)
    fake_world.advance(1)
    assert await regen_once(ledger, bridge) == 1
    assert await ledger.balance("ignis") == 110
    assert await ledger.balance("nix") == 60  # 50 + 10, capped at 60


async def test_each_year_pays_once(
    ledger: ManaLedger, bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    await regen_once(ledger, bridge)
    fake_world.advance(1)
    await regen_once(ledger, bridge)
    assert await regen_once(ledger, bridge) == 0
    assert await ledger.balance("ignis") == 110


async def test_several_years_at_once_pay_once_each(
    ledger: ManaLedger, bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    await regen_once(ledger, bridge)
    fake_world.advance(3)
    assert await regen_once(ledger, bridge) == 3
    assert await ledger.balance("ignis") == 130


async def test_regen_stops_at_the_maximum(
    ledger: ManaLedger, bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    await regen_once(ledger, bridge)
    fake_world.advance(5)
    await regen_once(ledger, bridge)
    assert await ledger.balance("nix") == 60  # 50 + 50, capped at 60
    assert await ledger.balance("ignis") == 150


async def test_a_god_without_a_pool_never_regens(
    ledger: ManaLedger, bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    await regen_once(ledger, bridge)
    fake_world.advance(2)
    await regen_once(ledger, bridge)
    assert await ledger.balance("ash") == 0


async def test_a_disabled_god_does_not_regen(
    ledger: ManaLedger, bridge: FakeBridgeClient, fake_world: FakeWorld, registry: GodRegistry
) -> None:
    registry.disable("ignis")
    await regen_once(ledger, bridge)
    fake_world.advance(1)
    await regen_once(ledger, bridge)
    assert await ledger.balance("ignis") == 100
    assert await ledger.balance("nix") == 60


async def test_a_year_going_back_resets_the_baseline(ledger: ManaLedger) -> None:
    assert await ledger.observe_year(10) == 0
    assert await ledger.observe_year(10) == 0
    assert await ledger.observe_year(3) == 0  # a new world started earlier
    assert await ledger.observe_year(4) == 1
    assert await ledger.balance("ignis") == 110


async def test_a_world_that_is_not_ready_is_not_an_error(ledger: ManaLedger) -> None:
    failure = HubError(HubErrorCode.GAME_REJECTED, "no world loaded")
    assert await regen_once(ledger, StubBridge({"aigod_world_time": failure})) == 0
    assert await regen_once(ledger, StubBridge({})) == 0
    assert (
        await regen_once(ledger, StubBridge({"aigod_world_time": lambda _a: {"year": None}})) == 0
    )
    assert await ledger.balance("ignis") == 100


async def test_regen_appends_a_mana_entry(
    ledger: ManaLedger, bridge: FakeBridgeClient, fake_world: FakeWorld, mana_log: Path
) -> None:
    await regen_once(ledger, bridge)
    fake_world.advance(1)
    await regen_once(ledger, bridge)
    lines = mana_lines(mana_log)
    assert [(line["god_id"], line["kind"], line["amount"]) for line in lines] == [
        ("ignis", "regen", 10),
        ("nix", "regen", 10),
    ]
    assert lines[0]["balance_after"] == 110
    assert lines[0]["year"] == ledger.year()


async def test_the_task_polls_until_it_is_cancelled(
    ledger: ManaLedger, bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    task = asyncio.create_task(regen_forever(ledger, bridge, interval_s=0.01))
    try:
        await wait_until(lambda: ledger.year() is not None)
        fake_world.advance(1)
        await wait_until(lambda: ledger.collected_balance("ignis") == 110)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


async def test_a_missing_world_restarts_the_baseline(
    ledger: ManaLedger, bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    await regen_once(ledger, bridge)
    assert ledger.year() == fake_world.year

    fake_world.age_id = ""  # no playable world: the bridge answers GAME_REJECTED
    fake_world.advance(5)
    assert await regen_once(ledger, bridge) == 0
    assert ledger.year() is None

    fake_world.age_id = "age_hope"  # the world loads again, five years later
    assert await regen_once(ledger, bridge) == 0
    assert await ledger.balance("ignis") == 100  # no payment for the gap
    fake_world.advance(1)
    assert await regen_once(ledger, bridge) == 1
    assert await ledger.balance("ignis") == 110


async def test_the_task_survives_a_failed_poll(
    ledger: ManaLedger, fake_world: FakeWorld, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING)
    calls = {"n": 0}

    class FlakyBridge:
        async def call(self, _name: str, _args: dict[str, object]) -> dict[str, object]:
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("the bridge hiccuped")
            return {"year": fake_world.year, "game_time": 0.0}

        async def health(self) -> dict[str, object]:
            return {}

    task = asyncio.create_task(regen_forever(ledger, FlakyBridge(), interval_s=0.01))
    try:
        await wait_until(lambda: ledger.year() is not None)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert "regen poll failed (RuntimeError)" in caplog.text
