"""Resolve patron religions and manage their mana."""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from anyio.lowlevel import checkpoint_if_cancelled
from pydantic import BaseModel, Field

from aigod.contracts.common import Role
from aigod.contracts.config import DEFAULT_IMPORTANCE, BalanceConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Attribution, Event, EventSource, HubEventType
from aigod.contracts.logs import ManaKind
from aigod.contracts.ports import BridgePort, Clock, EventBus
from aigod.gods.registry import GodIdentity, GodRegistry
from aigod.mana.ledger import ManaLedger
from aigod.mcp_server.pipeline import _finish_shielded

logger = logging.getLogger(__name__)
ADOPT_TOOL = "adopt_religion"
STATS_COMMAND = "aigod_religion_stats"
STATS_PAGE_SIZE = 200

Setting = Literal["auto", "none"] | int
AdoptionVia = Literal["auto", "config", "tool"]
Count = Annotated[int, Field(strict=True, ge=0)]


@dataclass(frozen=True, slots=True)
class ReligionRef:
    id: int
    name: str
    color_hex: str | None


class ReligionStats(BaseModel):
    id: int = Field(strict=True, validation_alias="religion_id")
    name: str
    color_hex: str | None = None
    followers: Count
    cities: Count
    kingdoms: Count
    temples: Count

    def ref(self) -> ReligionRef:
        return ReligionRef(self.id, self.name, self.color_hex)


async def kingdom_religion(bridge: BridgePort, kingdom_id: int) -> int | None:
    result = await bridge.call("aigod_meta_get", {"type": "kingdom", "id": kingdom_id})
    extra = result.get("extra")
    religion_id = extra.get("religion_id") if isinstance(extra, dict) else None
    return religion_id if type(religion_id) is int else None


def empty_status(god_id: str) -> dict[str, Any]:
    return {
        "god_id": god_id,
        "religion": None,
        "mode": "none",
        "last_bonus": 0,
        "last_bonus_year": None,
        "next_adopt_year": None,
    }


class ReligionManager:
    def __init__(
        self,
        config: BalanceConfig.Religion,
        ledger: ManaLedger,
        registry: GodRegistry,
        bridge: BridgePort,
        bus: EventBus | None = None,
        clock: Clock | None = None,
    ) -> None:
        self._config = config
        self._ledger = ledger
        self._registry = registry
        self._bridge = bridge
        self._bus = bus
        self._clock = clock
        self._lock = asyncio.Lock()
        self._overrides: dict[str, int] = {}
        self._resolved: dict[str, ReligionStats | None] = {}
        self._kingdoms: dict[int, int | None] = {}
        self._bonuses: dict[str, tuple[int, int]] = {}
        self._next_adopt: dict[str, int] = {}

    def current(self, god_id: str) -> ReligionRef | None:
        stats = self._resolved.get(god_id)
        return None if stats is None else stats.ref()

    def status(self, identity: GodIdentity) -> dict[str, Any]:
        god_id = identity.god_id
        setting = self._setting(identity)
        stats = self._resolved.get(god_id)
        last_bonus, last_year = self._bonuses.get(god_id, (0, None))
        return {
            "god_id": god_id,
            "religion": None if stats is None else stats.model_dump(),
            "mode": "fixed" if isinstance(setting, int) else setting,
            "last_bonus": last_bonus,
            "last_bonus_year": last_year,
            "next_adopt_year": self._next_adopt.get(god_id),
        }

    @staticmethod
    def _default(identity: GodIdentity) -> Setting:
        configured = identity.config.patron_religion
        return configured if identity.role is Role.god and configured is not None else "none"

    def _setting(self, identity: GodIdentity) -> Setting:
        return self._overrides.get(identity.god_id, self._default(identity))

    def _target(self, god: GodIdentity, setting: Setting) -> int | None:
        if setting == "auto" and god.patron_kingdom_id is not None:
            return self._kingdoms.get(god.patron_kingdom_id)
        return setting if isinstance(setting, int) else None

    async def observe_year(self, year: int, years_paid: int) -> None:
        async with self._lock:
            gods = [god for god in self._registry.identities() if god.role is Role.god]
            if years_paid:
                self._bonuses.update((god.god_id, (0, year)) for god in gods)
            auto_kingdoms = {
                god.patron_kingdom_id
                for god in gods
                if self._default(god) == "auto" and god.patron_kingdom_id is not None
            }
            failed = await self._read_kingdoms(auto_kingdoms)
            targets = {
                god.god_id: self._target(god, self._setting(god))
                for god in gods
                if self._setting(god) != "auto" or god.patron_kingdom_id not in failed
            }
            try:
                stats = await self._read_stats(
                    {target for target in targets.values() if target is not None}
                )
            except Exception:  # noqa: BLE001 - a failed snapshot skips all religion bonuses
                logger.warning("religion stats unavailable in year %d", year, exc_info=True)
                return

            recorded: set[str] = set()
            for god in gods:
                god_id = god.god_id
                if god_id not in targets:
                    continue
                via: AdoptionVia = "auto" if self._setting(god) == "auto" else "config"
                if god_id in self._overrides:
                    via = "tool"
                if await self._record_resolution(god_id, stats.get(targets[god_id]), via, year):
                    recorded.add(god_id)
            if years_paid:
                await self._award(gods, recorded, year)

    async def _read_kingdoms(self, kingdoms: set[int]) -> set[int]:
        failed: set[int] = set()
        for kingdom_id in sorted(kingdoms):
            try:
                self._kingdoms[kingdom_id] = await kingdom_religion(self._bridge, kingdom_id)
            except Exception:  # noqa: BLE001 - preserve the last resolution for this kingdom
                logger.debug("kingdom %d religion unavailable", kingdom_id, exc_info=True)
                failed.add(kingdom_id)
        return failed

    async def _read_stats(self, targets: set[int]) -> dict[int, ReligionStats]:
        found: dict[int, ReligionStats] = {}
        offset = 0
        while targets - found.keys():
            page = await self._bridge.call(
                STATS_COMMAND, {"limit": STATS_PAGE_SIZE, "offset": offset}
            )
            items = page["items"]
            for item in items:
                stats = ReligionStats.model_validate(item)
                if stats.id in targets:
                    found[stats.id] = stats
            if not page["has_more"]:
                break
            if not items:
                raise ValueError("religion stats returned an empty page with has_more")
            offset += len(items)
        return found

    async def _award(self, gods: list[GodIdentity], recorded: set[str], year: int) -> None:
        followers = {
            god.god_id: stats
            for god in gods
            if self._registry.is_enabled(god.god_id)
            and (stats := self._resolved.get(god.god_id)) is not None
        }
        shares = Counter(stats.id for stats in followers.values())
        mana_gods = {god.god_id for god in gods if god.config.mana is not None}
        for god_id, stats in followers.items():
            if (
                god_id not in recorded
                or god_id not in mana_gods
                or not self._registry.is_enabled(god_id)
            ):
                continue
            total = (
                stats.followers // self._config.followers_per_mana
                + stats.cities * self._config.mana_per_city
                + stats.temples * self._config.mana_per_temple
            )
            share = min(self._config.max_bonus_per_year, total) // shares[stats.id]
            if share and await self._grant(god_id, share):
                self._bonuses[god_id] = (share, year)

    async def _grant(self, god_id: str, share: int) -> bool:
        # The ledger absorbs log and bus errors after crediting. Shield the grant
        # so a cancellation cannot interrupt it after the balance changes.
        for attempt in (1, 2):
            try:
                _, cancelled = await _finish_shielded(
                    self._ledger.grant(god_id, share, ManaKind.religion)
                )
            except Exception:  # noqa: BLE001 - keep paying the remaining gods
                logger.warning(
                    "religion grant failed for %s (attempt %d)", god_id, attempt, exc_info=True
                )
                continue
            if cancelled is not None:
                raise cancelled
            return True
        return False

    async def adopt(self, identity: GodIdentity, religion_id: int | None) -> dict[str, Any]:
        async with self._lock:
            god_id = identity.god_id
            world_time = await self._bridge.call("aigod_world_time", {})
            year = world_time.get("year")
            if type(year) is not int:
                raise HubError(HubErrorCode.INTERNAL, "bridge world time has no year")
            self._check_adoption(identity, year)

            if identity.role is Role.god:
                identity = self._registry.get(god_id)
            target = (
                religion_id
                if religion_id is not None
                else self._target(identity, self._default(identity))
            )
            stats = await self._lookup(target)
            if religion_id is not None and stats is None:
                raise HubError(HubErrorCode.BAD_ARGS, f"religion {religion_id} not found")
            change = self._change_event(god_id, stats, "tool", year)
            self._check_adoption(identity, year)

            reservation, cancelled = await _finish_shielded(
                self._ledger.reserve(god_id, self._config.adopt_price, ADOPT_TOOL)
            )
            try:
                if cancelled is not None:
                    raise cancelled
                self._check_adoption(identity, year)
                await checkpoint_if_cancelled()
                self._check_adoption(identity, year)
                _, cancelled = await _finish_shielded(self._ledger.commit(reservation))
            except (Exception, asyncio.CancelledError):
                await _finish_shielded(self._ledger.refund(reservation))
                raise

            # Once commit starts, finish applying the matching record.
            if religion_id is None:
                self._overrides.pop(god_id, None)
            else:
                self._overrides[god_id] = religion_id
            self._next_adopt[god_id] = year + self._config.adopt_cooldown_years
            self._resolved[god_id] = stats
            _, publish_cancelled = await _finish_shielded(self._publish(change))
            if (cancelled := cancelled or publish_cancelled) is not None:
                raise cancelled
            return self.status(identity)

    def _check_adoption(self, identity: GodIdentity, year: int) -> None:
        if identity.role is Role.god and not self._registry.is_enabled(identity.god_id):
            raise HubError(HubErrorCode.FORBIDDEN_ROLE, "god is disabled")
        next_year = self._next_adopt.get(identity.god_id)
        if next_year is not None and year < next_year:
            raise HubError(
                HubErrorCode.RATE_LIMITED,
                f"religion adoption is available in year {next_year}",
                {"next_adopt_year": next_year},
            )

    async def _lookup(self, target: int | None) -> ReligionStats | None:
        if target is None:
            return None
        try:
            page = await self._bridge.call(STATS_COMMAND, {"religion_id": target})
        except HubError as exc:
            if exc.code is HubErrorCode.BAD_ARGS:
                return None
            raise
        return ReligionStats.model_validate(page["items"][0])

    async def _record_resolution(
        self,
        god_id: str,
        stats: ReligionStats | None,
        via: AdoptionVia,
        year: int,
    ) -> bool:
        if not await self._publish(self._change_event(god_id, stats, via, year)):
            return False
        self._resolved[god_id] = stats
        return True

    def _change_event(
        self, god_id: str, stats: ReligionStats | None, via: AdoptionVia, year: int
    ) -> Event | None:
        previous = self.current(god_id)
        previous_id = None if previous is None else previous.id
        religion_id = None if stats is None else stats.id
        if god_id in self._resolved and religion_id == previous_id:
            return None
        clock = self._clock
        return Event(
            seq=1,
            type=HubEventType.religion_adopted,
            source=EventSource.hub,
            year=year,
            game_time=0.0,
            wall_time=datetime.now(UTC) if clock is None else clock.now_wall(),
            rec_time=None if clock is None else clock.rec_time(),
            text=f"{god_id} follows {stats.name}" if stats else f"{god_id} follows no religion",
            params={
                "god_id": god_id,
                "religion_id": religion_id,
                "previous_religion_id": previous_id,
                "religion_name": None if stats is None else stats.name,
                "via": via,
            },
            caused_by=god_id,
            attribution=Attribution.direct,
            importance=DEFAULT_IMPORTANCE,
        )

    async def _publish(self, event: Event | None) -> bool:
        if event is None or self._bus is None:
            return True
        try:
            await self._bus.publish(event)
        except Exception:  # noqa: BLE001 - other gods can still resolve and receive mana
            logger.exception("religion change event failed for %s", event.caused_by)
            return False
        return True
