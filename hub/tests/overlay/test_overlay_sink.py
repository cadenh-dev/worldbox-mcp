"""Tests for OverlayHub per-socket queues, coalescing, pruning, and shutdown."""

from __future__ import annotations

import asyncio
from typing import Any

from aigod.contracts.overlay import (
    ClearMessage,
    GodStateMessage,
    OverlayGod,
    OverlayMessage,
    OverlayPage,
    SubtitleMessage,
)
from aigod.overlay.sink import OVERFLOW_CLOSE, SHUTDOWN_CLOSE, OverlayHub


class FakeSocket:
    """In-memory WebSocket test double with optional blocking, failure, or delay."""

    def __init__(
        self,
        *,
        gate: asyncio.Event | None = None,
        fail_after: int | None = None,
    ) -> None:
        self.sent: list[dict[str, Any]] = []
        self.closed_codes: list[int] = []
        self.gate = gate
        self.fail_after = fail_after
        self.send_started = asyncio.Event()

    async def send_json(self, data: dict[str, Any]) -> None:
        self.send_started.set()
        if self.gate is not None:
            await self.gate.wait()
        if self.fail_after is not None and len(self.sent) >= self.fail_after:
            raise RuntimeError("socket write failed")
        self.sent.append(data)

    async def close(self, code: int = 1000) -> None:
        self.closed_codes.append(code)


def _god_state(mana: int) -> OverlayMessage:
    return OverlayMessage(
        GodStateMessage(
            type="god_state",
            gods=[
                OverlayGod(
                    god_id="ignis",
                    name="Ignis",
                    color_hex="#E8572A",
                    mana=mana,
                    mana_max=300,
                    patron_kingdom_id=None,
                    portrait_urls={},
                )
            ],
        )
    )


def _subtitle(text: str) -> OverlayMessage:
    return OverlayMessage(SubtitleMessage(type="subtitle", text=text, duration_s=1.0))


async def _wait_until(predicate, limit_s: float = 1.0) -> None:
    deadline = asyncio.get_running_loop().time() + limit_s
    while not predicate():
        if asyncio.get_running_loop().time() > deadline:
            raise TimeoutError("condition not met in time")
        await asyncio.sleep(0.005)


async def test_never_draining_socket_does_not_stall_fast_socket() -> None:
    hub = OverlayHub(queue_size=4, overflow_limit=4, send_timeout_s=5.0)
    blocked_gate = asyncio.Event()
    slow = FakeSocket(gate=blocked_gate)
    fast = FakeSocket()
    await hub.attach(slow, OverlayPage.overlay)  # type: ignore[arg-type]
    await hub.attach(fast, OverlayPage.overlay)  # type: ignore[arg-type]
    try:
        await hub.send(_subtitle("msg-0"))
        await slow.send_started.wait()
        for idx in range(1, 12):
            await asyncio.wait_for(hub.send(_subtitle(f"msg-{idx}")), timeout=0.1)
            await asyncio.sleep(0)
        await _wait_until(lambda: len(fast.sent) == 12)
        await _wait_until(lambda: slow.closed_codes == [OVERFLOW_CLOSE])
        assert [item["text"] for item in fast.sent] == [f"msg-{idx}" for idx in range(12)]
        assert hub.connection_count == 1
    finally:
        blocked_gate.set()
        await hub.aclose()


async def test_slow_writer_timeout_closes_1013_and_prunes() -> None:
    hub = OverlayHub(queue_size=4, send_timeout_s=0.05)
    gate = asyncio.Event()
    slow = FakeSocket(gate=gate)
    fast = FakeSocket()
    await hub.attach(slow, OverlayPage.overlay)  # type: ignore[arg-type]
    await hub.attach(fast, OverlayPage.overlay)  # type: ignore[arg-type]
    try:
        await hub.send(_subtitle("hello"))
        await _wait_until(lambda: len(fast.sent) == 1)
        await _wait_until(lambda: slow.closed_codes == [OVERFLOW_CLOSE])
        assert hub.connection_count == 1
    finally:
        gate.set()
        await hub.aclose()


async def test_raising_socket_is_pruned() -> None:
    hub = OverlayHub()
    broken = FakeSocket(fail_after=0)
    healthy = FakeSocket()
    await hub.attach(broken, OverlayPage.overlay)  # type: ignore[arg-type]
    await hub.attach(healthy, OverlayPage.overlay)  # type: ignore[arg-type]
    try:
        await hub.send(_subtitle("first"))
        await _wait_until(lambda: hub.connection_count == 1)
        await hub.send(_subtitle("second"))
        await _wait_until(lambda: len(healthy.sent) == 2)
        assert broken.sent == []
        assert [msg["text"] for msg in healthy.sent] == ["first", "second"]
    finally:
        await hub.aclose()


async def test_god_state_is_coalesced_and_replay_preserves_order() -> None:
    hub = OverlayHub(queue_size=4)
    gate = asyncio.Event()
    sock = FakeSocket(gate=gate)
    await hub.attach(sock, OverlayPage.overlay)  # type: ignore[arg-type]
    try:
        # First item enters send_json and blocks on gate; remaining items sit in queue.
        await hub.send(_subtitle("blocker"))
        await sock.send_started.wait()
        await hub.send(_god_state(10))
        await hub.send(_subtitle("mid"))
        await hub.send(_god_state(20))
        await hub.send(_god_state(30))
        gate.set()
        await _wait_until(lambda: len(sock.sent) == 3)
        assert [item["type"] for item in sock.sent] == ["subtitle", "subtitle", "god_state"]
        assert sock.sent[2]["gods"][0]["mana"] == 30
    finally:
        await hub.aclose()


async def test_replay_of_last_god_state_precedes_later_sends() -> None:
    hub = OverlayHub()
    await hub.send(_god_state(77))
    late = FakeSocket()
    await hub.attach(late, OverlayPage.tree)  # type: ignore[arg-type]
    await hub.send(OverlayMessage(ClearMessage(type="clear", what="all")))
    try:
        await _wait_until(lambda: len(late.sent) == 2)
        assert late.sent[0]["type"] == "god_state"
        assert late.sent[0]["gods"][0]["mana"] == 77
        assert late.sent[1]["type"] == "clear"
    finally:
        await hub.aclose()


async def test_aclose_closes_all_sockets_with_1001_and_clears_sets() -> None:
    hub = OverlayHub()
    overlay_sock = FakeSocket()
    tree_sock = FakeSocket()
    await hub.attach(overlay_sock, OverlayPage.overlay)  # type: ignore[arg-type]
    await hub.attach(tree_sock, OverlayPage.tree)  # type: ignore[arg-type]
    assert hub.connection_count == 2
    await hub.aclose()
    assert hub.connection_count == 0
    assert overlay_sock.closed_codes == [SHUTDOWN_CLOSE]
    assert tree_sock.closed_codes == [SHUTDOWN_CLOSE]
