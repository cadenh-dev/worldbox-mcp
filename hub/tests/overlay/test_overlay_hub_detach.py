"""Tests that detaching a page from OverlayHub leaves no writer task running."""

from __future__ import annotations

import asyncio
from typing import Any

from aigod.contracts.overlay import OverlayMessage, OverlayPage, SubtitleMessage
from aigod.overlay.sink import OverlayHub


class _FakeSocket:
    def __init__(self, *, gate: asyncio.Event | None = None) -> None:
        self.sent: list[dict[str, Any]] = []
        self.closed_codes: list[int] = []
        self.gate = gate
        self.send_started = asyncio.Event()

    async def send_json(self, data: dict[str, Any]) -> None:
        self.send_started.set()
        if self.gate is not None:
            await self.gate.wait()
        self.sent.append(data)

    async def close(self, code: int = 1000) -> None:
        self.closed_codes.append(code)


def _subtitle(text: str) -> OverlayMessage:
    return OverlayMessage(SubtitleMessage(type="subtitle", text=text, duration_s=1.0))


async def test_detach_idle_page_leaves_no_writer_task() -> None:
    hub = OverlayHub()
    sock = _FakeSocket()
    before = set(asyncio.all_tasks())

    await hub.attach(sock, OverlayPage.overlay)  # type: ignore[arg-type]
    attached_tasks = set(asyncio.all_tasks()) - before
    assert len(attached_tasks) == 1
    writer_task = next(iter(attached_tasks))
    assert not writer_task.done()

    await hub.detach(sock)  # type: ignore[arg-type]
    await asyncio.sleep(0)

    assert writer_task.done()
    assert hub.connection_count == 0
    assert set(asyncio.all_tasks()) - before == set()

    # Detaching a second time is a safe no-op.
    await hub.detach(sock)  # type: ignore[arg-type]
    await hub.aclose()


async def test_detach_blocked_writer_cancels_and_leaves_no_writer_task() -> None:
    hub = OverlayHub()
    gate = asyncio.Event()
    sock = _FakeSocket(gate=gate)
    before = set(asyncio.all_tasks())

    await hub.attach(sock, OverlayPage.overlay)  # type: ignore[arg-type]
    attached_tasks = set(asyncio.all_tasks()) - before
    assert len(attached_tasks) == 1
    writer_task = next(iter(attached_tasks))

    await hub.send(_subtitle("blocked"))
    await sock.send_started.wait()

    await hub.detach(sock)  # type: ignore[arg-type]
    await asyncio.sleep(0)

    assert writer_task.done()
    assert hub.connection_count == 0
    assert set(asyncio.all_tasks()) - before == set()
    await hub.aclose()
