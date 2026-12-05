"""Champion naming, buffing, orders and death, for E3 r06.

State lives in `rules.json` under the key `champions`: one record per god plus a
history list (see `models`). One living champion per god and one god per actor.
After a champion falls, its god may name a new one from `fell_year + 10` on; a
fall in an unknown year (0) never unlocks.

Money: this module never reserves, grants or refunds mana. `name_champion` and
`command_champion` are priced by the tool pipeline (`price_key` is the tool
name). A failure of the **first** bridge write (`aigod_actor_set` for a naming,
`aigod_actor_order` for the first order) raises, so the pipeline refunds. A later
partial failure (a refused trait, a marker error) counts as acted and is
reported in the tool result. Once submitted, the rename waits for the bridge's
reply even if the caller cancels. A confirmed rename finishes and returns success
so the pipeline can commit the charge. If the save fails, the champion stays in
memory and the failure is logged.

Orders: `go_to` and `attack` are sent once and then re-issued every
`order_interval_s` for up to `order_timeout_s`, because the game's AI may drop
an order after a few seconds. One task per god: a new command cancels the old
task, `stop` sends once and cancels it, and `close` cancels all of them on hub
shutdown. A task never raises: errors are logged.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from anyio.lowlevel import checkpoint_if_cancelled

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Event, HubEventType
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode
from aigod.gods.registry import GodIdentity
from aigod.mcp_server.pipeline import _finish_shielded
from aigod.rules.champions.models import (
    ACTOR_NAME_MAX_LENGTH,
    CHAMPION_FELL_EVENT,
    CLOSE_TILES,
    DEATH_EVENTS,
    DEFAULT_COLOR_HEX,
    MARKER_DURATION_S,
    RULE_KEY,
    ChampionRecord,
    ChampionState,
    CommandChampionArgs,
    NameChampionArgs,
    renames_at,
)
from aigod.rules.engine import RulesEngine
from aigod.rules.state import RulesState

logger = logging.getLogger(__name__)

ORDER_INTERVAL_S = 5.0
ORDER_TIMEOUT_S = 60.0
EMPTY_STATE: dict[str, Any] = {"gods": {}, "history": []}


class ChampionManager:
    """Names champions, repeats their orders, and records their deaths."""

    order_interval_s = ORDER_INTERVAL_S
    order_timeout_s = ORDER_TIMEOUT_S

    def __init__(
        self,
        *,
        engine: RulesEngine,
        state: RulesState,
        episode: Episode,
        container: ServiceContainer,
        sleep: Callable[[float], Awaitable[None]] | None = None,
        now: Callable[[], float] = time.monotonic,
    ) -> None:
        self._engine = engine
        self._state = state
        self._episode = episode
        self._container = container
        # Tests pass a fake sleep and clock, so a re-issue run needs no real waiting.
        self._sleep = asyncio.sleep if sleep is None else sleep
        self._now = now
        self._lock = asyncio.Lock()
        self._claims: dict[str, int] = {}
        self._records: dict[str, ChampionRecord] = {}
        self._history: list[dict[str, Any]] = []
        self._catalog: frozenset[str] | None = None
        self._order_tasks: dict[str, asyncio.Task[None]] = {}
        self._closed = False
        self._load()

    # --- persistence --------------------------------------------------------------------

    def _load(self) -> None:
        stored = self._state.get(RULE_KEY)
        if not isinstance(stored, dict):
            return
        gods = stored.get("gods")
        for god_id, row in gods.items() if isinstance(gods, dict) else ():
            try:
                self._records[god_id] = ChampionRecord.load(god_id, row)
            except (KeyError, TypeError, ValueError):
                logger.error("the champion of %s in rules.json is invalid and was skipped", god_id)
        history = stored.get("history")
        if isinstance(history, list):
            self._history = [dict(row) for row in history if isinstance(row, dict)]

    @staticmethod
    def _dump(records: dict[str, ChampionRecord], history: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "gods": {god_id: record.dump() for god_id, record in records.items()},
            "history": [dict(row) for row in history],
        }

    async def _save(self, data: dict[str, Any]) -> None:
        """Write the key, and put the old value back when the write fails."""
        previous = self._state.get(RULE_KEY, EMPTY_STATE)
        self._state.set(RULE_KEY, data)
        try:
            await self._state.asave(self._episode)
        except (Exception, asyncio.CancelledError):
            # Other rules also save this shared state.
            self._state.set(RULE_KEY, previous)
            raise

    # --- tools --------------------------------------------------------------------------

    async def name_champion(self, identity: GodIdentity, args: NameChampionArgs) -> dict[str, Any]:
        """Rename and favour one living unit, add its traits, and show a label."""
        god_id = identity.god_id
        year = await self._engine.current_year()  # an unreadable year lets its HubError through
        async with self._lock:
            self._check_may_name(god_id, args.actor_id, year)
            self._claims[god_id] = args.actor_id
        try:
            detail = await self._living_actor(args.actor_id)
            record = ChampionRecord(
                god_id=god_id,
                actor_id=args.actor_id,
                name=_champion_name(detail.get("name"), args.title),
                title=args.title,
                named_year=year,
            )
            await checkpoint_if_cancelled()
            # Wait for the bridge outcome and finish a confirmed rename before settling mana.
            result, cancelled = await _finish_shielded(self._finish_naming(record, args.traits))
            if cancelled is not None:
                task = asyncio.current_task()
                if task is not None:
                    task.uncancel()
                logger.info("completed champion naming for %s after cancellation", god_id)
            return result
        finally:
            del self._claims[god_id]

    async def _finish_naming(self, record: ChampionRecord, traits: list[str]) -> dict[str, Any]:
        god_id = record.god_id
        # A failure of the first bridge write raises, so the pipeline refunds the mana.
        await self._bridge(
            "aigod_actor_set",
            {"actor_id": record.actor_id, "name": record.name, "favorite": True},
        )
        added, rejected = await self._add_traits(record.actor_id, traits)
        await self._show_marker(god_id, record.actor_id)
        async with self._lock:
            try:
                self._check_may_name(god_id, record.actor_id, record.named_year, owns_claim=True)
            except HubError as error:
                # The claim already makes this confirmed rename exclusive.
                logger.warning("champion check after rename for %s failed: %s", god_id, error)
            records = {**self._records, god_id: record}
            try:
                await self._save(self._dump(records, self._history))
            except Exception:
                logger.exception("could not save the champion of %s", god_id)
            self._records = records
        await self._engine.publish(
            HubEventType.champion_named.value,
            text=f"{god_id} named {record.name} as its champion",
            params={
                "god_id": god_id,
                "actor_id": record.actor_id,
                "name": record.name,
                "title": record.title,
                "traits": added,
            },
            caused_by=god_id,
            year=record.named_year,
            actor_ids=[record.actor_id],
        )
        return {
            "actor_id": record.actor_id,
            "name": record.name,
            "traits_added": added,
            "traits_rejected": rejected,
        }

    def _check_may_name(
        self, god_id: str, actor_id: int, year: int, *, owns_claim: bool = False
    ) -> None:
        """Check the records and, for a new naming, any pending claims."""
        if not owns_claim:
            if god_id in self._claims:
                raise HubError(HubErrorCode.GAME_REJECTED, "you are already naming a champion")
            if actor_id in self._claims.values():
                raise HubError(
                    HubErrorCode.GAME_REJECTED,
                    f"actor {actor_id} is already being named as a champion",
                )
        existing = self._records.get(god_id)
        if existing is not None and existing.state == ChampionState.alive:
            raise HubError(
                HubErrorCode.GAME_REJECTED,
                f"you already have a champion: {existing.name} (actor {existing.actor_id})",
            )
        if existing is not None and existing.state == ChampionState.fallen:
            allowed = renames_at(existing.fell_year)
            if allowed is None:
                raise HubError(
                    HubErrorCode.GAME_REJECTED,
                    "you may name a new champion only once the year your last champion fell is "
                    "known; it fell in an unknown year",
                    {"allowed_year": None},
                )
            if year < allowed:
                raise HubError(
                    HubErrorCode.GAME_REJECTED,
                    f"you may name a new champion from year {allowed} (current year {year})",
                    {"allowed_year": allowed},
                )
        for other_id, record in self._records.items():
            if (
                other_id != god_id
                and record.state == ChampionState.alive
                and record.actor_id == actor_id
            ):
                raise HubError(
                    HubErrorCode.GAME_REJECTED,
                    f"actor {actor_id} is already the champion of {other_id}",
                    {"god_id": other_id},
                )

    async def command_champion(
        self, identity: GodIdentity, args: CommandChampionArgs
    ) -> dict[str, Any]:
        """Send one order now and keep re-issuing it while it matters."""
        god_id = identity.god_id
        record = self._records.get(god_id)
        if record is None or record.state != ChampionState.alive:
            raise HubError(HubErrorCode.NOT_FOUND, "you have no living champion")
        if args.action == "attack" and args.target_actor_id == record.actor_id:
            raise HubError(HubErrorCode.BAD_ARGS, "your champion cannot attack itself")
        self._cancel_order(god_id)
        # The first bridge write. A failure here raises, so the pipeline refunds the mana.
        result = await self._bridge("aigod_actor_order", _order_args(record.actor_id, args))
        if args.action != "stop" and self._records.get(god_id) is record:
            # A fall replaces this record, as does any subsequent naming.
            self._start_order(god_id, record.actor_id, args)
        reason = result.get("reason")
        return {
            "actor_id": record.actor_id,
            "action": args.action,
            "accepted": result.get("accepted") is True,
            "reason": reason if isinstance(reason, str) else None,
        }

    def listing(self) -> dict[str, Any]:
        """Every god's champion and state, and the falls so far."""
        rows: list[dict[str, Any]] = []
        for god_id in self._god_ids():
            record = self._records.get(god_id)
            rows.append(_no_champion(god_id) if record is None else record.view())
        return {
            "champions": rows,
            "total": len(rows),
            "history": [dict(row) for row in self._history],
        }

    # --- champion upkeep ----------------------------------------------------------------

    async def _living_actor(self, actor_id: int) -> dict[str, Any]:
        """`ActorDetail` of a living unit. A dead or unknown one is BAD_ARGS (CONTRACTS 2.3)."""
        try:
            detail = await self._bridge("aigod_actor_get", {"actor_id": actor_id})
        except HubError as error:
            if error.code != HubErrorCode.BAD_ARGS:
                raise
            raise HubError(
                HubErrorCode.BAD_ARGS,
                f"actor {actor_id} is dead or does not exist",
                error.detail,
            ) from error
        if detail.get("alive") is False:
            raise HubError(HubErrorCode.BAD_ARGS, f"actor {actor_id} is dead")
        return detail

    async def _add_traits(
        self, actor_id: int, requested: list[str]
    ) -> tuple[list[str], list[dict[str, str]]]:
        """Add the whitelisted traits the game has. Returns `(added, rejected)`."""
        catalog = await self._trait_catalog()
        known = [trait_id for trait_id in requested if catalog is None or trait_id in catalog]
        rejected = [
            {"id": trait_id, "reason": "unknown trait"}
            for trait_id in requested
            if trait_id not in known
        ]
        if not known:
            return [], rejected
        try:
            result = await self._bridge("aigod_actor_traits", {"actor_id": actor_id, "add": known})
        except Exception:
            # The champion is named already, so this is reported, not raised.
            logger.exception("could not add traits to champion %s", actor_id)
            rejected.extend({"id": trait_id, "reason": "trait change failed"} for trait_id in known)
            return [], rejected
        added = [str(trait_id) for trait_id in result.get("added") or []]
        rejected.extend(_refused_rows(result.get("rejected")))
        return added, rejected

    async def _trait_catalog(self) -> frozenset[str] | None:
        """The actor trait ids this game has, read once per episode. None when unknown."""
        if self._catalog is not None:
            return self._catalog
        try:
            result = await self._bridge("aigod_traits_list", {"kind": "actor"})
        except Exception:
            logger.warning("could not read the actor trait list; keeping every whitelisted id")
            return None
        rows = result.get("traits")
        if not isinstance(rows, list):
            return None
        self._catalog = frozenset(
            str(row["id"]) for row in rows if isinstance(row, dict) and "id" in row
        )
        return self._catalog

    async def _show_marker(self, god_id: str, actor_id: int) -> None:
        """Label the new champion. A marker error is logged, never raised."""
        sheet = self._sheet(god_id)
        display = getattr(sheet, "name", None) or god_id
        color = getattr(sheet, "color_hex", None) or DEFAULT_COLOR_HEX
        try:
            await self._bridge(
                "aigod_marker_show",
                {
                    "kind": "label",
                    "actor_id": actor_id,
                    "text": f"{display}'s champion",
                    "color_hex": color,
                    "duration_s": MARKER_DURATION_S,
                    "god_id": god_id,
                },
            )
        except Exception:
            logger.warning("could not show the champion label of %s", god_id, exc_info=True)

    def _sheet(self, god_id: str) -> Any | None:
        """The god's `CharacterSheet`, or None when it has none."""
        if not self._container.contains("character_store"):
            return None
        try:
            return self._container.get("character_store").get(god_id)
        except Exception:
            logger.warning("could not read the character sheet of %s", god_id, exc_info=True)
            return None

    # --- orders -------------------------------------------------------------------------

    @property
    def order_tasks(self) -> dict[str, asyncio.Task[None]]:
        """The background order task per god, by god id."""
        return dict(self._order_tasks)

    def _start_order(self, god_id: str, actor_id: int, args: CommandChampionArgs) -> None:
        if self._closed:
            return
        self._cancel_order(god_id)
        task = asyncio.create_task(
            self._reissue(god_id, actor_id, args), name=f"champion-order-{god_id}"
        )
        task.add_done_callback(_log_crashed_task)
        self._order_tasks[god_id] = task

    def _cancel_order(self, god_id: str) -> None:
        """Cancel the god's order task, unless this call is that task."""
        task = self._order_tasks.pop(god_id, None)
        if task is not None and task is not asyncio.current_task():
            task.cancel()

    async def _reissue(self, god_id: str, actor_id: int, args: CommandChampionArgs) -> None:
        """Repeat one order until it is done, the champion dies, or the time budget ends."""
        deadline = self._now() + self.order_timeout_s
        try:
            while True:
                await self._sleep(self.order_interval_s)
                state = await self._tick(actor_id, args)
                if state == "gone":
                    try:
                        year = await self._engine.current_year()
                    except HubError:
                        year = self._engine.year or 0
                    await self._fell(god_id, actor_id, year=year)
                    return
                if state == "done":
                    return
                if self._now() >= deadline:
                    logger.info(
                        "champion order of %s stopped after %.0f s", god_id, self.order_timeout_s
                    )
                    return
                result = await self._bridge("aigod_actor_order", _order_args(actor_id, args))
                if result.get("accepted") is not True:
                    logger.info(
                        "champion order of %s was refused: %s", god_id, result.get("reason")
                    )
                    return
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("champion order task of %s failed", god_id)

    async def _tick(self, actor_id: int, args: CommandChampionArgs) -> str:
        """Whether the repeating order should keep going: `keep`, `done` or `gone`."""
        champion = await self._actor_or_none(actor_id)
        if champion is None:
            return "gone"
        if args.action == "go_to":
            x, y = champion.get("x"), champion.get("y")
            if (
                isinstance(x, int)
                and isinstance(y, int)
                and args.x is not None
                and args.y is not None
                and max(abs(x - args.x), abs(y - args.y)) <= CLOSE_TILES
            ):
                return "done"
        elif args.action == "attack" and await self._actor_or_none(args.target_actor_id) is None:
            return "done"
        return "keep"

    async def _actor_or_none(self, actor_id: int | None) -> dict[str, Any] | None:
        """One actor, or None when the game says it is gone."""
        if actor_id is None:
            return None
        try:
            detail = await self._bridge("aigod_actor_get", {"actor_id": actor_id})
        except HubError as error:
            if error.code == HubErrorCode.BAD_ARGS:
                return None
            raise
        return None if detail.get("alive") is False else detail

    async def close(self) -> None:
        """Cancel every order task. Registered as a hub shutdown hook."""
        self._closed = True
        tasks = list(self._order_tasks.values())
        self._order_tasks.clear()
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    # --- engine handler -----------------------------------------------------------------

    async def on_event(self, event: Event) -> None:
        """A `favorite_dead` or `favorite_killed` that names a champion marks it fallen."""
        if event.type not in DEATH_EVENTS or not event.actor_ids:
            return
        for god_id, record in list(self._records.items()):
            if record.state != ChampionState.alive or record.actor_id not in event.actor_ids:
                continue
            year = event.year or self._engine.year or 0
            await self._fell(god_id, record.actor_id, year=year, event_seq=event.seq)

    async def on_year(self, year: int) -> None:
        """Ask the bridge about every living champion; a unit the game lost has died."""
        for god_id, record in list(self._records.items()):
            if record.state != ChampionState.alive:
                continue
            try:
                detail = await self._bridge("aigod_actor_get", {"actor_id": record.actor_id})
            except HubError as error:
                if error.code != HubErrorCode.BAD_ARGS:
                    logger.warning("could not check the champion of %s (%s)", god_id, error.code)
                    continue
                await self._fell(god_id, record.actor_id, year=year)
            except Exception:
                logger.exception("could not check the champion of %s", god_id)
            else:
                if detail.get("alive") is False:
                    await self._fell(god_id, record.actor_id, year=year)

    async def _fell(
        self, god_id: str, actor_id: int, *, year: int, event_seq: int | None = None
    ) -> bool:
        """Mark one champion fallen and publish `champion_fell`. True when it happened now."""
        async with self._lock:
            record = self._records.get(god_id)
            if record is None or record.state != ChampionState.alive or record.actor_id != actor_id:
                return False
            fallen = record.fallen(year)
            records = {**self._records, god_id: fallen}
            history = [
                *self._history,
                {
                    "god_id": god_id,
                    "actor_id": fallen.actor_id,
                    "name": fallen.name,
                    "title": fallen.title,
                    "named_year": fallen.named_year,
                    "fell_year": year,
                },
            ]
            try:
                await self._save(self._dump(records, history))
            except Exception:
                logger.exception("could not save the fall of the champion of %s", god_id)
                return False
            self._records = records
            self._history = history
        self._cancel_order(god_id)
        params: dict[str, Any] = {
            "god_id": god_id,
            "actor_id": fallen.actor_id,
            "name": fallen.name,
            "year": year,
        }
        if event_seq is not None:
            params["event_seq"] = event_seq
        await self._engine.publish(
            CHAMPION_FELL_EVENT,
            text=f"{god_id}'s champion {fallen.name} fell",
            params=params,
            caused_by=god_id,
            year=year,
            actor_ids=[fallen.actor_id],
        )
        return True

    # --- internals ----------------------------------------------------------------------

    async def _bridge(self, command: str, args: dict[str, Any]) -> dict[str, Any]:
        """One bridge call. A command this bridge lacks is an INTERNAL hub error."""
        try:
            return await self._container.get("bridge_port").call(command, args)
        except HubError as error:
            if error.detail.get("bridge_code") == "UNKNOWN_COMMAND":
                raise HubError(
                    HubErrorCode.INTERNAL,
                    f"bridge command missing: {command}",
                    {"bridge_code": "UNKNOWN_COMMAND", "command": command},
                ) from error
            raise

    def _god_ids(self) -> list[str]:
        """Every god this hub knows, then any other god a record mentions."""
        ids: list[str] = []
        if self._container.contains("god_registry"):
            try:
                registry = self._container.get("god_registry")
                ids = [identity.god_id for identity in registry.identities()]
            except Exception:
                logger.warning("could not list the gods of this hub", exc_info=True)
        for god_id in [*self._records, *(row.get("god_id") for row in self._history)]:
            if isinstance(god_id, str) and god_id not in ids:
                ids.append(god_id)
        return ids


def _champion_name(current: object, title: str) -> str:
    """`<its name>, <title>`, cut to the characters `aigod_actor_set` takes."""
    base = current.strip() if isinstance(current, str) else ""
    composed = f"{base}, {title}" if base else title
    return composed[:ACTOR_NAME_MAX_LENGTH].rstrip() or title


def _order_args(actor_id: int, args: CommandChampionArgs) -> dict[str, Any]:
    """The `aigod_actor_order` arguments of one action."""
    sent: dict[str, Any] = {"actor_id": actor_id, "action": args.action}
    if args.action == "go_to":
        sent["x"] = args.x
        sent["y"] = args.y
    elif args.action == "attack":
        sent["target_actor_id"] = args.target_actor_id
    return sent


def _refused_rows(rows: object) -> list[dict[str, str]]:
    """The bridge's `rejected` list, as `{id, reason}` strings."""
    if not isinstance(rows, list):
        return []
    refused: list[dict[str, str]] = []
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str):
            continue
        reason = row.get("reason")
        refused.append(
            {"id": row["id"], "reason": reason if isinstance(reason, str) else "refused"}
        )
    return refused


def _no_champion(god_id: str) -> dict[str, Any]:
    """The `champions` row of a god that has none."""
    return {
        "god_id": god_id,
        "state": "none",
        "actor_id": None,
        "name": None,
        "title": None,
        "named_year": None,
        "fell_year": None,
        "renames_at": None,
    }


def _log_crashed_task(task: asyncio.Task[None]) -> None:
    """Log a task that died with an error. Cancellation is not a crash."""
    if task.cancelled():
        return
    error = task.exception()
    if error is not None:
        logger.error("champion order task crashed", exc_info=error)
