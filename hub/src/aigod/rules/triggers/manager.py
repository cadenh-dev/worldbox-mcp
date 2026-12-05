"""Trigger bookkeeping and firing.

State lives in `rules.json` under the key `triggers`:

    {"next_id": 3, "rules": {"trg_1": {"rule": <TriggerRule>, "fires": 0,
                                       "created_year": 12, "last_event_seq": null}}}

A fire is claimed and saved BEFORE the tool runs, so a hub that dies mid-fire never
fires the same trigger twice. Attempts count toward `max_fires` unless the pipeline
rejects them for turn order or cooldown. A failed attempt goes through the pipeline,
which refunds its mana, and is reported as `trigger_fired` with `ok=false` and the
error code.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Event, HubEventType
from aigod.contracts.rules import (
    AtYear,
    InYears,
    Predicate,
    Repeat,
    TriggerRule,
    TriggerState,
    TriggerThen,
)
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode
from aigod.gods.permissions import can_use
from aigod.gods.registry import HUMAN_GOD_ID, GodIdentity
from aigod.rules.engine import RulesEngine
from aigod.rules.predicate import placeholder_ids
from aigod.rules.state import RulesState, dump_rule
from aigod.rules.triggers.models import (
    MAX_ARMED_PER_GOD,
    MAX_FIRES,
    RULE_KEY,
    TriggerCreateArgs,
)

logger = logging.getLogger(__name__)

INTENT_KEY = "intent"
# Finished records kept per god in `rules.json`; older ones are dropped on save.
FINISHED_KEPT = 100


@dataclass
class TriggerRecord:
    """One trigger and what the engine remembers about it."""

    rule: TriggerRule
    fires: int = 0
    created_year: int | None = None
    last_event_seq: int | None = None
    # The state a reader sees when it differs from the stored one (`trigger_list`).
    read_state: TriggerState | None = None

    def view(self) -> dict[str, Any]:
        """The compact JSON a god sees."""
        rule = dump_rule(self.rule)
        rule.pop("mana_on_fire", None)
        rule["fires"] = self.fires
        if self.created_year is not None:
            rule["created_year"] = self.created_year
        if self.read_state is not None:
            rule["state"] = self.read_state.value
        return rule


class TriggerManager:
    """Creates, lists, cancels and fires triggers. Registered with the rules engine."""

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
        self._records: dict[str, TriggerRecord] = {}
        self._pending_terminal_fires: set[str] = set()
        self._predicate_errors: set[tuple[str, HubErrorCode]] = set()
        self._next_id = 1
        self._load()

    # --- persistence --------------------------------------------------------------------

    def _load(self) -> None:
        stored = self._state.get(RULE_KEY)
        if not isinstance(stored, dict):
            return
        next_id = stored.get("next_id")
        if isinstance(next_id, int) and not isinstance(next_id, bool) and next_id > 0:
            self._next_id = next_id
        rows = stored.get("rules")
        for rule_id, row in rows.items() if isinstance(rows, dict) else ():
            try:
                record = TriggerRecord(
                    rule=TriggerRule.model_validate(row["rule"]),
                    fires=int(row.get("fires", 0)),
                    created_year=row.get("created_year"),
                    last_event_seq=row.get("last_event_seq"),
                )
            except (ValidationError, KeyError, TypeError, ValueError, AttributeError):
                logger.error("trigger %s in rules.json is invalid and was skipped", rule_id)
                continue
            self._records[record.rule.rule_id] = record
            self._next_id = max(self._next_id, _number(record.rule.rule_id) + 1)

    def _dump(self) -> dict[str, Any]:
        return {
            "next_id": self._next_id,
            "rules": {
                rule_id: {
                    "rule": dump_rule(record.rule),
                    "fires": record.fires,
                    "created_year": record.created_year,
                    "last_event_seq": record.last_event_seq,
                }
                for rule_id, record in self._kept()
            },
        }

    def _kept(self) -> list[tuple[str, TriggerRecord]]:
        """The records `rules.json` holds: every armed one and the newest finished ones.

        A finished record (`fired`, `cancelled`, `expired`) stays only while it is
        among the newest `FINISHED_KEPT` of its god, so the file cannot grow forever.
        A fire that is still provisional keeps its slot for the rollback.
        """
        kept: list[tuple[str, TriggerRecord]] = []
        finished: dict[str, list[tuple[str, TriggerRecord]]] = {}
        for rule_id, record in self._records.items():
            armed = record.rule.state == TriggerState.armed
            if armed or rule_id in self._pending_terminal_fires:
                kept.append((rule_id, record))
            else:
                finished.setdefault(record.rule.god_id, []).append((rule_id, record))
        for rows in finished.values():
            rows.sort(key=lambda row: _number(row[0]), reverse=True)
            kept.extend(rows[:FINISHED_KEPT])
        # Creation order in the file: `_load` rebuilds the records in this order.
        kept.sort(key=lambda row: _number(row[0]))
        return kept

    async def _save(self) -> None:
        self._state.set(RULE_KEY, self._dump())
        await self._state.asave(self._episode)

    async def _save_quietly(self) -> None:
        try:
            await self._save()
        except Exception:
            logger.exception("rules.json could not be saved")

    # --- tools --------------------------------------------------------------------------

    async def create(self, identity: GodIdentity, args: TriggerCreateArgs) -> TriggerRecord:
        """Validate and arm a trigger for `identity`. Raises `HubError` BAD_ARGS when invalid."""
        self._check_then(identity, args.then)
        when = args.when
        timed = isinstance(when, AtYear | InYears)
        if args.repeat == Repeat.once:
            if args.max_fires not in (None, 1):
                raise _bad("max_fires needs repeat=every")
            max_fires = 1
        else:
            if timed:
                raise _bad("a timed trigger fires once; use repeat=once")
            max_fires = MAX_FIRES if args.max_fires is None else args.max_fires
        if isinstance(when, Predicate):
            left = placeholder_ids(when)
            if left:
                raise _bad(f"unresolved id placeholder: {left[0]}")
        year = self._engine.year
        if timed or args.expires_year is not None:
            year = await self._engine.current_year()
        at_year: int | None = None
        if isinstance(when, AtYear | InYears):
            at_year = when.at_year if isinstance(when, AtYear) else year + when.in_years
            if at_year <= year:
                raise _bad(f"the trigger year {at_year} must be after the current year {year}")
            when = AtYear(at_year=at_year)
        if args.expires_year is not None:
            if args.expires_year < year:
                raise _bad(f"expires_year {args.expires_year} is already past (year {year})")
            if at_year is not None and args.expires_year < at_year:
                raise _bad("expires_year is before the year the trigger fires")
        # No await from here to the insert: the cap check and the insert are one step.
        if self._armed_count(identity.god_id) >= MAX_ARMED_PER_GOD:
            raise _bad(
                f"at most {MAX_ARMED_PER_GOD} armed triggers per god; "
                "cancel one with trigger_cancel"
            )
        rule_id = f"trg_{self._next_id}"
        self._next_id += 1
        rule = TriggerRule(
            rule_id=rule_id,
            god_id=identity.god_id,
            when=when,
            then=TriggerThen(tool=args.then.tool, args=_without_intent(args.then.args)),
            repeat=args.repeat,
            max_fires=max_fires,
            expires_year=args.expires_year,
            state=TriggerState.armed,
        )
        # The bus assigns seq before dispatch. Skip events already queued at creation.
        # The EventBus Protocol has no seq; a bus without `_seq` gives no baseline (None).
        bus_seq = getattr(self._container.get("event_bus"), "_seq", None)
        record = TriggerRecord(
            rule=rule,
            created_year=year,
            last_event_seq=bus_seq if isinstance(bus_seq, int) else None,
        )
        self._records[rule_id] = record
        try:
            await self._save()
        except Exception:
            del self._records[rule_id]
            raise
        return record

    def page(
        self,
        identity: GodIdentity,
        *,
        state: TriggerState | None,
        limit: int,
        offset: int,
        see_all: bool,
    ) -> tuple[list[TriggerRecord], bool]:
        """A page of triggers: the caller's own, or all of them when `see_all`.

        The state is a read-time view: an armed trigger whose expiry has passed
        lists as `expired`, before the year tick makes the transition real.
        """
        year = self._engine.year
        rows = [
            record
            for record in self._records.values()
            if (see_all or record.rule.god_id == identity.god_id)
            and (state is None or _listed_state(record.rule, year) == state)
        ]
        page = rows[offset : offset + limit]
        for record in page:
            listed = _listed_state(record.rule, year)
            record.read_state = None if listed == record.rule.state else listed
        return page, offset + limit < len(rows)

    async def cancel(self, identity: GodIdentity, rule_id: str) -> TriggerRecord:
        """Cancel an armed trigger of `identity`. A trigger that is not armed is left as it is."""
        record = self._records.get(rule_id)
        if record is None or record.rule.god_id != identity.god_id:
            raise HubError(HubErrorCode.NOT_FOUND, f"trigger {rule_id} not found")
        if record.rule.state == TriggerState.armed:
            record.rule.state = TriggerState.cancelled
            await self._save()
        return record

    def get(self, rule_id: str) -> TriggerRecord | None:
        """One record, or None."""
        return self._records.get(rule_id)

    def _armed_count(self, god_id: str) -> int:
        return sum(
            1
            for record in self._records.values()
            if record.rule.god_id == god_id
            and (
                record.rule.state == TriggerState.armed
                or record.rule.rule_id in self._pending_terminal_fires
            )
        )

    def _check_then(self, identity: GodIdentity, then: TriggerThen) -> None:
        registry = self._container.get("tool_registry")
        try:
            spec = registry.get(then.tool)
        except HubError:
            raise _bad(f"unknown tool: {then.tool}") from None
        if not spec.acting:
            raise _bad(f"{then.tool} is not an acting tool")
        if not can_use(identity.role, spec):
            raise _bad(f"your role cannot use {then.tool}")
        try:
            spec.params.model_validate(_without_intent(then.args))
        except ValidationError as exc:
            raise HubError(
                HubErrorCode.BAD_ARGS,
                f"invalid arguments for {then.tool}",
                {
                    "issues": exc.errors(
                        include_url=False, include_context=False, include_input=False
                    )
                },
            ) from None

    # --- engine handler -----------------------------------------------------------------

    async def on_event(self, event: Event) -> None:
        """Fire each armed event trigger that matches `event`. Never twice for one event."""
        for record in self._armed():
            when = record.rule.when
            if isinstance(when, AtYear | InYears):
                continue
            if record.last_event_seq is not None and event.seq <= record.last_event_seq:
                continue
            if await self._expire_if_due(record):
                continue
            try:
                matched = await self._engine.evaluate(when, event)
            except Exception as exc:
                code = exc.code if isinstance(exc, HubError) else HubErrorCode.INTERNAL
                key = (record.rule.rule_id, code)
                level = logging.DEBUG if key in self._predicate_errors else logging.WARNING
                self._predicate_errors.add(key)
                logger.log(level, "trigger %s could not be checked (%s): %s", *key, exc)
                continue
            if matched and record.rule.state == TriggerState.armed:
                await self._fire(record, event)

    async def on_year(self, year: int) -> None:
        """Expire triggers whose year passed, then fire the timed ones that are due."""
        for record in self._armed():
            if await self._expire_if_due(record):
                continue
            when = record.rule.when
            if isinstance(when, AtYear) and year >= when.at_year:
                await self._fire(record, None)

    def _armed(self) -> list[TriggerRecord]:
        return [r for r in self._records.values() if r.rule.state == TriggerState.armed]

    async def _expire_if_due(self, record: TriggerRecord) -> bool:
        expires = record.rule.expires_year
        year = self._engine.year
        if expires is None or year is None or year <= expires:
            return False
        record.rule.state = TriggerState.expired
        await self._save_quietly()
        return True

    async def _fire(self, record: TriggerRecord, event: Event | None) -> None:
        rule = record.rule
        # Claim the fire and save it before the tool runs: at most once per match.
        record.fires += 1
        if event is not None:
            record.last_event_seq = event.seq
        if rule.repeat == Repeat.once or record.fires >= rule.max_fires:
            rule.state = TriggerState.fired
            # Keep its slot available for rollback while the fire is provisional.
            self._pending_terminal_fires.add(rule.rule_id)
        error_code: str | None = None
        try:
            await self._save_quietly()
            await self._run_then(rule)
        except HubError as exc:
            error_code = exc.code.value
            logger.info("trigger %s failed: %s", rule.rule_id, exc)
            if exc.code in (HubErrorCode.NOT_YOUR_TURN, HubErrorCode.COOLDOWN):
                record.fires -= 1
                if rule.state == TriggerState.fired:
                    rule.state = TriggerState.armed
                await self._save_quietly()
        except Exception:
            error_code = HubErrorCode.INTERNAL.value
            logger.exception("trigger %s failed", rule.rule_id)
        finally:
            self._pending_terminal_fires.discard(rule.rule_id)
        params: dict[str, Any] = {
            "rule_id": rule.rule_id,
            "god_id": rule.god_id,
            "tool": rule.then.tool,
            "ok": error_code is None,
            "fires": record.fires,
            "max_fires": rule.max_fires,
            "state": rule.state.value,
        }
        if error_code is not None:
            params["error_code"] = error_code
        if event is not None:
            params["event_seq"] = event.seq
        outcome = "fired" if error_code is None else f"failed ({error_code})"
        await self._engine.publish(
            HubEventType.trigger_fired.value,
            text=f"Trigger {rule.rule_id} of {rule.god_id} {outcome}: {rule.then.tool}",
            params=params,
            caused_by=rule.god_id,
            kingdom_ids=list(event.kingdom_ids) if event is not None else None,
        )

    async def _run_then(self, rule: TriggerRule) -> None:
        identity = self._owner(rule.god_id)
        pipeline = self._container.get("tool_pipeline")
        args = {**rule.then.args, INTENT_KEY: f"trigger {rule.rule_id}"}
        await pipeline.call(identity, rule.then.tool, args, "runner")

    def _owner(self, god_id: str) -> GodIdentity:
        registry = self._container.get("god_registry")
        if god_id == HUMAN_GOD_ID:
            identity = registry.human_identity()
            if identity is None:
                raise HubError(HubErrorCode.UNAUTHORIZED, "the human dashboard is not enabled")
            return identity
        return registry.get(god_id)


def _bad(message: str) -> HubError:
    return HubError(HubErrorCode.BAD_ARGS, message)


def _listed_state(rule: TriggerRule, year: int | None) -> TriggerState:
    """The state a reader sees: an armed trigger past its expiry has expired.

    A read-time view only. The year tick makes the transition real and saves it.
    """
    expires = rule.expires_year
    expired = (
        rule.state == TriggerState.armed
        and expires is not None
        and year is not None
        and year > expires
    )
    return TriggerState.expired if expired else rule.state


def _without_intent(args: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in args.items() if key != INTENT_KEY}


def _number(rule_id: str) -> int:
    tail = rule_id.rpartition("_")[2]
    return int(tail) if tail.isdigit() else 0
