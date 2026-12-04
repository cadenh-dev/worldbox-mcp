"""Fan-out of overlay messages to connected pages."""

from __future__ import annotations

import asyncio
from typing import Any

from starlette.websockets import WebSocket

from aigod.contracts.overlay import GodStateMessage, OverlayMessage, OverlayPage


class OverlayHub:
    """`OverlaySink` that keeps pages grouped by the `hello` page kind.

    `send` delivers to every connected page. `broadcast` delivers to one kind.
    The latest `god_state` is replayed when a page finishes `hello`.
    """

    def __init__(self) -> None:
        self._pages: dict[OverlayPage, set[WebSocket]] = {page: set() for page in OverlayPage}
        self._last_god_state: GodStateMessage | None = None
        self._changed = asyncio.Condition()

    @property
    def last_god_state(self) -> GodStateMessage | None:
        """The latest `god_state` sent through this hub, if any."""
        return self._last_god_state

    @property
    def connection_count(self) -> int:
        """Connected pages. Read it while holding the hub lock, or accept a race."""
        return sum(len(group) for group in self._pages.values())

    async def wait_for_pages(self, count: int) -> None:
        """Wait until at least `count` pages have finished `hello`."""
        async with self._changed:
            await self._changed.wait_for(lambda: self.connection_count >= count)

    async def attach(self, websocket: WebSocket, page: OverlayPage) -> None:
        """Remember a page that already sent a valid `hello`, and replay `god_state`."""
        async with self._changed:
            self._pages[page].add(websocket)
            replay = self._last_god_state
            self._changed.notify_all()
        if replay is not None:
            await self._send_one(websocket, OverlayMessage(replay))

    async def detach(self, websocket: WebSocket) -> None:
        """Forget a page. Safe to call more than once."""
        async with self._changed:
            for group in self._pages.values():
                group.discard(websocket)
            self._changed.notify_all()

    async def send(self, message: OverlayMessage) -> None:
        """Broadcast `message` to every connected page."""
        await self._emit(message, None)

    async def broadcast(self, message: OverlayMessage, page: OverlayPage) -> None:
        """Broadcast `message` to pages of one kind."""
        await self._emit(message, page)

    async def _emit(self, message: OverlayMessage, page: OverlayPage | None) -> None:
        payload = _payload(message)
        async with self._changed:
            if isinstance(message.root, GodStateMessage):
                self._last_god_state = message.root
            if page is None:
                targets = [socket for group in self._pages.values() for socket in group]
            else:
                targets = list(self._pages[page])
        dead: list[WebSocket] = []
        for socket in targets:
            if not await self._send_one(socket, message, payload):
                dead.append(socket)
        if not dead:
            return
        async with self._changed:
            for socket in dead:
                for group in self._pages.values():
                    group.discard(socket)
            self._changed.notify_all()

    async def _send_one(
        self,
        websocket: WebSocket,
        message: OverlayMessage,
        payload: dict[str, Any] | None = None,
    ) -> bool:
        body = _payload(message) if payload is None else payload
        try:
            await websocket.send_json(body)
        except asyncio.CancelledError:
            raise
        except Exception:
            return False
        return True


def _payload(message: OverlayMessage) -> dict[str, Any]:
    dumped = message.model_dump(mode="json")
    if not isinstance(dumped, dict):
        raise TypeError("overlay message must serialize to an object")
    return dumped
