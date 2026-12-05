"""Prayer creation, expiry, answering and renown.

State lives in `rules.json` under the key `prayers`:

    {"items": {"pr000001": {"prayer": <Prayer>, "created_seq": 12, "answered_year": null}},
     "next_id": 2,
     "renown": {"ignis": 1}}

Kingdoms in trouble pray on every in-game year divisible by 5 (`detect.py` decides
which kingdom and which need). A prayer expires after `PRAYER_LIFETIME_YEARS`: its
state becomes `expired` and its patron loses one renown (floor 0). Expiry pays no
mana and publishes no event: nothing is ever granted by time alone.

`answer_prayer` runs the god's own action through the pipeline at full price, then
pays a rebate. The money-safety order is:

1. One manager lock covers the checks (the prayer exists, is open, is not being
   answered), the tool checks, the tile check and the quote; the prayer is marked
   `answering` before the lock is released, and the state is re-checked after every
   await inside the lock.
2. The action runs through `tool_pipeline.call`, so turn order, mana, cooldowns,
   refunds and the decision log stay in one place. A `HubError` or a cancellation
   clears `answering` and the prayer stays open.
3. Only after the `answered` state is saved (shielded) is the rebate granted with
   the ManaEntry kind `answer_prayer`: `ceil(quote * 0.5) + severity * 5`, retried
   exactly once. A second failure is logged and never raised. A failed save grants
   nothing. A caller without a mana pool (the human) gets no rebate.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import replace
from math import ceil
from typing import Any

from pydantic import BaseModel, ValidationError

from aigod.contracts.common import Role
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Event, HubEventType
from aigod.contracts.logs import Via
from aigod.contracts.rules import Prayer, PrayerState
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode
from aigod.gods.permissions import can_use
from aigod.gods.registry import GodIdentity
from aigod.mana.ownership import OwnershipGrid
from aigod.mcp_server.pipeline import _finish_shielded
from aigod.religion.manager import kingdom_religion
from aigod.rules.engine import RulesEngine
from aigod.rules.prayers.detect import (
    WINDOW_YEARS,
    Distress,
    counts_as_disaster,
    distress_of,
    window_total,
)
from aigod.rules.prayers.models import (
    ANSWER_KIND,
    ANSWER_TOOL,
    DEFAULT_LIST_LIMIT,
    DETECT_EVERY_YEARS,
    DISASTER_WINDOW_YEARS,
    GRID_REFRESH_S,
    MAX_KINGDOMS,
    MAX_OPEN_PRAYERS,
    PRAYER_LIFETIME_YEARS,
    REBATE_PER_SEVERITY,
    REBATE_SHARE,
    RULE_KEY,
    RULES_GROUP,
    AnswerPrayerArgs,
    AnswerResult,
    PrayerRecord,
)
from aigod.rules.state import RulesState, dump_rule
from aigod.tools._registry import ToolSpec

logger = logging.getLogger(__name__)

INTENT_KEY = "intent"
TILE_MESSAGE = "answer with an action at a place in the kingdom"

PRAYER_TEXT: dict[str, str] = {
    "famine": "{name} starves; its people pray for food.",
    "plague": "{name} is sick; its people pray for a cure.",
    "war": "{name} bleeds in war; its people pray for peace.",
    "monsters": "{name} is hunted by monsters; its people pray for protection.",
    "disaster": "{name} was struck by disaster; its people pray for mercy.",
}


def prayer_text(need: str, name: str) -> str:
    """The prayer of one kingdom, from the template of its need."""
    return PRAYER_TEXT[need].format(name=name)


class PrayerManager:
    """Creates, lists, expires and answers prayers. Registered with the rules engine."""

    def __init__(
        self,
        *,
        engine: RulesEngine,
        state: RulesState,
        episode: Episode,
        container: ServiceContainer,
        now: Callable[[], float] = time.monotonic,
    ) -> None:
        self._engine = engine
        self._state = state
        self._episode = episode
        self._container = container
        self._now = now
        self._lock = asyncio.Lock()
        self._records: dict[str, PrayerRecord] = {}
        self._renown: dict[str, int] = {}
        self._next_id = 1
        # In memory only: a hub restart releases every answer in flight.
        self._answering: set[str] = set()
        self._disasters: list[tuple[int, int]] = []
        self._grid: OwnershipGrid | None = None
        self._grid_at: float | None = None
        self._stats_missing_logged = False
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
        for prayer_id, row in items.items() if isinstance(items, dict) else ():
            try:
                record = PrayerRecord(
                    prayer=Prayer.model_validate(row["prayer"]),
                    created_seq=row.get("created_seq"),
                    answered_year=row.get("answered_year"),
                )
            except (ValidationError, KeyError, TypeError, ValueError, AttributeError):
                logger.error("prayer %s in rules.json is invalid and was skipped", prayer_id)
                continue
            self._records[record.prayer.prayer_id] = record
            self._next_id = max(self._next_id, _number(record.prayer.prayer_id) + 1)

    @staticmethod
    def _dump(
        records: dict[str, PrayerRecord], renown: dict[str, int], next_id: int
    ) -> dict[str, Any]:
        return {
            "items": {
                prayer_id: {
                    "prayer": dump_rule(record.prayer),
                    "created_seq": record.created_seq,
                    "answered_year": record.answered_year,
                }
                for prayer_id, record in records.items()
            },
            "renown": dict(renown),
            "next_id": next_id,
        }

    async def _persist(
        self, records: dict[str, PrayerRecord], renown: dict[str, int], next_id: int
    ) -> None:
        """Write the whole rule key. On failure put the previous value back and raise."""
        previous = self._state.get(RULE_KEY)
        self._state.set(RULE_KEY, self._dump(records, renown, next_id))
        try:
            await self._state.asave(self._episode)
        except (Exception, asyncio.CancelledError):
            if previous is not None:
                self._state.set(RULE_KEY, previous)
            raise

    # --- reading ------------------------------------------------------------------------

    def page(
        self, *, open_only: bool, limit: int = DEFAULT_LIST_LIMIT, offset: int = 0
    ) -> tuple[list[PrayerRecord], int, bool]:
        """A page of prayers, newest first, optionally only the open ones."""
        rows = [
            record
            for record in self._records.values()
            if not open_only or record.prayer.state == PrayerState.open
        ]
        rows.sort(key=_order_key, reverse=True)
        total = len(rows)
        return rows[offset : offset + limit], total, offset + limit < total

    def renown(self) -> dict[str, int]:
        """Answered-prayer counts per god."""
        return dict(self._renown)

    def get(self, prayer_id: str) -> PrayerRecord | None:
        """One record, or None."""
        return self._records.get(prayer_id)

    # --- engine handlers ----------------------------------------------------------------

    async def on_event(self, event: Event) -> None:
        """Remember disasters that named a kingdom; detection reads them on year ticks."""
        if not counts_as_disaster(event.type, event.params):
            return
        year = event.year or self._engine.year or 0
        for kingdom_id in event.kingdom_ids:
            self._disasters.append((year, int(kingdom_id)))
        self._forget_old_disasters(year)

    async def on_year(self, year: int) -> None:
        """Expire the prayers that ran out, then let kingdoms in trouble pray."""
        created: list[PrayerRecord] = []
        async with self._lock:
            self._forget_old_disasters(year)
            records = dict(self._records)
            renown = dict(self._renown)
            expired = self._expire(records, renown, year)
            if year % DETECT_EVERY_YEARS == 0:
                created = await self._detect(year, records)
            if not expired and not created:
                return
            next_id = self._next_id + len(created)
            try:
                await self._persist(records, renown, next_id)
            except Exception:
                logger.exception("prayers could not be saved")
                return
            self._records = records
            self._renown = renown
            self._next_id = next_id
        for record in created:
            await self._publish_prayer(record)

    def _expire(
        self, records: dict[str, PrayerRecord], renown: dict[str, int], year: int
    ) -> list[PrayerRecord]:
        """Turn prayers past their last year into `expired` and drop a patron's renown.

        A prayer whose answer is already running stays open: the god has paid for
        its action and must keep the rebate it was promised.
        """
        expired: list[PrayerRecord] = []
        for prayer_id, record in list(records.items()):
            prayer = record.prayer
            if prayer.state != PrayerState.open or year < prayer.expires_year:
                continue
            if prayer_id in self._answering:
                continue
            record = replace(
                record, prayer=prayer.model_copy(update={"state": PrayerState.expired})
            )
            records[prayer_id] = record
            expired.append(record)
            patron = prayer.patron_god_id
            if patron is not None:
                renown[patron] = max(0, renown.get(patron, 0) - 1)
        return expired

    def _forget_old_disasters(self, year: int) -> None:
        first = year - DISASTER_WINDOW_YEARS + 1
        self._disasters = [row for row in self._disasters if row[0] >= first]

    def _disaster_count(self, kingdom_id: int, year: int) -> int:
        first = year - DISASTER_WINDOW_YEARS + 1
        return sum(
            1
            for disaster_year, named in self._disasters
            if named == kingdom_id and first <= disaster_year <= year
        )

    # --- detection ----------------------------------------------------------------------

    async def _detect(self, year: int, records: dict[str, PrayerRecord]) -> list[PrayerRecord]:
        """Add one prayer for each kingdom in need that has none open."""
        reader = self._reader()
        if reader is None:
            return []
        open_kingdoms = {
            record.prayer.kingdom_id
            for record in records.values()
            if record.prayer.state == PrayerState.open
        }
        open_count = sum(
            1 for record in records.values() if record.prayer.state == PrayerState.open
        )
        slots = MAX_OPEN_PRAYERS - open_count
        if slots <= 0:
            return []
        signals = [
            (kingdom_id, distress)
            for kingdom_id, distress in await self._signals(reader, year)
            if kingdom_id not in open_kingdoms
        ]
        # The worst need first; kingdom id keeps the order stable.
        signals.sort(key=lambda item: (-item[1].severity, item[0]))
        if not signals:
            return []
        names = await self._kingdom_names()
        created: list[PrayerRecord] = []
        for kingdom_id, distress in signals[:slots]:
            prayer_id = f"pr{self._next_id + len(created):06d}"
            record = PrayerRecord(
                prayer=Prayer(
                    prayer_id=prayer_id,
                    kingdom_id=kingdom_id,
                    need=distress.need,
                    severity=distress.severity,
                    text=prayer_text(
                        distress.need.value, names.get(kingdom_id, f"kingdom {kingdom_id}")
                    ),
                    patron_god_id=await self._patron_of(kingdom_id),
                    created_year=year,
                    expires_year=year + PRAYER_LIFETIME_YEARS,
                    state=PrayerState.open,
                ),
                created_seq=self._ref_seq(),
            )
            records[prayer_id] = record
            created.append(record)
        return created

    async def _signals(self, reader: Any, year: int) -> list[tuple[int, Distress]]:
        """The need of every kingdom that has one, from the stats reader (blocking, in a thread)."""
        try:
            rows = await asyncio.to_thread(reader.top, "kingdom", "population", MAX_KINGDOMS)
        except HubError as exc:
            logger.debug("kingdom list unavailable (%s); no prayers this year", exc.code)
            return []
        except Exception:
            logger.exception("kingdom list unavailable; no prayers this year")
            return []
        signals: list[tuple[int, Distress]] = []
        for row in rows:
            kingdom_id = row.get("id") if isinstance(row, dict) else None
            if not isinstance(kingdom_id, int) or isinstance(kingdom_id, bool):
                continue
            try:
                first = year - WINDOW_YEARS + 1
                latest = await asyncio.to_thread(reader.latest, "kingdom", kingdom_id)
                weapon = await asyncio.to_thread(
                    reader.series, "kingdom", kingdom_id, "deaths_weapon", 1, first, year
                )
                eaten = await asyncio.to_thread(
                    reader.series, "kingdom", kingdom_id, "deaths_eaten", 1, first, year
                )
            except HubError as exc:
                logger.debug("kingdom %s stats unavailable (%s)", kingdom_id, exc.code)
                continue
            except Exception:
                logger.exception("kingdom %s stats unavailable", kingdom_id)
                continue
            distress = distress_of(
                population=latest.get("population"),
                starving=latest.get("starving"),
                sick=latest.get("sick"),
                weapon_deaths=window_total(weapon),
                eaten_deaths=window_total(eaten),
                disasters=self._disaster_count(kingdom_id, year),
            )
            if distress is not None:
                signals.append((kingdom_id, distress))
        return signals

    async def _kingdom_names(self) -> dict[int, str]:
        """Kingdom names from the bridge. An unavailable bridge leaves the ids in the text."""
        if not self._container.contains("bridge_port"):
            return {}
        try:
            result = await self._container.get("bridge_port").call("list_kingdoms", {})
        except Exception:
            logger.debug("kingdom names unavailable; prayers name the kingdom by id")
            return {}
        items = result.get("items") if isinstance(result, dict) else None
        names: dict[int, str] = {}
        for item in items if isinstance(items, list) else ():
            if (
                isinstance(item, dict)
                and _is_int(item.get("id"))
                and isinstance(item.get("name"), str)
            ):
                names[int(item["id"])] = item["name"]
        return names

    async def _patron_of(self, kingdom_id: int) -> str | None:
        if not self._container.contains("god_registry"):
            return None
        identities = self._container.get("god_registry").identities()
        for identity in identities:
            if identity.patron_kingdom_id == kingdom_id:
                return identity.god_id
        if not self._container.contains("religion_manager"):
            return None
        try:
            religion_id = await kingdom_religion(self._container.get("bridge_port"), kingdom_id)
        except HubError:
            logger.debug("kingdom %d religion unavailable for prayers", kingdom_id)
            return None
        if religion_id is None:
            return None
        manager = self._container.get("religion_manager")
        return min(
            (
                identity.god_id
                for identity in identities
                if identity.role is Role.god
                and (religion := manager.current(identity.god_id)) is not None
                and religion.id == religion_id
            ),
            default=None,
        )

    async def _publish_prayer(self, record: PrayerRecord) -> None:
        prayer = record.prayer
        params: dict[str, Any] = {
            "prayer_id": prayer.prayer_id,
            "kingdom_id": prayer.kingdom_id,
            "need": prayer.need.value,
            "severity": prayer.severity,
        }
        if prayer.patron_god_id is not None:
            params["patron_god_id"] = prayer.patron_god_id
        await self._engine.publish(
            HubEventType.prayer.value,
            text=prayer.text,
            params=params,
            kingdom_ids=[prayer.kingdom_id],
        )

    # --- answering ----------------------------------------------------------------------

    async def answer(
        self, identity: GodIdentity, args: AnswerPrayerArgs, *, via: Via | str = Via.mcp
    ) -> AnswerResult:
        """Run `args.tool` inside the prayer's kingdom and pay the rebate."""
        god_id = identity.god_id
        async with self._lock:
            record = self._records.get(args.prayer_id)
            if record is None:
                raise HubError(HubErrorCode.NOT_FOUND, f"prayer {args.prayer_id} not found")
            if record.prayer.state != PrayerState.open:
                raise _bad(f"prayer {args.prayer_id} is {record.prayer.state.value}, not open")
            if args.prayer_id in self._answering:
                raise HubError(
                    HubErrorCode.RATE_LIMITED, f"prayer {args.prayer_id} is being answered"
                )
            spec, parsed, call_args, tile = self._prepare(identity, args)
            await self._refresh_grid()
            # Re-check after the await: a year tick may have expired the prayer.
            current = self._records.get(args.prayer_id)
            if current is None or current.prayer.state != PrayerState.open:
                raise _bad(f"prayer {args.prayer_id} is no longer open")
            grid = self._grid
            if grid is None or grid.owner_at(*tile) != current.prayer.kingdom_id:
                raise _bad(TILE_MESSAGE)
            quote = self._quote(identity, spec, parsed)
            severity = current.prayer.severity
            self._answering.add(args.prayer_id)
        pipeline = self._container.get("tool_pipeline")
        try:
            result = await pipeline.call(
                identity,
                spec.name,
                {**call_args, INTENT_KEY: f"answer prayer {args.prayer_id}"},
                via,
            )
        except BaseException:
            self._answering.discard(args.prayer_id)
            raise
        try:
            rebate = self._rebate(identity, quote, severity)
            answered, cancelled = await _finish_shielded(
                self._record_answered(args.prayer_id, god_id)
            )
            if answered is None:
                if cancelled is not None:
                    raise cancelled
                raise HubError(
                    HubErrorCode.INTERNAL, f"prayer {args.prayer_id} could not be marked answered"
                )
            _, settle_cancelled = await _finish_shielded(
                self._settle(identity, answered, spec.name, rebate)
            )
            if (cancelled or settle_cancelled) is not None:
                raise (cancelled or settle_cancelled)
        finally:
            # Whatever happens after the action, the prayer is no longer being answered.
            self._answering.discard(args.prayer_id)
        return AnswerResult(
            prayer_id=args.prayer_id,
            data=result.data,
            rebate=rebate,
            renown=self._renown.get(god_id, 0),
        )

    def _prepare(
        self, identity: GodIdentity, args: AnswerPrayerArgs
    ) -> tuple[ToolSpec, BaseModel, dict[str, Any], tuple[int, int]]:
        """Check the tool, validate its arguments and find the tile the action names."""
        registry = self._container.get("tool_registry")
        try:
            spec = registry.get(args.tool)
        except HubError:
            raise _bad(f"unknown tool: {args.tool}") from None
        if not spec.acting:
            raise _bad(f"{args.tool} is not an acting tool")
        if spec.group == RULES_GROUP or spec.name == ANSWER_TOOL:
            raise _bad(f"{args.tool} cannot answer a prayer")
        if not can_use(identity.role, spec):
            raise _bad(f"your role cannot use {args.tool}")
        raw = {key: value for key, value in args.args.items() if key != INTENT_KEY}
        try:
            parsed = spec.params.model_validate(raw)
        except ValidationError as exc:
            raise HubError(
                HubErrorCode.BAD_ARGS,
                f"invalid arguments for {args.tool}",
                {
                    "issues": exc.errors(
                        include_url=False, include_context=False, include_input=False
                    )
                },
            ) from None
        tile = _tile_of(raw)
        if tile is None:
            raise _bad(TILE_MESSAGE)
        return spec, parsed, raw, tile

    def _quote(self, identity: GodIdentity, spec: ToolSpec, parsed: BaseModel) -> int:
        """The full price the pipeline is about to charge for the same call."""
        units = spec.cost_units(parsed) if spec.cost_units is not None else 1
        # `quote`, not `price`: do not overwrite the price the pipeline remembers.
        return self._ledger().quote(
            identity.god_id,
            spec.name,
            parsed.model_dump(mode="json", exclude={INTENT_KEY}),
            price_key=spec.price_key,
            units=units,
        )

    def _rebate(self, identity: GodIdentity, quote: int, severity: int) -> int:
        """Half the price, rounded up, plus five per severity point. No pool, no rebate."""
        if identity.config.mana is None:
            return 0
        return ceil(quote * REBATE_SHARE) + severity * REBATE_PER_SEVERITY

    async def _record_answered(self, prayer_id: str, god_id: str) -> PrayerRecord | None:
        """Save the `answered` state and the renown. None when the save failed."""
        async with self._lock:
            record = self._records.get(prayer_id)
            if record is None or record.prayer.state != PrayerState.open:
                return None
            prayer = record.prayer.model_copy(
                update={"state": PrayerState.answered, "answered_by": god_id}
            )
            answered = replace(record, prayer=prayer, answered_year=self._engine.year)
            records = {**self._records, prayer_id: answered}
            renown = dict(self._renown)
            renown[god_id] = renown.get(god_id, 0) + 1
            try:
                await self._persist(records, renown, self._next_id)
            except Exception:
                logger.exception(
                    "the answered prayer %s could not be saved; no rebate is paid", prayer_id
                )
                return None
            self._records = records
            self._renown = renown
            self._answering.discard(prayer_id)
            return answered

    async def _settle(
        self, identity: GodIdentity, record: PrayerRecord, tool: str, rebate: int
    ) -> None:
        """Grant the rebate, then publish `prayer_answered`."""
        prayer = record.prayer
        if rebate > 0:
            await self._grant(identity.god_id, rebate, self._ref_seq())
        await self._engine.publish(
            HubEventType.prayer_answered.value,
            text=f"{identity.god_id} answered a prayer: {prayer.text}",
            params={
                "prayer_id": prayer.prayer_id,
                "god_id": identity.god_id,
                "tool": tool,
                "rebate": rebate,
                "renown": self._renown.get(identity.god_id, 0),
            },
            caused_by=identity.god_id,
            kingdom_ids=[prayer.kingdom_id],
        )

    async def _grant(self, god_id: str, amount: int, ref_seq: int | None) -> None:
        """Credit a rebate, retried exactly once. A second failure is logged, never raised."""
        ledger = self._ledger()
        for attempt in (1, 2):
            try:
                await ledger.grant(god_id, amount, ANSWER_KIND, ref_seq)
            except (Exception, asyncio.CancelledError):
                if attempt == 2:
                    logger.exception(
                        "the rebate of %s mana to %s failed twice and was not paid",
                        amount,
                        god_id,
                    )
                else:
                    logger.warning(
                        "the rebate of %s mana to %s failed; retrying once", amount, god_id
                    )
                continue
            return

    # --- container lookups ---------------------------------------------------------------

    def _reader(self) -> Any | None:
        """The stats reader, or None (logged once) when the hub has none."""
        reader = (
            self._container.get("stats_reader")
            if self._container.contains("stats_reader")
            else None
        )
        if reader is None:
            if not self._stats_missing_logged:
                self._stats_missing_logged = True
                logger.warning("prayers are off: the hub has no stats reader")
        return reader

    def _ledger(self) -> Any:
        if not self._container.contains("mana_ledger"):
            raise HubError(HubErrorCode.INTERNAL, "prayers need the mana ledger")
        return self._container.get("mana_ledger")

    def _ref_seq(self) -> int | None:
        """The bus seq now: the answer's rebate and a new prayer point at the newest event."""
        if not self._container.contains("event_bus"):
            return None
        seq = getattr(self._container.get("event_bus"), "_seq", None)
        if isinstance(seq, int) and not isinstance(seq, bool):
            return seq
        return None

    def _ownership(self) -> OwnershipGrid | None:
        """The grid for the tile check, built on first use from the bridge in the container."""
        if self._grid is None and self._container.contains("bridge_port"):
            self._grid = OwnershipGrid(self._container.get("bridge_port"), refresh_s=GRID_REFRESH_S)
        return self._grid

    async def _refresh_grid(self) -> None:
        """Refresh the ownership grid, at most once per `GRID_REFRESH_S`."""
        grid = self._ownership()
        if grid is None:
            return
        now = self._now()
        if self._grid_at is not None and now - self._grid_at < GRID_REFRESH_S:
            return
        await grid.refresh_quietly()
        self._grid_at = self._now()


def _tile_of(args: dict[str, Any]) -> tuple[int, int] | None:
    """The tile an acting call names: `x`/`y`, or the first point of `points`."""
    x, y = args.get("x"), args.get("y")
    if _is_int(x) and _is_int(y):
        return (int(x), int(y))
    points = args.get("points")
    if isinstance(points, list) and points:
        first = points[0]
        if isinstance(first, dict) and _is_int(first.get("x")) and _is_int(first.get("y")):
            return (int(first["x"]), int(first["y"]))
    return None


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _order_key(record: PrayerRecord) -> int:
    return _number(record.prayer.prayer_id)


def _number(prayer_id: str) -> int:
    tail = prayer_id.removeprefix("pr")
    return int(tail) if tail.isdigit() else 0


def _bad(message: str) -> HubError:
    return HubError(HubErrorCode.BAD_ARGS, message)
