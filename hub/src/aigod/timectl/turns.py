"""The `turn_gate` port: round-robin turns over the enabled gods (h07).

With `[timectl] turns = true` the pipeline sends every acting call through
`check`. One god holds the turn at a time; the turn passes in `settled`
(whether the call committed or not) or after `turn_timeout_s` real seconds
without a call. Gods that are disabled are skipped. The dashboard `human` is
not part of the rotation and is never gated. The clock is read from the
container on every use, so tests can swap in a `FixedClock`.
"""

from __future__ import annotations

from datetime import datetime, timedelta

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

    async def check(self, identity: GodIdentity, spec: ToolSpec) -> None:
        """Raise `NOT_YOUR_TURN` when an acting call arrives out of turn."""
        if not spec.acting:
            return
        enabled = self._enabled_ids()
        if identity.god_id not in enabled:
            # The dashboard human (or any non-registry caller) is not gated.
            return
        now = self._now()
        if self._holder is None or self._holder not in enabled or self._expired(now):
            self._advance(now, enabled)
        if identity.god_id != self._holder:
            raise HubError(
                HubErrorCode.NOT_YOUR_TURN,
                f"it is {self._holder}'s turn",
                {"turn_god": self._holder},
            )

    def settled(self, identity: GodIdentity, spec: ToolSpec, ok: bool) -> None:
        """Pass the turn after a call that passed `check`, committed or not."""
        del spec, ok  # the turn passes either way
        if self._holder == identity.god_id:
            self._advance(self._now(), self._enabled_ids())

    def holder(self) -> str | None:
        """The god currently holding the turn (None before the first call)."""
        return self._holder

    def _enabled_ids(self) -> list[str]:
        return [
            identity.god_id
            for identity in self._registry.identities()
            if self._registry.is_enabled(identity.god_id)
        ]

    def _expired(self, now: datetime) -> bool:
        return self._expires is not None and now >= self._expires

    def _advance(self, now: datetime, enabled: list[str]) -> None:
        """Grant the turn to the next enabled god after the current holder."""
        order = [identity.god_id for identity in self._registry.identities()]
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
