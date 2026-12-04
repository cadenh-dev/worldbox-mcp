"""Queued time-change requests and the no-director auto-apply rate limit.

`TimeArbiter` is the `timectl` port: the time tools read it through the
container. The clock is fetched from the container on every use, so tests can
swap in a `FixedClock` after the app is built.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from itertools import count
from typing import Literal

from aigod.contracts.common import Role
from aigod.contracts.config import TimectlConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.ports import BridgePort, Clock
from aigod.core.container import ServiceContainer
from aigod.gods.registry import GodRegistry

TimeAction = Literal["pause", "resume", "set_speed"]

TIME_ACTIONS: tuple[str, ...] = ("pause", "resume", "set_speed")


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
        self._pending: list[TimeRequest] = []
        self._last_auto_apply: datetime | None = None
        self._counter = count(1)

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
        request = TimeRequest(
            request_id=f"req-{next(self._counter)}",
            god_id=god_id,
            action=action,
            speed_id=speed_id,
            reason=reason,
            wall_time=self._now(),
        )
        return request

    def enqueue(self, request: TimeRequest) -> None:
        """Queue a request for the director to approve or reject."""
        self._pending.append(request)

    def pending(self) -> list[TimeRequest]:
        """The queued requests, oldest first."""
        return list(self._pending)

    @property
    def auto_apply_every_s(self) -> float:
        """The configured rate-limit window for automatic applications."""
        return self._config.auto_apply_every_s

    def auto_apply_due(self) -> bool:
        """True when an automatic application is allowed now (D-11 rate limit)."""
        if self._last_auto_apply is None:
            return True
        elapsed = (self._now() - self._last_auto_apply).total_seconds()
        return elapsed >= self._config.auto_apply_every_s

    def retry_after_s(self) -> float:
        """Real seconds until the next automatic application is allowed."""
        if self._last_auto_apply is None:
            return 0.0
        elapsed = (self._now() - self._last_auto_apply).total_seconds()
        return max(0.0, self._config.auto_apply_every_s - elapsed)

    def mark_auto_applied(self) -> None:
        """Record one automatic application, starting the rate-limit window."""
        self._last_auto_apply = self._now()

    def _now(self) -> datetime:
        clock: Clock = self._container.get("clock")
        return clock.now_wall()
