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

import logging
from typing import Any

from pydantic import ValidationError

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Event, HubEventType
from aigod.contracts.rules import Prophecy, ProphecyState
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode
from aigod.gods.registry import GodIdentity
from aigod.rules.engine import RulesEngine
from aigod.rules.predicate import placeholder_ids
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
        self._records: dict[str, ProphecyRecord] = {}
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

    def _dump(self) -> dict[str, Any]:
        return {
            "items": {
                prophecy_id: {
                    "prophecy": dump_rule(record.prophecy),
                    "created_year": record.created_year,
                    "declared_seq": record.declared_seq,
                    "resolved_seq": record.resolved_seq,
                    "payout": record.payout,
                }
                for prophecy_id, record in self._records.items()
            },
            "next_id": self._next_id,
            "renown": dict(self._renown),
        }

    async def _save(self) -> None:
        self._state.set(RULE_KEY, self._dump())
        await self._state.asave(self._episode)

    async def _save_quietly(self) -> None:
        try:
            await self._save()
        except Exception:
            logger.exception("rules.json could not be saved")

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
        if self._open_count(god_id) >= MAX_OPEN_PER_GOD:
            raise HubError(
                HubErrorCode.RATE_LIMITED,
                f"at most {MAX_OPEN_PER_GOD} open prophecies per god",
            )
        # Evaluated once now, without an event: a condition that already holds is refused.
        if await self._engine.evaluate(condition, event=None):
            raise _bad("condition is already true")
        # The stake leaves the balance now; `commit` at once settles the reservation.
        ledger = self._container.get("mana_ledger")
        reservation_id = await ledger.reserve(god_id, args.stake, "prophesy")
        await ledger.commit(reservation_id)
        prophecy_id = f"pro_{self._next_id}"
        self._next_id += 1
        # The bus assigns seq before dispatch. Skip events already queued at declaration.
        bus_seq = getattr(self._container.get("event_bus"), "_seq", None)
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
            declared_seq=bus_seq if isinstance(bus_seq, int) else None,
        )
        self._records[prophecy_id] = record
        try:
            await self._save()
        except Exception:
            del self._records[prophecy_id]
            raise
        await self._engine.publish(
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
        return record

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
        for record in self._open():
            if event.caused_by == record.prophecy.god_id:
                continue
            if record.declared_seq is not None and event.seq <= record.declared_seq:
                continue
            if await self._check(record, event) is True:
                await self._resolve(record, fulfilled=True, event=event)

    async def on_year(self, year: int) -> None:
        """Check every open prophecy without an event; fail the ones past their deadline."""
        for record in self._open():
            if await self._check(record, None) is True:
                await self._resolve(record, fulfilled=True, event=None, year=year)
            elif year > record.prophecy.deadline_year:
                await self._resolve(record, fulfilled=False, event=None, year=year)

    def _open(self) -> list[ProphecyRecord]:
        return [
            record
            for record in self._records.values()
            if record.prophecy.state == ProphecyState.open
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
        event: Event | None,
        year: int | None = None,
    ) -> None:
        prophecy = record.prophecy
        prophecy.state = ProphecyState.fulfilled if fulfilled else ProphecyState.failed
        prophecy.resolved_year = year if year is not None else self._engine.year
        record.payout = prophecy.stake * 2 if fulfilled else 0
        record.resolved_seq = event.seq if event is not None else None
        if fulfilled:
            self._renown[prophecy.god_id] = self._renown.get(prophecy.god_id, 0) + 1
        # Save the resolution BEFORE paying: a restart never pays a resolved prophecy twice.
        await self._save()
        if fulfilled:
            ledger = self._container.get("mana_ledger")
            await ledger.grant(prophecy.god_id, record.payout, "grant", ref_seq=record.resolved_seq)
        params: dict[str, Any] = {
            "prophecy_id": prophecy.prophecy_id,
            "god_id": prophecy.god_id,
            "outcome": prophecy.state.value,
            "payout": record.payout,
        }
        if event is not None:
            params["event_seq"] = event.seq
        text = (
            f"{prophecy.god_id}'s prophecy came true: {prophecy.text}"
            if fulfilled
            else f"{prophecy.god_id}'s prophecy failed: {prophecy.text}"
        )
        await self._engine.publish(
            HubEventType.prophecy_resolved.value,
            text=text,
            params=params,
            caused_by=prophecy.god_id,
        )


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
