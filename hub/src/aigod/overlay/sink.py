"""Fan-out of overlay messages to connected pages."""

from __future__ import annotations

import asyncio
from collections import deque
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any

from starlette.websockets import WebSocket

from aigod.contracts.overlay import GodStateMessage, OverlayMessage, OverlayPage

DEFAULT_QUEUE_SIZE = 64
DEFAULT_SEND_TIMEOUT_S = 5.0
OVERFLOW_CLOSE = 1013
SHUTDOWN_CLOSE = 1001
CLOSE_TIMEOUT_S = 1.0


@dataclass(frozen=True, slots=True)
class _QueuedItem:
    payload: dict[str, Any]
    is_god_state: bool


@dataclass(slots=True, eq=False)
class _Client:
    websocket: WebSocket
    page: OverlayPage
    queue: deque[_QueuedItem] = field(default_factory=deque)
    wake: asyncio.Event = field(default_factory=asyncio.Event)
    writer: asyncio.Task[None] | None = None
    overflow_count: int = 0
    closed: bool = False


class OverlayHub:
    """`OverlaySink` that keeps pages grouped by the `hello` page kind.

    `send` delivers to every connected page. `broadcast` delivers to one kind.
    Each socket gets a bounded queue and its own writer task so a slow or dead
    socket never stalls other pages. The latest `god_state` is coalesced in the
    queue and replayed through the queue when a page finishes `hello`.
    """

    def __init__(
        self,
        *,
        queue_size: int = DEFAULT_QUEUE_SIZE,
        send_timeout_s: float = DEFAULT_SEND_TIMEOUT_S,
        overflow_limit: int | None = None,
    ) -> None:
        if queue_size < 1:
            raise ValueError("queue_size must be >= 1")
        limit = queue_size if overflow_limit is None else overflow_limit
        if limit < 1:
            raise ValueError("overflow_limit must be >= 1")
        if send_timeout_s <= 0:
            raise ValueError("send_timeout_s must be > 0")
        self._queue_size = queue_size
        self._send_timeout_s = send_timeout_s
        self._overflow_limit = limit
        self._pages: dict[OverlayPage, set[_Client]] = {page: set() for page in OverlayPage}
        self._clients: dict[WebSocket, _Client] = {}
        self._closing: set[asyncio.Task[None]] = set()
        self._last_god_state: GodStateMessage | None = None
        self._closed = False
        self._changed = asyncio.Condition()

    @property
    def last_god_state(self) -> GodStateMessage | None:
        """The latest `god_state` sent through this hub, if any."""
        return self._last_god_state

    @property
    def connection_count(self) -> int:
        """Connected pages. Read it while holding the hub lock, or accept a race."""
        return len(self._clients)

    async def wait_for_pages(self, count: int) -> None:
        """Wait until at least `count` pages have finished `hello`."""
        async with self._changed:
            await self._changed.wait_for(lambda: self.connection_count >= count)

    async def attach(self, websocket: WebSocket, page: OverlayPage) -> None:
        """Remember a page that already sent a valid `hello`, and replay `god_state`."""
        async with self._changed:
            if self._closed:
                closed_now = True
                client = None
            else:
                closed_now = False
                client = _Client(websocket=websocket, page=page)
                self._clients[websocket] = client
                self._pages[page].add(client)
                client.writer = asyncio.create_task(self._write_loop(client))
                if self._last_god_state is not None:
                    self._enqueue_locked(
                        client,
                        _payload(OverlayMessage(self._last_god_state)),
                        is_god_state=True,
                    )
                self._changed.notify_all()
        if closed_now:
            await _close_quietly(websocket, SHUTDOWN_CLOSE)

    async def detach(self, websocket: WebSocket) -> None:
        """Forget a page and stop its writer. Safe to call more than once."""
        async with self._changed:
            client = self._clients.pop(websocket, None)
            if client is not None:
                self._pages[client.page].discard(client)
                client.closed = True
                client.wake.set()
                self._changed.notify_all()
        if client is not None and client.writer is not None:
            client.writer.cancel()
            with suppress(BaseException):
                await client.writer

    async def send(self, message: OverlayMessage) -> None:
        """Broadcast `message` to every connected page."""
        await self._emit(message, None)

    async def broadcast(self, message: OverlayMessage, page: OverlayPage) -> None:
        """Broadcast `message` to pages of one kind."""
        await self._emit(message, page)

    async def aclose(self) -> None:
        """Close all connected pages with 1001, cancel writers, and clear state."""
        async with self._changed:
            self._closed = True
            clients = list(self._clients.values())
            self._clients.clear()
            for group in self._pages.values():
                group.clear()
            for client in clients:
                client.closed = True
                client.wake.set()
            closing = list(self._closing)
            self._changed.notify_all()

        writers: list[asyncio.Task[None]] = []
        for client in clients:
            if client.writer is not None:
                client.writer.cancel()
                writers.append(client.writer)
        if writers:
            await asyncio.gather(*writers, return_exceptions=True)
        if closing:
            await asyncio.gather(*closing, return_exceptions=True)
        if clients:
            await asyncio.gather(
                *(_close_quietly(client.websocket, SHUTDOWN_CLOSE) for client in clients),
                return_exceptions=True,
            )

    async def _emit(self, message: OverlayMessage, page: OverlayPage | None) -> None:
        payload = _payload(message)
        is_god_state = isinstance(message.root, GodStateMessage)
        async with self._changed:
            if self._closed:
                return
            if is_god_state:
                self._last_god_state = message.root
            if page is None:
                targets = list(self._clients.values())
            else:
                targets = list(self._pages[page])
            for client in targets:
                self._enqueue_locked(client, payload, is_god_state=is_god_state)

    def _enqueue_locked(
        self,
        client: _Client,
        payload: dict[str, Any],
        *,
        is_god_state: bool,
    ) -> None:
        if client.closed:
            return
        if is_god_state:
            filtered = [item for item in client.queue if not item.is_god_state]
            if len(filtered) < len(client.queue):
                client.queue = deque(filtered)
                client.queue.append(_QueuedItem(payload=payload, is_god_state=True))
                client.wake.set()
                return
        if len(client.queue) >= self._queue_size:
            client.queue.popleft()
            client.overflow_count += 1
            if client.overflow_count >= self._overflow_limit:
                self._trigger_overflow_locked(client)
                return
        client.queue.append(_QueuedItem(payload=payload, is_god_state=is_god_state))
        client.wake.set()

    def _trigger_overflow_locked(self, client: _Client) -> None:
        self._clients.pop(client.websocket, None)
        self._pages[client.page].discard(client)
        client.closed = True
        client.wake.set()
        self._changed.notify_all()
        task = asyncio.create_task(self._close_overflow(client))
        self._closing.add(task)
        task.add_done_callback(self._closing.discard)

    async def _close_overflow(self, client: _Client) -> None:
        if client.writer is not None:
            client.writer.cancel()
            with suppress(BaseException):
                await client.writer
        await _close_quietly(client.websocket, OVERFLOW_CLOSE)

    async def _pop_or_wait(self, client: _Client) -> _QueuedItem | None:
        while True:
            async with self._changed:
                if client.closed:
                    return None
                if client.queue:
                    return client.queue.popleft()
                client.wake.clear()
            await client.wake.wait()

    async def _remove_client(self, client: _Client) -> None:
        async with self._changed:
            if self._clients.get(client.websocket) is client:
                self._clients.pop(client.websocket, None)
            self._pages[client.page].discard(client)
            client.closed = True
            client.wake.set()
            self._changed.notify_all()

    async def _write_loop(self, client: _Client) -> None:
        timed_out = False
        try:
            while True:
                item = await self._pop_or_wait(client)
                if item is None:
                    break
                await asyncio.wait_for(
                    client.websocket.send_json(item.payload),
                    timeout=self._send_timeout_s,
                )
                async with self._changed:
                    client.overflow_count = 0
        except TimeoutError:
            timed_out = True
        except asyncio.CancelledError:
            raise
        except Exception:
            pass
        finally:
            await self._remove_client(client)
            if timed_out:
                await _close_quietly(client.websocket, OVERFLOW_CLOSE)


async def _close_quietly(websocket: WebSocket, code: int) -> None:
    try:
        await asyncio.wait_for(websocket.close(code=code), timeout=CLOSE_TIMEOUT_S)
    except asyncio.CancelledError:
        raise
    except Exception:
        return


def _payload(message: OverlayMessage) -> dict[str, Any]:
    dumped = message.model_dump(mode="json")
    if not isinstance(dumped, dict):
        raise TypeError("overlay message must serialize to an object")
    return dumped
