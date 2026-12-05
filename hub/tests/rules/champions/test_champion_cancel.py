"""A confirmed champion rename must settle as a paid action."""

import asyncio
import logging

from champions_support import IGNIS_ACTOR, balance, call, decisions, mana_rows, manager, stored

from aigod.contracts.errors import HubError, HubErrorCode

NAMING = {"actor_id": IGNIS_ACTOR, "title": "the Bold"}


def assert_naming_committed(hub, result) -> None:
    assert result["actor_id"] == IGNIS_ACTOR
    assert result["name"] == "Cael, the Bold"
    assert stored(hub)["champions"]["gods"]["ignis"]["name"] == result["name"]
    assert [row["kind"] for row in mana_rows(hub)] == ["reserve"]
    (decision,) = decisions(hub)
    assert decision["ok"] and decision["cost"] == 50
    assert hub.container.get("mana_ledger").open_reservations() == 0


async def test_cancel_during_rename_clears_cancel_count_and_commits(
    hub, bridge, monkeypatch, caplog
) -> None:
    entered = asyncio.Event()
    release = asyncio.Event()
    original = bridge.call

    async def pause_rename(name, args=None):
        if name == "aigod_actor_set":
            entered.set()
            await release.wait()
        return await original(name, args)

    async def name_and_check_cancellation():
        result = await call(hub, "ignis", "name_champion", NAMING)
        return result, asyncio.current_task().cancelling()

    caplog.set_level(logging.INFO, logger="aigod.rules.champions.manager")
    monkeypatch.setattr(bridge, "call", pause_rename)
    naming = asyncio.create_task(name_and_check_cancellation())
    try:
        await asyncio.wait_for(entered.wait(), timeout=5)
        naming.cancel()
        await asyncio.sleep(0)
    finally:
        release.set()
        result, cancelling = await naming

    assert_naming_committed(hub, result)
    assert await balance(hub) == 50
    assert cancelling == 0
    infos = [
        record
        for record in caplog.records
        if record.name == "aigod.rules.champions.manager" and record.levelno == logging.INFO
    ]
    assert len(infos) == 1 and "cancel" in infos[0].getMessage().lower()


async def test_recheck_failure_after_rename_logs_warning_and_commits(
    hub, fake_world, monkeypatch, caplog
) -> None:
    champion_manager = manager(hub)
    original = champion_manager._check_may_name
    reason = "post-rename check refused"

    def reject_recheck(god_id, actor_id, year, *, owns_claim=False):
        if owns_claim:
            assert fake_world.actor(actor_id).name == "Cael, the Bold"
            raise HubError(HubErrorCode.GAME_REJECTED, reason)
        original(god_id, actor_id, year)

    monkeypatch.setattr(champion_manager, "_check_may_name", reject_recheck)
    result = await call(hub, "ignis", "name_champion", NAMING)

    assert_naming_committed(hub, result)
    assert await balance(hub) == 50
    assert any(
        record.levelno == logging.WARNING and reason in record.getMessage()
        for record in caplog.records
    )
