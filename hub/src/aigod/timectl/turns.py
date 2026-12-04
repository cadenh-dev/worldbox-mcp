"""The `turn_gate` port: round-robin turns over the enabled gods (h07).

With `[timectl] turns = true` the pipeline sends every acting call through
`check`. A holder that waits `turn_timeout_s` real seconds before acting
loses the turn even if nobody else is waiting. An acting call keeps the turn
busy until `settled`, which passes it even if the call failed. Only enabled
identities with the god role take turns. The clock is read from the container
on every use, so tests can swap in a `FixedClock`.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from aigod.contracts.common import Role
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.ports import Clock
from aigod.core.container import ServiceContainer
from aigod.gods.registry import GodIdentity, GodRegistry
from aigod.tools._registry import ToolSpec


class RoundRobinGate:
    """CONTRACTS.md section 7 `TurnGate` over the enabled gods, in file order."""

    def __init__(
        self, container: ServiceContainer, registry: GodRegistry, timeout_s: float
    ) -> None:
        self._container = container
        self._registry = registry
        self._timeout_s = timeout_s
        self._holder: str | None = None
        self._expires: datetime | None = None
        self._in_flight = False

    async def check(self, identity: GodIdentity, spec: ToolSpec) -> None:
        """Raise `NOT_YOUR_TURN` when an acting call arrives out of turn."""
        if not spec.acting or identity.role != Role.god:
            return
        enabled = self._enabled_ids()
        if identity.god_id not in enabled:
            return
        if self._in_flight:
            raise HubError(
                HubErrorCode.NOT_YOUR_TURN,
                "the turn is busy",
                {"turn_god": self._holder, "busy": True},
            )
        now = self._now()
        if self._holder is None or self._holder not in enabled or self._expired(now):
            self._advance(now, enabled)
        if identity.god_id != self._holder:
            raise HubError(
                HubErrorCode.NOT_YOUR_TURN,
                f"it is {self._holder}'s turn",
                {"turn_god": self._holder},
            )
        self._in_flight = True

    def settled(self, identity: GodIdentity, spec: ToolSpec, ok: bool) -> None:
        """Pass the turn after a call that passed `check`, committed or not."""
        if (
            self._in_flight
            and spec.acting
            and identity.role == Role.god
            and self._holder == identity.god_id
        ):
            self._in_flight = False
            self._advance(self._now(), self._enabled_ids())

    def holder(self) -> str | None:
        """The god currently holding the turn (None before the first call)."""
        return self._holder

    def _enabled_ids(self) -> list[str]:
        return [god_id for god_id in self._god_order() if self._registry.is_enabled(god_id)]

    def _god_order(self) -> list[str]:
        return [
            identity.god_id for identity in self._registry.identities() if identity.role == Role.god
        ]

    def _expired(self, now: datetime) -> bool:
        return self._expires is not None and now >= self._expires

    def _advance(self, now: datetime, enabled: list[str]) -> None:
        """Grant the turn to the next enabled god after the current holder."""
        order = self._god_order()
        if not enabled:
            self._holder = None
            self._expires = None
            return
        enabled_set = set(enabled)
        start = order.index(self._holder) if self._holder in order else -1
        for step in range(1, len(order) + 1):
            candidate = order[(start + step) % len(order)]
            if candidate in enabled_set:
                self._holder = candidate
                self._expires = now + timedelta(seconds=self._timeout_s)
                return

    def _now(self) -> datetime:
        clock: Clock = self._container.get("clock")
        return clock.now_wall()
