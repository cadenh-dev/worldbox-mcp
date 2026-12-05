"""Prophecy declaration, resolution, stakes and renown.

State lives in `rules.json` under the key `prophecies`:

    {"items": {"pro_1": {"prophecy": <Prophecy>, "created_year": 12,
                          "declared_seq": 40, "resolved_seq": null, "payout": 0}},
     "next_id": 2,
     "renown": {"ignis": 1}}

The stake is paid at declaration (`reserve` + `commit` at once, so the `reserve`
ManaEntry makes it restart-safe). A prophecy is resolved exactly once: its state
is saved BEFORE the payout is granted, so a hub restart never pays twice.

An event caused by the prophet never fulfils its own prophecy, and neither does
an event at or below the bus seq at declaration. On a year tick every open
prophecy is checked without an event first (fulfilment wins over expiry in the
same tick) and then failed when the year passed its deadline.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Coroutine
from dataclasses import replace
from typing import Any

from anyio import CancelScope
from anyio.lowlevel import checkpoint_if_cancelled
from pydantic import ValidationError

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Event, HubEventType
from aigod.contracts.rules import (
    AllLeaf,
    AnyLeaf,
    EventLeaf,
    ExistsLeaf,
    NotLeaf,
    Predicate,
    Prophecy,
    ProphecyState,
    StatLeaf,
    YearLeaf,
)
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode
from aigod.gods.registry import HUMAN_GOD_ID, GodIdentity
from aigod.rules.engine import RulesEngine
from aigod.rules.predicate import compare, placeholder_ids
from aigod.rules.prophecies.models import (
    DEADLINE_MAX_YEARS,
    DEADLINE_MIN_YEARS,
    MAX_OPEN_PER_GOD,
    RULE_KEY,
    ProphecyRecord,
    ProphesyArgs,
)
from aigod.rules.state import RulesState, dump_rule

logger = logging.getLogger(__name__)


class ProphecyManager:
    """Declares, lists and resolves prophecies. Registered with the rules engine."""

    def __init__(
        self,
        *,
        engine: RulesEngine,
        state: RulesState,
        episode: Episode,
        container: ServiceContainer,
    ) -> None:
        self._engine = engine
        self._state = state
        self._episode = episode
        self._container = container
        self._lock = asyncio.Lock()
        self._records: dict[str, ProphecyRecord] = {}
        self._pending_payouts: dict[str, ProphecyRecord] = {}
        self._renown: dict[str, int] = {}
        self._next_id = 1
        self._predicate_errors: set[tuple[str, HubErrorCode]] = set()
        self._load()

    # --- persistence --------------------------------------------------------------------

    def _load(self) -> None:
        stored = self._state.get(RULE_KEY)
        if not isinstance(stored, dict):
            return
        next_id = stored.get("next_id")
        if isinstance(next_id, int) and not isinstance(next_id, bool) and next_id > 0:
            self._next_id = next_id
        renown = stored.get("renown")
        if isinstance(renown, dict):
            for god_id, value in renown.items():
                if (
                    isinstance(god_id, str)
                    and isinstance(value, int)
                    and not isinstance(value, bool)
                ):
                    self._renown[god_id] = value
        items = stored.get("items")
        for prophecy_id, row in items.items() if isinstance(items, dict) else ():
            try:
                record = ProphecyRecord(
                    prophecy=Prophecy.model_validate(row["prophecy"]),
                    created_year=row.get("created_year"),
                    declared_seq=row.get("declared_seq"),
                    resolved_seq=row.get("resolved_seq"),
                    payout=int(row.get("payout", 0)),
                )
            except (ValidationError, KeyError, TypeError, ValueError, AttributeError):
                logger.error("prophecy %s in rules.json is invalid and was skipped", prophecy_id)
                continue
            self._records[record.prophecy.prophecy_id] = record
            self._next_id = max(self._next_id, _number(record.prophecy.prophecy_id) + 1)

    @staticmethod
    def _dump(
        records: dict[str, ProphecyRecord], renown: dict[str, int], next_id: int
    ) -> dict[str, Any]:
        return {
            "items": {
                prophecy_id: {
                    "prophecy": dump_rule(record.prophecy),
                    "created_year": record.created_year,
                    "declared_seq": record.declared_seq,
                    "resolved_seq": record.resolved_seq,
                    "payout": record.payout,
                }
                for prophecy_id, record in records.items()
            },
            "next_id": next_id,
            "renown": dict(renown),
        }

    async def _save(self, data: dict[str, Any]) -> None:
        previous = self._state.get(RULE_KEY, {"items": {}, "next_id": 1, "renown": {}})
        self._state.set(RULE_KEY, data)
        try:
            await self._state.asave(self._episode)
        except (Exception, asyncio.CancelledError):
            # Other rules also save this shared state.
            self._state.set(RULE_KEY, previous)
            raise

    # --- tools --------------------------------------------------------------------------

    async def declare(self, identity: GodIdentity, args: ProphesyArgs) -> ProphecyRecord:
        """Validate, charge the stake and record a new prophecy for `identity`."""
        god_id = identity.god_id
        condition = args.condition
        left = placeholder_ids(condition)
        if left:
            raise _bad(f"unresolved id placeholder: {left[0]}")
        year = await self._engine.current_year()  # an unknown year lets its HubError through
        deadline = args.deadline_year
        if not year + DEADLINE_MIN_YEARS <= deadline <= year + DEADLINE_MAX_YEARS:
            raise _bad(
                f"deadline_year {deadline} must be between {year + DEADLINE_MIN_YEARS} "
                f"and {year + DEADLINE_MAX_YEARS} (current year {year})"
            )
        if _true_by_time_alone(condition, year, deadline):
            raise _bad("the condition can come true by time alone")
        if await self._engine.evaluator.evaluate(condition, event=None, year=year):
            raise _bad("condition is already true")
        async with self._lock:
            if self._open_count(god_id) >= MAX_OPEN_PER_GOD:
                raise HubError(
                    HubErrorCode.RATE_LIMITED,
                    f"at most {MAX_OPEN_PER_GOD} open prophecies per god",
                )
            prophecy_id = f"pro_{self._next_id}"
            record = ProphecyRecord(
                prophecy=Prophecy(
                    prophecy_id=prophecy_id,
                    god_id=god_id,
                    text=args.text,
                    condition=condition,
                    deadline_year=deadline,
                    stake=args.stake,
                    state=ProphecyState.open,
                ),
                created_year=year,
            )
            cancelled = await self._escrow_and_save(record)
        _, publish_cancelled = await _finish_shielded(
            self._engine.publish(
                HubEventType.prophecy_declared.value,
                text=f"{god_id} prophesies: {args.text}",
                params={
                    "prophecy_id": prophecy_id,
                    "god_id": god_id,
                    "text": args.text,
                    "deadline_year": deadline,
                    "stake": args.stake,
                },
                caused_by=god_id,
            )
        )
        if cancellation := cancelled or publish_cancelled:
            raise cancellation
        await checkpoint_if_cancelled()
        return record

    async def _escrow_and_save(self, record: ProphecyRecord) -> asyncio.CancelledError | None:
        prophecy = record.prophecy
        ledger = self._container.get("mana_ledger")
        reservation, cancelled = await _finish_shielded(
            ledger.reserve(prophecy.god_id, prophecy.stake, "prophesy")
        )
        try:
            await _check_cancelled(cancelled)
            _, cancelled = await _finish_shielded(ledger.commit(reservation))
            await _check_cancelled(cancelled)
            # Skip events already queued when the declaration is recorded.
            bus_seq = getattr(self._container.get("event_bus"), "_seq", None)
            record.declared_seq = bus_seq if isinstance(bus_seq, int) else None
            rows = {**self._records, prophecy.prophecy_id: record}
            _, cancelled = await _finish_shielded(
                self._save(self._dump(rows, self._renown, self._next_id + 1))
            )
        except (Exception, asyncio.CancelledError):
            await self._refund_or_log(reservation, record)
            raise

        try:
            await _check_cancelled(cancelled)
        except asyncio.CancelledError as exc:
            # A shielded write may finish after cancellation. Remove its record before refunding.
            cancelled = exc
            try:
                await _finish_shielded(
                    self._save(self._dump(self._records, self._renown, self._next_id))
                )
            except Exception:
                # A failed rollback leaves the saved declaration and its stake in place.
                logger.exception("could not roll back declaration %s", prophecy.prophecy_id)
            else:
                await self._refund_or_log(reservation, record)
                raise
        self._records[prophecy.prophecy_id] = record
        self._next_id += 1
        return cancelled

    async def _refund_or_log(self, reservation: str, record: ProphecyRecord) -> None:
        """Refund a failed declaration; a failing refund is logged, not raised."""
        prophecy = record.prophecy
        try:
            await _finish_shielded(self._refund(reservation, record))
        except (Exception, asyncio.CancelledError):
            logger.exception(
                "could not refund %s mana to %s for declaration %s",
                prophecy.stake,
                prophecy.god_id,
                prophecy.prophecy_id,
            )

    async def _refund(self, reservation: str, record: ProphecyRecord) -> None:
        ledger = self._container.get("mana_ledger")
        try:
            await ledger.refund(reservation)
        except HubError as exc:
            if exc.code != HubErrorCode.BAD_ARGS or exc.detail.get("state") != "committed":
                raise
            # The ledger can refund only open reservations. Restore a committed stake as credit.
            prophecy = record.prophecy
            await ledger.grant(prophecy.god_id, prophecy.stake, "refund")

    def page(
        self, *, state: ProphecyState | None, limit: int, offset: int
    ) -> tuple[list[ProphecyRecord], int, bool]:
        """A page of every prophecy (all are public), newest first."""
        rows = [
            record
            for record in self._records.values()
            if state is None or record.prophecy.state == state
        ]
        rows.sort(key=_order_key, reverse=True)
        total = len(rows)
        return rows[offset : offset + limit], total, offset + limit < total

    def renown(self) -> dict[str, int]:
        """Fulfilled-prophecy counts per god."""
        return dict(self._renown)

    def get(self, prophecy_id: str) -> ProphecyRecord | None:
        """One record, or None."""
        return self._records.get(prophecy_id)

    def _open_count(self, god_id: str) -> int:
        return sum(
            1
            for record in self._records.values()
            if record.prophecy.god_id == god_id and record.prophecy.state == ProphecyState.open
        )

    # --- engine handler -----------------------------------------------------------------

    async def on_event(self, event: Event) -> None:
        """Fulfil each open prophecy whose condition matches `event`."""
        year = event.year or self._engine.year or None
        for record in await self._open():
            if event.caused_by == record.prophecy.god_id:
                continue
            if record.declared_seq is not None and event.seq <= record.declared_seq:
                continue
            try:
                if await self._check(record, event) is True:
                    if year is None:
                        try:
                            year = await self._engine.current_year()
                        except HubError:
                            year = 0
                    await self._resolve(record, fulfilled=True, year=year, event_seq=event.seq)
            except Exception:
                logger.exception("event check failed for prophecy %s", record.prophecy.prophecy_id)
        await self.flush_payouts()

    async def on_year(self, year: int) -> None:
        """Check every open prophecy without an event; fail the ones past their deadline."""
        for record in await self._open():
            try:
                holds = await self._check(record, None)
                if holds is True or (holds is False and year > record.prophecy.deadline_year):
                    await self._resolve(record, fulfilled=holds, year=year)
            except Exception:
                logger.exception("year check failed for prophecy %s", record.prophecy.prophecy_id)
        await self.flush_payouts()

    async def _open(self) -> list[ProphecyRecord]:
        async with self._lock:
            return [
                record
                for prophecy_id, record in self._records.items()
                if record.prophecy.state == ProphecyState.open
                and prophecy_id not in self._pending_payouts
            ]

    async def _check(self, record: ProphecyRecord, event: Event | None) -> bool | None:
        """Evaluate a prophecy's condition; a `HubError` leaves it open (None)."""
        try:
            return await self._engine.evaluate(record.prophecy.condition, event=event)
        except Exception as exc:
            code = exc.code if isinstance(exc, HubError) else HubErrorCode.INTERNAL
            key = (record.prophecy.prophecy_id, code)
            level = logging.DEBUG if key in self._predicate_errors else logging.WARNING
            self._predicate_errors.add(key)
            logger.log(level, "prophecy %s could not be checked (%s): %s", key[0], code, exc)
            return None

    async def _resolve(
        self,
        record: ProphecyRecord,
        *,
        fulfilled: bool,
        year: int,
        event_seq: int | None = None,
    ) -> None:
        """Decide the outcome once and keep it pending until the save succeeds."""
        prophecy = record.prophecy
        prophecy_id = prophecy.prophecy_id
        async with self._lock:
            if self._records[prophecy_id] is not record or prophecy_id in self._pending_payouts:
                return
            payout = (
                prophecy.stake * 2 if fulfilled and await self._has_pool(prophecy.god_id) else 0
            )
            resolved = prophecy.model_copy(
                update={
                    "state": ProphecyState.fulfilled if fulfilled else ProphecyState.failed,
                    "resolved_year": year,
                }
            )
            self._pending_payouts[prophecy_id] = replace(
                record, prophecy=resolved, payout=payout, resolved_seq=event_seq
            )

    async def _has_pool(self, god_id: str) -> bool:
        if god_id == HUMAN_GOD_ID:
            return (await self._container.get("mana_ledger").status(god_id))["max"] > 0
        return self._container.get("god_registry").get(god_id).config.mana is not None

    async def flush_payouts(self) -> None:
        """Retry pending resolutions on ticks and before the hub shuts down."""
        if self._pending_payouts:
            _, cancelled = await _finish_shielded(self._flush_payouts())
            await _check_cancelled(cancelled)

    async def _flush_payouts(self) -> None:
        async with self._lock:
            if not self._pending_payouts:
                return
            payouts = self._pending_payouts
            records = {**self._records, **payouts}
            renown = dict(self._renown)
            for record in payouts.values():
                if record.payout:
                    god_id = record.prophecy.god_id
                    renown[god_id] = renown.get(god_id, 0) + 1
            try:
                await self._save(self._dump(records, renown, self._next_id))
            except Exception:
                logger.exception("could not save prophecy resolutions")
                return
            self._records = records
            self._renown = renown
            self._pending_payouts = {}
        for record in payouts.values():
            try:
                await self._pay_and_publish(record)
            except Exception:
                logger.exception("could not publish resolution for %s", record.prophecy.prophecy_id)

    async def _pay_and_publish(self, record: ProphecyRecord) -> None:
        prophecy = record.prophecy
        if record.payout:
            ledger = self._container.get("mana_ledger")
            try:
                await ledger.grant(
                    prophecy.god_id, record.payout, "grant", ref_seq=record.resolved_seq
                )
            except Exception:
                # A grant may have credited the balance before raising.
                logger.exception("payout failed for prophecy %s", prophecy.prophecy_id)
        params: dict[str, Any] = {
            "prophecy_id": prophecy.prophecy_id,
            "god_id": prophecy.god_id,
            "outcome": prophecy.state.value,
            "payout": record.payout,
        }
        if record.resolved_seq is not None:
            params["event_seq"] = record.resolved_seq
        text = (
            f"{prophecy.god_id}'s prophecy came true: {prophecy.text}"
            if prophecy.state == ProphecyState.fulfilled
            else f"{prophecy.god_id}'s prophecy failed: {prophecy.text}"
        )
        await self._engine.publish(
            HubEventType.prophecy_resolved.value,
            text=text,
            params=params,
            caused_by=prophecy.god_id,
        )


async def _finish_shielded[T](
    operation: Coroutine[Any, Any, T],
) -> tuple[T, asyncio.CancelledError | None]:
    """Finish an operation while deferring both task and AnyIO cancellation."""
    cancelled = None
    with CancelScope(shield=True):
        task = asyncio.create_task(operation)
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError as exc:
                cancelled = exc
            except Exception:
                break
    if cancelled is not None and not task.cancelled() and task.exception() is not None:
        raise cancelled from task.exception()
    return task.result(), cancelled


async def _check_cancelled(cancelled: asyncio.CancelledError | None) -> None:
    if cancelled is not None:
        raise cancelled
    await checkpoint_if_cancelled()


def _true_by_time_alone(condition: Predicate, first_year: int, last_year: int) -> bool:
    """True when `condition` holds in some year with every event, stat and exists leaf false."""
    return any(_holds(condition.root, year) for year in range(first_year, last_year + 1))


def _holds(node: object, year: int) -> bool:
    if isinstance(node, YearLeaf):
        return compare(node.year.op, year, node.year.value)
    if isinstance(node, EventLeaf | StatLeaf | ExistsLeaf):
        return False
    if isinstance(node, AllLeaf):
        return all(_holds(child.root, year) for child in node.all)
    if isinstance(node, AnyLeaf):
        return any(_holds(child.root, year) for child in node.any)
    if isinstance(node, NotLeaf):
        return not _holds(node.not_.root, year)
    raise HubError(HubErrorCode.INTERNAL, "unknown predicate node")


def _bad(message: str) -> HubError:
    return HubError(HubErrorCode.BAD_ARGS, message)


def _number(prophecy_id: str) -> int:
    tail = prophecy_id.rpartition("_")[2]
    return int(tail) if tail.isdigit() else 0


def _order_key(record: ProphecyRecord) -> tuple[int, int]:
    """Newest first: by the bus seq at declaration, else by the id number."""
    declared = record.declared_seq
    seq = declared if isinstance(declared, int) else 0
    return (seq, _number(record.prophecy.prophecy_id))
