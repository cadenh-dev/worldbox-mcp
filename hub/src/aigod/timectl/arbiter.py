"""Queued time-change requests and the no-director auto-apply rate limit.

`TimeArbiter` is the `timectl` port: the time tools read it through the
container. The clock is fetched from the container on every use, so tests can
swap in a `FixedClock` after the app is built.
"""

from __future__ import annotations

import logging
from asyncio import Lock
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import uuid4

from aigod.contracts.common import Role
from aigod.contracts.config import TimectlConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.ports import BridgePort, Clock
from aigod.core.container import ServiceContainer
from aigod.gods.registry import GodRegistry
from aigod.timectl.events import publish_time_changed

logger = logging.getLogger(__name__)

TimeAction = Literal["pause", "resume", "set_speed"]

REQUEST_TTL_S = 300
MAX_PENDING_REQUESTS = 20


@dataclass(frozen=True, slots=True)
class TimeRequest:
    """One `request_time_change` call. `request_id` names it for approve/reject."""

    request_id: str
    god_id: str
    action: TimeAction
    speed_id: str | None
    reason: str | None
    wall_time: datetime


async def apply_time_change(bridge: BridgePort, action: TimeAction, speed_id: str | None) -> dict:
    """Run one game command: the upstream `pause`, `resume` or `set_speed`."""
    if action == "pause":
        return await bridge.call("pause", {})
    if action == "resume":
        return await bridge.call("resume", {})
    if action == "set_speed":
        if speed_id is None:
            raise HubError(HubErrorCode.BAD_ARGS, "speed_id is required for set_speed")
        return await bridge.call("set_speed", {"speed_id": speed_id})
    raise HubError(HubErrorCode.BAD_ARGS, f"unknown time action: {action}")


class TimeArbiter:
    """Director detection, the request queue, and the auto-apply rate limit."""

    def __init__(
        self, container: ServiceContainer, registry: GodRegistry, config: TimectlConfig
    ) -> None:
        self._container = container
        self._registry = registry
        self._config = config
        self._pending: dict[str, TimeRequest] = {}
        # Expired requests whose `time_changed` event still has to be published.
        self._expired: list[TimeRequest] = []
        self._queue_lock = Lock()
        self._auto_applying = False
        self._last_auto_apply: datetime | None = None

    def director_id(self) -> str | None:
        """The first enabled `director` god, or None when the episode has none."""
        for identity in self._registry.identities():
            if identity.role == Role.director and self._registry.is_enabled(identity.god_id):
                return identity.god_id
        return None

    def new_request(
        self,
        *,
        god_id: str,
        action: TimeAction,
        speed_id: str | None,
        reason: str | None,
    ) -> TimeRequest:
        """Create a request with a fresh id. It is not queued until `enqueue`."""
        return TimeRequest(
            request_id=f"req-{uuid4().hex}",
            god_id=god_id,
            action=action,
            speed_id=speed_id,
            reason=reason,
            wall_time=self._now(),
        )

    async def enqueue(self, request: TimeRequest) -> None:
        """Queue a request and replace any open request from the same caller."""
        async with self._queue_lock:
            await self._publish_expired()
            previous = self._pending.pop(request.god_id, None)
            if len(self._pending) >= MAX_PENDING_REQUESTS:
                raise HubError(HubErrorCode.RATE_LIMITED, "the time request queue is full")
            self._pending[request.god_id] = request
            if previous is not None:
                await self._publish_request(previous, "superseded", request.god_id)
            await self._publish_request(request, "requested", request.god_id)

    def pending(self) -> list[TimeRequest]:
        """The open requests, oldest first."""
        self._prune_expired()
        return list(self._pending.values())

    async def resolve(self, request_id: str, approve: bool, by: str) -> None:
        """Apply an approved request, or drop a rejected one, and publish the outcome.

        An approval keeps the request open until the game accepted the change,
        so a failed bridge call loses nothing.
        """
        async with self._queue_lock:
            await self._publish_expired()
            request = next((r for r in self.pending() if r.request_id == request_id), None)
            if request is None:
                raise HubError(HubErrorCode.NOT_FOUND, f"no open time request: {request_id}")
            if approve:
                await apply_time_change(self._bridge(), request.action, request.speed_id)
                # A dashboard read may have pruned this request during the bridge call.
                self._expired[:] = [expired for expired in self._expired if expired is not request]
            self._pending.pop(request.god_id, None)
            await self._publish_request(request, "approved" if approve else "rejected", by)

    async def apply_direct(self, action: TimeAction, speed_id: str | None, by: str) -> dict:
        """Apply a director or human command and supersede matching open requests."""
        async with self._queue_lock:
            await self._publish_expired()
            result = await apply_time_change(self._bridge(), action, speed_id)
            matching = [
                request
                for request in self.pending()
                if (request.action, request.speed_id) == (action, speed_id)
            ]
            for request in matching:
                del self._pending[request.god_id]
            for request in matching:
                await self._publish_request(request, "superseded", by)
            await self._publish_applied(action, speed_id, by, request_id=None)
            return result

    async def auto_apply(self, request: TimeRequest) -> dict:
        """Claim the window before awaiting the bridge and start cooldown on success."""
        interval = self._config.auto_apply_every_s
        retry = interval if self._auto_applying else self.retry_after_s()
        if retry > 0:
            raise HubError(
                HubErrorCode.RATE_LIMITED,
                "without a director the hub applies time changes at most once per interval",
                {"retry_after_s": retry, "auto_apply_every_s": interval},
            )
        self._auto_applying = True
        try:
            result = await apply_time_change(self._bridge(), request.action, request.speed_id)
            self._last_auto_apply = self._now()
        finally:
            self._auto_applying = False
        await self._publish_applied(
            request.action, request.speed_id, request.god_id, request_id=request.request_id
        )
        return result

    def retry_after_s(self) -> float:
        """Real seconds left in the cooldown after a successful automatic application."""
        if self._last_auto_apply is None:
            return 0.0
        elapsed = (self._now() - self._last_auto_apply).total_seconds()
        return max(0.0, self._config.auto_apply_every_s - elapsed)

    def _prune_expired(self) -> None:
        """Drop stale requests and queue one `time_changed` event each.

        Publishing needs an `await`, so an expired request waits in `_expired`
        until an async caller drains it. `pending()` only collects.
        """
        now = self._now()
        expired = [
            god_id
            for god_id, request in self._pending.items()
            if (now - request.wall_time).total_seconds() >= REQUEST_TTL_S
        ]
        for god_id in expired:
            self._expired.append(self._pending.pop(god_id))

    async def _publish_expired(self) -> None:
        """Publish queued expiries and leave failed publishes for the next drain."""
        self._prune_expired()
        for _ in range(len(self._expired)):
            request = self._expired[0]
            try:
                await self._publish_request(request, "expired", None)
            except Exception:
                logger.exception("failed to publish expiry for time request %s", request.request_id)
                self._expired.append(request)
            del self._expired[0]

    async def _publish_request(self, request: TimeRequest, state: str, by: str | None) -> None:
        target = request.action
        if request.speed_id is not None:
            target += f" to {request.speed_id}"
        if state == "requested":
            text = f"{request.god_id} requests time change: {target}"
            if request.reason is not None:
                text += f" ({request.reason})"
        else:
            text = f"Time request {state}: {target}"
        await publish_time_changed(
            self._container,
            params={
                "state": state,
                "request_id": request.request_id,
                "action": request.action,
                "speed_id": request.speed_id,
                "reason": request.reason,
                "requested_by": request.god_id,
            },
            text=text,
            caused_by=by,
        )

    async def _publish_applied(
        self, action: TimeAction, speed_id: str | None, by: str, *, request_id: str | None
    ) -> None:
        text = f"Time change applied: {action}"
        if speed_id is not None:
            text += f" to {speed_id}"
        await publish_time_changed(
            self._container,
            params={
                "state": "applied",
                "action": action,
                "speed_id": speed_id,
                "request_id": request_id,
                "applied_by": by,
            },
            text=text,
            caused_by=by,
        )

    def _bridge(self) -> BridgePort:
        return self._container.get("bridge_port")

    def _now(self) -> datetime:
        clock: Clock = self._container.get("clock")
        return clock.now_wall()
