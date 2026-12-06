"""Resolve patron religions and manage their mana."""

from __future__ import annotations

import asyncio
import logging
from collections import Counter, deque
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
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
from aigod.religion import store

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
        *,
        episode_path: Path | None = None,
    ) -> None:
        self._config = config
        self._ledger = ledger
        self._registry = registry
        self._bridge = bridge
        self._bus = bus
        self._clock = clock
        self._episode_path = episode_path
        self._lock = asyncio.Lock()
        self._overrides: dict[str, int] = {}
        self._resolved: dict[str, ReligionStats | None] = {}
        self._kingdoms: dict[int, int | None] = {}
        self._bonuses: dict[str, tuple[int, int | None]] = {}
        self._adopted_year: dict[str, int] = {}
        self._published: dict[str, int | None] = {}
        self._paid_changes: dict[str, deque[Event]] = {}
        if episode_path is not None:
            self._restore(store.load(episode_path))

    def _restore(self, data: dict[str, Any]) -> None:
        gods = {god.god_id for god in self._registry.identities() if god.role is Role.god}
        stored = data.get("gods", {})
        ignored = stored.keys() - gods
        if ignored:
            logger.info(
                "ignoring religion.json state for non-god ids: %s", ", ".join(sorted(ignored))
            )
        for god_id in gods & stored.keys():
            row = stored[god_id]
            if "override" in row:
                self._overrides[god_id] = row["override"]
            if "adopted_year" in row:
                self._adopted_year[god_id] = row["adopted_year"]
            if "published" in row:
                self._published[god_id] = row["published"]["religion_id"]
            self._bonuses[god_id] = (row["last_bonus"], row.get("last_bonus_year"))

    async def _save(self) -> asyncio.CancelledError | None:
        # Callers hold the manager lock until the worker finishes replacing the file.
        if self._episode_path is None:
            return None
        _, cancelled = await _finish_shielded(self._save_quietly(self._episode_path))
        return cancelled

    async def _save_quietly(self, episode_path: Path) -> None:
        rows: dict[str, dict[str, Any]] = {}
        stored = self._overrides.keys() | self._adopted_year.keys() | self._published.keys()
        stored |= self._bonuses.keys()
        for god in self._registry.identities():
            god_id = god.god_id
            if god.role is not Role.god or god_id not in stored:
                continue
            last_bonus, last_year = self._bonuses.get(god_id, (0, None))
            row: dict[str, Any] = {"last_bonus": last_bonus}
            if last_year is not None:
                row["last_bonus_year"] = last_year
            if god_id in self._overrides:
                row["override"] = self._overrides[god_id]
            if god_id in self._adopted_year:
                row["adopted_year"] = self._adopted_year[god_id]
            if god_id in self._published:
                row["published"] = {"religion_id": self._published[god_id]}
            rows[god_id] = row
        try:
            await store.save(episode_path, {"version": 1, "gods": rows})
        except Exception:  # noqa: BLE001 - persistence must not interrupt a paid action
            logger.warning("religion.json could not be saved", exc_info=True)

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
            "next_adopt_year": self._adoption_deadline(god_id),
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
            if years_paid == 0:
                self._kingdoms.clear()
                self._resolved.clear()
                future_adoptions = [
                    god_id for god_id, adopted in self._adopted_year.items() if adopted > year
                ]
                if future_adoptions:
                    for god_id in future_adoptions:
                        del self._adopted_year[god_id]
                    if cancellation := await self._save():
                        raise cancellation
            for god_id in tuple(self._paid_changes):
                if cancellation := await self._publish_paid_changes(god_id):
                    raise cancellation
            auto_kingdoms = {
                god.patron_kingdom_id
                for god in gods
                if self._default(god) == "auto" and god.patron_kingdom_id is not None
            }
            failed = await self._read_kingdoms(auto_kingdoms)
            defaults = {
                god.god_id: self._target(god, self._default(god))
                for god in gods
                if self._default(god) != "auto" or god.patron_kingdom_id not in failed
            }
            targets = {
                god.god_id: self._overrides.get(god.god_id, defaults.get(god.god_id))
                for god in gods
                if god.god_id not in self._paid_changes
                and (god.god_id in defaults or god.god_id in self._overrides)
            }
            fallbacks = {
                (target, fallback)
                for god_id, target in targets.items()
                if god_id in self._overrides
                and target is not None
                and (fallback := defaults.get(god_id)) is not None
            }
            try:
                stats = await self._read_stats(
                    {target for target in targets.values() if target is not None}, fallbacks
                )
            except Exception:  # noqa: BLE001 - a failed snapshot skips all religion bonuses
                logger.warning("religion stats unavailable in year %d", year, exc_info=True)
                if years_paid >= 1:
                    await self._award(gods, set(), year)
                return

            recorded: set[str] = set()
            for god in gods:
                god_id = god.god_id
                if god_id not in targets:
                    continue
                religion = stats.get(targets[god_id])
                via: AdoptionVia = "auto" if self._default(god) == "auto" else "config"
                has_override = god_id in self._overrides
                lost_override = has_override and religion is None
                if lost_override:
                    religion = stats.get(defaults.get(god_id))
                elif has_override:
                    via = "tool"
                if await self._record_resolution(god_id, religion, via, year, lost_override):
                    recorded.add(god_id)
            if years_paid >= 1:
                await self._award(gods, recorded, year)

    async def _read_kingdoms(self, kingdoms: set[int]) -> set[int]:
        failed: set[int] = set()
        for kingdom_id in sorted(kingdoms):
            try:
                self._kingdoms[kingdom_id] = await kingdom_religion(self._bridge, kingdom_id)
            except Exception as exc:  # noqa: BLE001 - preserve the last resolution on read errors
                # Only BAD_ARGS ("kingdom <id> not found") means the kingdom is gone.
                # The bridge client raises NOT_FOUND only for an unreadable token
                # file, which is an outage like BRIDGE_UNAVAILABLE.
                if isinstance(exc, HubError) and exc.code == HubErrorCode.BAD_ARGS:
                    self._kingdoms[kingdom_id] = None
                    continue
                logger.debug("kingdom %d religion unavailable", kingdom_id, exc_info=True)
                failed.add(kingdom_id)
        return failed

    async def _read_stats(
        self, targets: set[int], fallbacks: set[tuple[int, int]]
    ) -> dict[int, ReligionStats]:
        found: dict[int, ReligionStats] = {}
        fallback_ids = {fallback for _, fallback in fallbacks}
        deferred: dict[int, dict[str, Any]] = {}
        offset = 0
        while targets - found.keys():
            page = await self._bridge.call(
                STATS_COMMAND, {"limit": STATS_PAGE_SIZE, "offset": offset}
            )
            items = page["items"]
            for item in items:
                religion_id = item.get("religion_id") if isinstance(item, dict) else None
                if type(religion_id) is int and religion_id in targets:
                    found[religion_id] = ReligionStats.model_validate(item)
                elif type(religion_id) is int and religion_id in fallback_ids:
                    deferred[religion_id] = item
                else:
                    logger.debug("skipping stats for unfollowed religion %r", religion_id)
            if not page["has_more"]:
                break
            if not items:
                raise ValueError("religion stats returned an empty page with has_more")
            offset += len(items)
        # A fallback becomes relevant only after the full read confirms the override is gone.
        needed = {fallback for override, fallback in fallbacks if override not in found}
        for religion_id, item in deferred.items():
            if religion_id in needed:
                found[religion_id] = ReligionStats.model_validate(item)
            else:
                logger.debug("skipping stats for unfollowed religion %r", religion_id)
        return found

    async def _award(self, gods: list[GodIdentity], recorded: set[str], year: int) -> None:
        followers = {
            god.god_id: stats
            for god in gods
            if god.god_id in recorded
            and self._registry.is_enabled(god.god_id)
            and (stats := self._resolved.get(god.god_id)) is not None
        }
        shares = Counter(stats.id for stats in followers.values())
        mana_gods = {god.god_id for god in gods if god.config.mana is not None}
        if not gods:
            return
        self._bonuses.update((god.god_id, (0, year)) for god in gods)
        try:
            for god_id, stats in followers.items():
                if god_id not in mana_gods or not self._registry.is_enabled(god_id):
                    continue
                total = (
                    stats.followers // self._config.followers_per_mana
                    + stats.cities * self._config.mana_per_city
                    + stats.temples * self._config.mana_per_temple
                )
                share = min(self._config.max_bonus_per_year, total) // shares[stats.id]
                if share:
                    await self._grant(god_id, share, year)
        finally:
            if cancellation := await self._save():
                raise cancellation

    async def _grant(self, god_id: str, share: int, year: int) -> None:
        # The retry is safe only because ManaLedger.grant raises before crediting.
        # See ledger.py:309-310 for crediting and :503-553 for _record and _publish.
        # Shield the grant so cancellation cannot interrupt it after crediting.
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
            self._bonuses[god_id] = (share, year)
            if cancelled is not None:
                raise cancelled
            return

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
            self._adopted_year[god_id] = year
            self._resolved[god_id] = stats
            save_cancelled = await self._save()
            cancelled = cancelled or save_cancelled
            if change is not None:
                pending = self._paid_changes.setdefault(god_id, deque())
                pending.append(change)
                if len(pending) == 1:
                    publish_cancelled = await self._publish_paid_changes(god_id)
                    cancelled = cancelled or publish_cancelled
            if cancelled is not None:
                raise cancelled
            await checkpoint_if_cancelled()
            return self.status(identity)

    def _adoption_deadline(self, god_id: str) -> int | None:
        adopted = self._adopted_year.get(god_id)
        return None if adopted is None else adopted + self._config.adopt_cooldown_years

    def _check_adoption(self, identity: GodIdentity, year: int) -> None:
        if identity.role is Role.god and not self._registry.is_enabled(identity.god_id):
            raise HubError(HubErrorCode.FORBIDDEN_ROLE, "god is disabled")
        adopted = self._adopted_year.get(identity.god_id)
        next_year = self._adoption_deadline(identity.god_id)
        if adopted is not None and next_year is not None and adopted <= year < next_year:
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
        items = page["items"]
        return ReligionStats.model_validate(items[0]) if items else None

    async def _publish_paid_changes(self, god_id: str) -> asyncio.CancelledError | None:
        pending = self._paid_changes[god_id]
        while pending:
            published, cancelled = await _finish_shielded(self._publish(pending[0]))
            if published:
                pending.popleft()
                if not pending:
                    del self._paid_changes[god_id]
                save_cancelled = await self._save()
                cancelled = cancelled or save_cancelled
            if cancelled is not None or not published:
                return cancelled
        return None

    async def _record_resolution(
        self,
        god_id: str,
        stats: ReligionStats | None,
        via: AdoptionVia,
        year: int,
        lost_override: bool,
    ) -> bool:
        event = self._change_event(god_id, stats, via, year)
        published, cancelled = await _finish_shielded(self._publish(event))
        if published:
            self._resolved[god_id] = stats
            if lost_override:
                self._overrides.pop(god_id)
            if event is not None or lost_override:
                save_cancelled = await self._save()
                cancelled = cancelled or save_cancelled
        if cancelled is not None:
            raise cancelled
        return published

    def _change_event(
        self, god_id: str, stats: ReligionStats | None, via: AdoptionVia, year: int
    ) -> Event | None:
        pending = self._paid_changes.get(god_id)
        previous_id = pending[-1].params["religion_id"] if pending else self._published.get(god_id)
        religion_id = None if stats is None else stats.id
        if (pending or god_id in self._published) and religion_id == previous_id:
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
        if event is None:
            return True
        try:
            if self._bus is not None:
                await self._bus.publish(event)
        except Exception:  # noqa: BLE001 - other gods can still resolve and receive mana
            logger.exception("religion change event failed for %s", event.caused_by)
            return False
        self._published[event.params["god_id"]] = event.params["religion_id"]
        return True
