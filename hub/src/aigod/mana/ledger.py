"""Mana balances, reservations, cooldowns, and `mana.jsonl`. CONTRACTS.md section 7.

The hub has one ledger. `price` is synchronous and reads the cached kingdom
grid; the async methods take a lock, so two gods calling at once cannot spend
the same mana twice.

- `reserve` checks the tier cooldown, checks the balance, takes the mana, and
  records a `reserve` line.
- `commit` finalizes an open reservation. It changes no balance: the mana was
  taken at reserve time, so a commit is all-or-nothing.
- `refund` returns an open reservation's mana. Committing or refunding the
  same reservation twice raises, because a call is settled once.
- Roles that do not spend mana (director, narrator, observer, and the human
  unless `human_uses_mana` is on) price at 0 and get a no-op reservation.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from math import ceil
from typing import Any, Protocol

from aigod.contracts.common import Role
from aigod.contracts.config import BalanceConfig, ManaPool, TierName
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Attribution, Event, EventSource, HubEventType
from aigod.contracts.logs import ManaEntry, ManaKind
from aigod.contracts.ports import Clock, EventBus
from aigod.core.episode import JsonlWriter
from aigod.gods.registry import HUMAN_GOD_ID, GodIdentity
from aigod.mana import pricing
from aigod.mana.pricing import OwnerAt

logger = logging.getLogger(__name__)

MANA_LOG_NAME = "mana.jsonl"
MANA_EVENT_IMPORTANCE = 10
TIERS = (TierName.free, TierName.minor, TierName.moderate, TierName.major, TierName.cataclysm)

_OPEN = "open"
_COMMITTED = "committed"
_REFUNDED = "refunded"


class GodLookup(Protocol):
    """The part of `GodRegistry` the ledger uses."""

    def get(self, god_id: str) -> GodIdentity: ...

    def identities(self) -> list[GodIdentity]: ...

    def is_enabled(self, god_id: str) -> bool: ...


@dataclass(frozen=True, slots=True)
class _HumanRef:
    """Costing identity of the dashboard human: no patron kingdom."""

    role: Role = Role.human
    patron_kingdom_id: int | None = None


HUMAN_REF = _HumanRef()


@dataclass
class Reservation:
    """One held cost, from `reserve` to `commit` or `refund`."""

    god_id: str
    amount: int
    tool: str
    tier: TierName | None
    ref_seq: int | None
    state: str = _OPEN

    @property
    def free(self) -> bool:
        """True when nothing was taken, so nothing has to be given back."""
        return self.amount == 0


class ManaLedger:
    """`ManaLedger` for the hub: balances, reservations, cooldowns, regen.

    Balances start at `mana.start` of each god that has a `mana` pool in
    `gods.toml` and never exceed `mana.max`. A god without a pool, and every
    non-god role, pays 0. The human is answered before any registry lookup,
    because `GodRegistry.get("human")` raises NOT_FOUND.
    """

    def __init__(
        self,
        balance: BalanceConfig,
        registry: GodLookup,
        *,
        ownership: OwnerAt | None = None,
        writer: JsonlWriter | None = None,
        bus: EventBus | None = None,
        clock: Clock | None = None,
        human_uses_mana: bool = False,
        human_pool: ManaPool | None = None,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._balance = balance
        self._registry = registry
        self._owner_at: OwnerAt = ownership if ownership is not None else _unowned
        self._writer = writer
        self._bus = bus
        self._clock = clock
        self._human_uses_mana = human_uses_mana
        self._monotonic = monotonic
        self._lock = asyncio.Lock()
        self._pools: dict[str, ManaPool] = {}
        self._balances: dict[str, int] = {}
        self._reservations: dict[str, Reservation] = {}
        self._cooldowns: dict[tuple[str, TierName], float] = {}
        self._tiers: dict[tuple[str, str], TierName] = {}
        self._next_id = 1
        self._year: int | None = None
        for identity in registry.identities():
            pool = identity.config.mana
            if pool is not None:
                self._pools[identity.god_id] = pool
                self._balances[identity.god_id] = pool.start
        if human_uses_mana and human_pool is not None:
            self._pools[HUMAN_GOD_ID] = human_pool
            self._balances[HUMAN_GOD_ID] = human_pool.start

    # Reading.

    def collected_balance(self, god_id: str) -> int:
        """The stored balance. No registry lookup: for internal bookkeeping."""
        return self._balances.get(god_id, 0)

    def year(self) -> int | None:
        """Last in-game year seen by the regen task, for `mana.jsonl` lines."""
        return self._year

    def price(
        self,
        god: str,
        tool: str,
        args: dict[str, Any],
        *,
        price_key: str | None = None,
        units: int = 1,
    ) -> int:
        """Cost of one call. 0 for a caller without a mana pool."""
        identity = self._costed_god(god)
        if identity is None:
            return 0
        tier = pricing.tier_of(tool, price_key, args, self._balance)
        self._tiers[(god, tool)] = tier
        return pricing.price(
            tool,
            price_key,
            args,
            self._balance,
            self._owner_at,
            identity,
            units=units,
            human_uses_mana=self._human_uses_mana,
            rival_kingdoms=self._rival_kingdoms(identity),
        )

    async def balance(self, god: str) -> int:
        """Current mana. Answers for gods, observers, and `human`."""
        self._costed_god(god)
        return self._balances.get(god, 0)

    async def status(self, god: str) -> dict[str, Any]:
        """Balance, maximum, yearly regen, and the tiers still cooling down."""
        pool = self._pool_for(god)
        return {
            "balance": await self.balance(god),
            "max": 0 if pool is None else pool.max,
            "regen_per_year": 0 if pool is None else pool.regen_per_year,
            "cooldowns": self.cooldowns_left(god),
        }

    def cooldowns_left(self, god: str) -> dict[str, int]:
        """Whole seconds left per tier that has a configured cooldown. 0 means ready."""
        now = self._monotonic()
        left: dict[str, int] = {}
        for tier in TIERS:
            configured = getattr(self._balance.cooldowns_s, tier.value)
            if configured <= 0:
                continue
            since = self._cooldowns.get((god, tier))
            left[tier.value] = 0 if since is None else max(0, ceil(configured - (now - since)))
        return left

    # Spending.

    async def reserve(self, god: str, amount: int, tool: str, ref_seq: int | None = None) -> str:
        """Hold `amount` for `tool`. Raises COOLDOWN or INSUFFICIENT_MANA."""
        async with self._lock:
            self._costed_god(god)
            pool = self._pool_for(god)
            tier = self._tier_for(god, tool)
            if pool is None:
                return self._remember(god, 0, tool, tier, ref_seq)
            self._check_cooldown(god, tier)
            available = self._balances.get(god, 0)
            if amount > available:
                raise HubError(
                    HubErrorCode.INSUFFICIENT_MANA,
                    f"{tool} costs {amount} mana and {god} has {available}",
                    {"needed": amount, "balance": available},
                )
            self._balances[god] = available - amount
            self._cooldowns[(god, tier)] = self._monotonic()
            if amount > 0:
                await self._record(god, ManaKind.reserve, amount, ref_seq)
            return self._remember(god, amount, tool, tier, ref_seq)

    async def commit(self, reservation_id: str) -> None:
        """Settle a reservation. The mana was taken at reserve time."""
        async with self._lock:
            reservation = self._open(reservation_id)
            reservation.state = _COMMITTED

    async def refund(self, reservation_id: str) -> None:
        """Give back an open reservation. A settled one raises."""
        async with self._lock:
            reservation = self._open(reservation_id)
            if not reservation.free and self._pool_for(reservation.god_id) is not None:
                pool = self._pools[reservation.god_id]
                before = self._balances.get(reservation.god_id, 0)
                self._balances[reservation.god_id] = min(pool.max, before + reservation.amount)
                await self._record(reservation.god_id, ManaKind.refund, reservation.amount, None)
            reservation.state = _REFUNDED

    async def grant(self, god: str, amount: int, kind: str, ref_seq: int | None = None) -> None:
        """Add mana, up to the god's maximum."""
        if isinstance(amount, bool) or not isinstance(amount, int) or amount < 0:
            raise HubError(HubErrorCode.BAD_ARGS, "granted mana must be a whole number >= 0")
        try:
            reason = ManaKind(kind)
        except ValueError:
            raise HubError(HubErrorCode.BAD_ARGS, f"unknown mana kind: {kind}") from None
        async with self._lock:
            self._costed_god(god)
            pool = self._pool_for(god)
            if pool is None:
                logger.debug("mana grant for %s ignored: no mana pool", god)
                return
            before = self._balances.get(god, 0)
            after = min(pool.max, before + amount)
            if after == before:
                return
            self._balances[god] = after
            await self._record(god, reason, after - before, ref_seq)

    # Regeneration.

    async def observe_year(self, year: int) -> int:
        """Note the in-game year and pay regen for each year that passed.

        Returns the number of years paid: 0 before the first observation, for a
        repeated year, and for a new world that went back in time.
        """
        async with self._lock:
            if self._year is None:
                self._year = year
                return 0
            if year <= self._year:
                if year < self._year:
                    self._year = year
                return 0
            years = year - self._year
            self._year = year
            for god_id, pool in self._pools.items():
                if pool.regen_per_year <= 0 or not self._enabled(god_id):
                    continue
                before = self._balances.get(god_id, 0)
                after = min(pool.max, before + pool.regen_per_year * years)
                if after == before:
                    continue
                self._balances[god_id] = after
                await self._record(god_id, ManaKind.regen, after - before, None)
            return years

    # Internals.

    def _costed_god(self, god_id: str) -> pricing.CostedGod | None:
        """Costing identity, or None for a caller that does not spend mana.

        The human is answered first: `registry.get("human")` raises NOT_FOUND.
        """
        if god_id == HUMAN_GOD_ID:
            return HUMAN_REF if HUMAN_GOD_ID in self._pools else None
        identity = self._registry.get(god_id)
        return identity if identity.god_id in self._pools else None

    def _pool_for(self, god_id: str) -> ManaPool | None:
        if god_id == HUMAN_GOD_ID:
            return self._pools.get(HUMAN_GOD_ID) if self._human_uses_mana else None
        self._registry.get(god_id)
        return self._pools.get(god_id)

    def _rival_kingdoms(self, god: pricing.CostedGod) -> set[int]:
        patron = god.patron_kingdom_id
        return {
            identity.patron_kingdom_id
            for identity in self._registry.identities()
            if identity.patron_kingdom_id is not None and identity.patron_kingdom_id != patron
        }

    def _tier_for(self, god_id: str, tool: str) -> TierName:
        """Tier of this tool for this god: the one `price` just computed."""
        remembered = self._tiers.get((god_id, tool))
        if remembered is not None:
            return remembered
        return self._balance.tool_tiers.get(tool, TierName.free)

    def _check_cooldown(self, god_id: str, tier: TierName) -> None:
        configured = getattr(self._balance.cooldowns_s, tier.value)
        since = self._cooldowns.get((god_id, tier))
        if configured <= 0 or since is None:
            return
        elapsed = self._monotonic() - since
        if elapsed < configured:
            raise HubError(
                HubErrorCode.COOLDOWN,
                f"{tier.value} tier is cooling down for {ceil(configured - elapsed)} s",
                {"retry_after_s": ceil(configured - elapsed), "tier": tier.value},
            )

    def _remember(
        self, god_id: str, amount: int, tool: str, tier: TierName, ref_seq: int | None
    ) -> str:
        reservation_id = f"mana-{self._next_id}"
        self._next_id += 1
        self._reservations[reservation_id] = Reservation(
            god_id=god_id, amount=amount, tool=tool, tier=tier, ref_seq=ref_seq
        )
        return reservation_id

    def _open(self, reservation_id: str) -> Reservation:
        reservation = self._reservations.get(reservation_id)
        if reservation is None:
            raise HubError(HubErrorCode.NOT_FOUND, f"unknown reservation: {reservation_id}")
        if reservation.state != _OPEN:
            raise HubError(
                HubErrorCode.BAD_ARGS,
                f"reservation {reservation_id} is already {reservation.state}",
                {"state": reservation.state, "tool": reservation.tool},
            )
        return reservation

    def _enabled(self, god_id: str) -> bool:
        if god_id == HUMAN_GOD_ID:
            return self._human_uses_mana
        return self._registry.is_enabled(god_id)

    async def _record(self, god_id: str, kind: ManaKind, amount: int, ref_seq: int | None) -> None:
        """Append one `ManaEntry` and publish `mana_changed`."""
        balance_after = self._balances.get(god_id, 0)
        if self._writer is not None:
            await self._writer.append(
                ManaEntry(
                    god_id=god_id,
                    kind=kind,
                    amount=amount,
                    balance_after=balance_after,
                    ref_seq=ref_seq,
                    year=self._year,
                    wall_time=self._now(),
                )
            )
        await self._publish(god_id, kind, amount, balance_after)

    async def _publish(self, god_id: str, kind: ManaKind, amount: int, balance_after: int) -> None:
        if self._bus is None:
            return
        try:
            await self._bus.publish(
                Event(
                    seq=1,  # The bus assigns the episode-wide sequence.
                    type=HubEventType.mana_changed,
                    source=EventSource.hub,
                    year=self._year if self._year is not None else 0,
                    game_time=0.0,
                    wall_time=self._now(),
                    rec_time=self._clock.rec_time() if self._clock is not None else None,
                    text=f"{god_id} {kind.value} {amount} mana ({balance_after} left)",
                    params={
                        "kind": kind.value,
                        "amount": amount,
                        "balance_after": balance_after,
                    },
                    caused_by=god_id,
                    attribution=Attribution.direct,
                    importance=MANA_EVENT_IMPORTANCE,
                )
            )
        except Exception as exc:  # noqa: BLE001 - a balance change must not fail on the bus
            logger.warning("mana_changed not published: %s", type(exc).__name__)

    def _now(self) -> datetime:
        if self._clock is not None:
            return self._clock.now_wall()
        return datetime.now(UTC)


def _unowned(_x: int, _y: int) -> int | None:
    """Owner lookup for a ledger built without a kingdom grid."""
    return None
