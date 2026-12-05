"""Refund settlement when the mana journal write is cancelled."""

import asyncio

import pytest

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.logs import ManaKind


async def test_cancelled_refund_settles_before_writing(make_ledger) -> None:
    entered = asyncio.Event()

    class BlockingWriter:
        async def append(self, entry) -> None:
            if entry.kind == ManaKind.refund:
                entered.set()
                await asyncio.Future()

    ledger = make_ledger(writer=BlockingWriter())
    start = await ledger.balance("ignis")
    reservation = await ledger.reserve("ignis", 50, "start_war")
    refund = asyncio.create_task(ledger.refund(reservation))
    try:
        await asyncio.wait_for(entered.wait(), timeout=5)
    finally:
        refund.cancel()
        with pytest.raises(asyncio.CancelledError):
            await refund

    assert await ledger.balance("ignis") == start
    assert ledger.open_reservations() == 0
    with pytest.raises(HubError) as error:
        await ledger.refund(reservation)
    assert error.value.code == HubErrorCode.BAD_ARGS
    assert await ledger.balance("ignis") == start
    # The cancelled refund also releases the major-tier cooldown.
    retry = await ledger.reserve("ignis", 50, "start_war")
    await ledger.commit(retry)
