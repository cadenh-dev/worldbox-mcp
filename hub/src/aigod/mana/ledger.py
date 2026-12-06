"""Mana balances, reservations, cooldowns, and `mana.jsonl`. CONTRACTS.md section 7.

The hub has one ledger. `price` is synchronous and reads the cached kingdom
grid; the async methods take a lock, so two gods calling at once cannot spend
the same mana twice.

- `price` remembers the tier it priced, keyed by the god, the tool, and the
  amount, so the `reserve` that follows takes the tier of that exact cost even
  when calls interleave. `quote` answers the same price without remembering
  anything; `mana_status` uses it so a status read cannot disturb a call.
- `reserve` checks the tier cooldown, checks the balance, takes the mana,
  stores the reservation, and records a `reserve` line.
- `commit` finalizes an open reservation. It changes no balance, because the
  mana was taken at reserve time, so it appends no `ManaEntry` and a commit is
  all-or-nothing.
- `refund` returns an open reservation's mana, gives back the tier cooldown the
  reservation took, and records the mana actually credited. Committing or
  refunding the same reservation twice raises, because a call is settled once;
  settled reservations are dropped and only their id and state stay in a
  bounded memory.
- Roles that do not spend mana (director, narrator, observer, and the human
  unless `human_uses_mana` is on) price at 0 and get a no-op reservation.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import OrderedDict, deque
from collections.abc import Awaitable, Callable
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
from aigod.gods.registry import AUDIENCE_GOD_ID, HUMAN_GOD_ID, GodIdentity
from aigod.mana import pricing
from aigod.mana.pricing import OwnerAt

logger = logging.getLogger(__name__)

MANA_LOG_NAME = "mana.jsonl"
MANA_EVENT_IMPORTANCE = 10
TIERS = (TierName.free, TierName.minor, TierName.moderate, TierName.major, TierName.cataclysm)

# Tiers that `price` remembered for a later `reserve`, per (god, tool, amount).
PENDING_QUOTES = 8
PENDING_KEYS = 256
# Settled reservation ids kept so a second commit or refund still raises BAD_ARGS.
SETTLED_MEMORY = 1024

_COMMITTED = "committed"
_REFUNDED = "refunded"


class GodLookup(Protocol):
    """The part of `GodRegistry` the ledger uses."""

    def get(self, god_id: str) -> GodIdentity: ...

    def identities(self) -> list[GodIdentity]: ...

    def is_enabled(self, god_id: str) -> bool: ...


@dataclass(frozen=True, slots=True)
class _SyntheticRef:
    """Costing identity for a caller without a patron kingdom."""

    role: Role
    patron_kingdom_id: int | None = None


HUMAN_REF = _SyntheticRef(Role.human)
AUDIENCE_REF = _SyntheticRef(Role.audience)


@dataclass
class Reservation:
    """One held cost, from `reserve` to `commit` or `refund`."""

    god_id: str
    amount: int
    tool: str
    tier: TierName | None
    ref_seq: int | None
    started_at: float | None = None
    previous_cooldown: float | None = None

    @property
    def free(self) -> bool:
        """True when nothing was taken, so nothing has to be given back."""
        return self.amount == 0


class ManaLedger:
    """`ManaLedger` for the hub: balances, reservations, cooldowns, regen.

    Balances start at `mana.start` of each god that has a `mana` pool in
    `gods.toml`. The human and audience have separate optional pools.
    Callers without a pool pay 0. Every pool is capped at its maximum.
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
        audience_pool: ManaPool | None = None,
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
        self._settled: OrderedDict[str, tuple[str, str]] = OrderedDict()
        self._cooldowns: dict[tuple[str, TierName], float] = {}
        self._quotes: dict[tuple[str, str, int], deque[TierName]] = {}
        self._next_id = 1
        self._year: int | None = None
        self._paid_through: int | None = None
        self._regen_lock = asyncio.Lock()
        self._regen_hook: Callable[[int, int], Awaitable[None]] | None = None
        for identity in registry.identities():
            pool = identity.config.mana
            if pool is not None:
                self._pools[identity.god_id] = pool
                self._balances[identity.god_id] = pool.start
        if human_uses_mana and human_pool is not None:
            self._pools[HUMAN_GOD_ID] = human_pool
            self._balances[HUMAN_GOD_ID] = human_pool.start
        if audience_pool is not None:
            self._pools[AUDIENCE_GOD_ID] = audience_pool
            self._balances[AUDIENCE_GOD_ID] = audience_pool.start

    # Reading.

    def collected_balance(self, god_id: str) -> int:
        """The stored balance. No registry lookup: for internal bookkeeping."""
        return self._balances.get(god_id, 0)

    def open_reservations(self) -> int:
        """How many reservations are still waiting for `commit` or `refund`."""
        return len(self._reservations)

    def settled_ids(self) -> int:
        """How many settled reservation ids are still remembered."""
        return len(self._settled)

    def year(self) -> int | None:
        """Last in-game year seen by the regen task, for `mana.jsonl` lines."""
        return self._year

    def forget_year(self) -> None:
        """Clear the last year and the paid-through year after a no-world poll."""
        self._year = None
        self._paid_through = None

    def price(
        self,
        god: str,
        tool: str,
        args: dict[str, Any],
        *,
        price_key: str | None = None,
        units: int = 1,
    ) -> int:
        """Cost of one call, remembered for the `reserve` that follows it."""
        return self._quote(god, tool, args, price_key=price_key, units=units, remember=True)

    def quote(
        self,
        god: str,
        tool: str,
        args: dict[str, Any],
        *,
        price_key: str | None = None,
        units: int = 1,
    ) -> int:
        """Cost of one call, remembered for nothing: for examples and previews."""
        return self._quote(god, tool, args, price_key=price_key, units=units, remember=False)

    async def balance(self, god: str) -> int:
        """Current mana for configured and synthetic callers."""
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
        if isinstance(amount, bool) or not isinstance(amount, int) or amount < 0:
            raise HubError(HubErrorCode.BAD_ARGS, "reserved mana must be a whole number >= 0")
        async with self._lock:
            self._costed_god(god)
            pool = self._pool_for(god)
            tier = self._claim_tier(god, tool, amount)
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
            started_at = self._monotonic()
            previous = self._cooldowns.get((god, tier))
            self._cooldowns[(god, tier)] = started_at
            # Stored before the log line: a failed write must not lose the mana.
            reservation_id = self._remember(
                god, amount, tool, tier, ref_seq, started_at=started_at, previous=previous
            )
            if amount > 0:
                await self._record(god, ManaKind.reserve, amount, ref_seq)
            return reservation_id

    async def commit(self, reservation_id: str) -> None:
        """Settle a reservation. It changes no balance, so nothing is logged."""
        async with self._lock:
            reservation = self._open(reservation_id)
            self._settle(reservation_id, reservation, _COMMITTED)

    async def refund(self, reservation_id: str) -> None:
        """Give back an open reservation's mana and cooldown. A settled one raises."""
        async with self._lock:
            reservation = self._open(reservation_id)
            pool = self._pool_for(reservation.god_id)
            credited = 0
            if not reservation.free and pool is not None:
                before = self._balances.get(reservation.god_id, 0)
                after = min(pool.max, before + reservation.amount)
                self._balances[reservation.god_id] = after
                credited = after - before
            self._release_cooldown(reservation)
            self._settle(reservation_id, reservation, _REFUNDED)
            if credited > 0:
                await self._record(
                    reservation.god_id, ManaKind.refund, credited, reservation.ref_seq
                )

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

    def set_regen_hook(self, hook: Callable[[int, int], Awaitable[None]]) -> None:
        """Register a hook for each year change: `(year, years_paid)`.

        `years_paid` is 0 on a baseline, a rewind or a replayed year.
        """
        self._regen_hook = hook

    async def observe_year(self, year: int) -> int:
        """Pay regen only for years beyond the current baseline's high-water mark.

        The hook receives the observed year and number of years paid on every
        change, including the baseline, rewinds, and replays that pay zero.
        Repeated observations of the same year skip the hook.
        """
        async with self._regen_lock:
            if year == self._year:
                return 0
            paid_through = self._paid_through
            years = 0
            if paid_through is None or year <= paid_through:
                self._year = year
                if paid_through is None:
                    self._paid_through = year
            else:
                async with self._lock:
                    self._year = year
                    # A no-world poll can clear the baseline while we wait for the lock.
                    paid_through = self._paid_through
                    years = 0 if paid_through is None else year - paid_through
                    # Claim these years before any balance change can yield to cancellation.
                    self._paid_through = year
                    if years:
                        for god_id, pool in self._pools.items():
                            if pool.regen_per_year <= 0 or not self._enabled(god_id):
                                continue
                            before = self._balances.get(god_id, 0)
                            after = min(pool.max, before + pool.regen_per_year * years)
                            if after == before:
                                continue
                            self._balances[god_id] = after
                            await self._record(god_id, ManaKind.regen, after - before, None)
            if self._regen_hook is not None:
                await self._regen_hook(year, years)
            return years

    # Internals.

    def _quote(
        self,
        god: str,
        tool: str,
        args: dict[str, Any],
        *,
        price_key: str | None,
        units: int,
        remember: bool,
    ) -> int:
        identity = self._costed_god(god)
        if identity is None:
            return 0
        tier = pricing.tier_of(tool, price_key, args, self._balance)
        cost = pricing.price(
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
        if remember:
            self._keep_tier(god, tool, cost, tier)
        return cost

    def _keep_tier(self, god_id: str, tool: str, amount: int, tier: TierName) -> None:
        """Queue the tier for the `reserve` that matches this god, tool and amount."""
        key = (god_id, tool, amount)
        pending = self._quotes.get(key)
        if pending is None:
            if len(self._quotes) >= PENDING_KEYS:
                self._quotes.pop(next(iter(self._quotes)), None)
            pending = deque(maxlen=PENDING_QUOTES)
            self._quotes[key] = pending
        pending.append(tier)

    def _claim_tier(self, god_id: str, tool: str, amount: int) -> TierName:
        """The tier priced for this exact cost, else the tool's own row."""
        key = (god_id, tool, amount)
        pending = self._quotes.get(key)
        if pending:
            tier = pending.popleft()
            if not pending:
                self._quotes.pop(key, None)
            return tier
        return self._balance.tool_tiers.get(tool, TierName.free)

    def _costed_god(self, god_id: str) -> pricing.CostedGod | None:
        """Costing identity, or None for a caller that does not spend mana.

        Synthetic callers are resolved before looking in the registry.
        """
        if god_id == HUMAN_GOD_ID:
            return HUMAN_REF if HUMAN_GOD_ID in self._pools else None
        if god_id == AUDIENCE_GOD_ID:
            return AUDIENCE_REF if AUDIENCE_GOD_ID in self._pools else None
        identity = self._registry.get(god_id)
        return identity if identity.god_id in self._pools else None

    def _pool_for(self, god_id: str) -> ManaPool | None:
        if god_id == HUMAN_GOD_ID:
            return self._pools.get(HUMAN_GOD_ID) if self._human_uses_mana else None
        if god_id == AUDIENCE_GOD_ID:
            return self._pools.get(AUDIENCE_GOD_ID)
        self._registry.get(god_id)
        return self._pools.get(god_id)

    def _rival_kingdoms(self, god: pricing.CostedGod) -> set[int]:
        patron = god.patron_kingdom_id
        return {
            identity.patron_kingdom_id
            for identity in self._registry.identities()
            if identity.patron_kingdom_id is not None and identity.patron_kingdom_id != patron
        }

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
        self,
        god_id: str,
        amount: int,
        tool: str,
        tier: TierName,
        ref_seq: int | None,
        *,
        started_at: float | None = None,
        previous: float | None = None,
    ) -> str:
        reservation_id = f"mana-{self._next_id}"
        self._next_id += 1
        self._reservations[reservation_id] = Reservation(
            god_id=god_id,
            amount=amount,
            tool=tool,
            tier=tier,
            ref_seq=ref_seq,
            started_at=started_at,
            previous_cooldown=previous,
        )
        return reservation_id

    def _open(self, reservation_id: str) -> Reservation:
        reservation = self._reservations.get(reservation_id)
        if reservation is not None:
            return reservation
        settled = self._settled.get(reservation_id)
        if settled is not None:
            state, tool = settled
            raise HubError(
                HubErrorCode.BAD_ARGS,
                f"reservation {reservation_id} is already {state}",
                {"state": state, "tool": tool},
            )
        raise HubError(HubErrorCode.NOT_FOUND, f"unknown reservation: {reservation_id}")

    def _settle(self, reservation_id: str, reservation: Reservation, state: str) -> None:
        """Drop the reservation and remember its id and state, up to a bound."""
        self._reservations.pop(reservation_id, None)
        self._settled[reservation_id] = (state, reservation.tool)
        while len(self._settled) > SETTLED_MEMORY:
            self._settled.popitem(last=False)

    def _release_cooldown(self, reservation: Reservation) -> None:
        """Give back the stamp this reservation set, unless a later call replaced it."""
        if reservation.tier is None or reservation.started_at is None:
            return
        key = (reservation.god_id, reservation.tier)
        if self._cooldowns.get(key) != reservation.started_at:
            return
        if reservation.previous_cooldown is None:
            self._cooldowns.pop(key, None)
        else:
            self._cooldowns[key] = reservation.previous_cooldown

    def _enabled(self, god_id: str) -> bool:
        if god_id == HUMAN_GOD_ID:
            return self._human_uses_mana
        if god_id == AUDIENCE_GOD_ID:
            return AUDIENCE_GOD_ID in self._pools
        return self._registry.is_enabled(god_id)

    async def _record(self, god_id: str, kind: ManaKind, amount: int, ref_seq: int | None) -> None:
        """Append one `ManaEntry` and publish `mana_changed`. Never raises.

        The balance has already changed, so a failed write loses a log line,
        not mana: it is reported and the call continues.
        """
        balance_after = self._balances.get(god_id, 0)
        if self._writer is not None:
            try:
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
            except Exception as exc:  # noqa: BLE001 - a log write must not lose mana
                logger.warning("mana.jsonl line dropped: %s", type(exc).__name__)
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
                        "god_id": god_id,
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
