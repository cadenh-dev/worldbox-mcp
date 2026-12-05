"""Safety saves: take them, record them, and branch from them.

CONTRACTS.md sections 5.4, 9.1 and 9.3; DECISIONS D-04. A snapshot is one save
file in the game's `saves/` folder plus one entry in the episode's
`snapshots.json`. Saves are taken on in-game year boundaries (`every_years`),
before a destructive power, and on demand before a branch. Every save also
publishes `snapshot_taken` (CONTRACTS.md section 3.2).

The hook refuses a destructive power while the game is loading a world, and
skips the save when the newest one is younger than `MIN_YEARS_BETWEEN_SAVES`
in-game years.
"""

from __future__ import annotations

import asyncio
import fnmatch
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from math import isfinite
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from aigod.contracts.config import DEFAULT_IMPORTANCE
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Attribution, Event, EventSource, HubEventType
from aigod.contracts.ports import BridgePort, Clock
from aigod.contracts.studio import Snapshot, SnapshotReason
from aigod.core.episode import Episode
from aigod.snapshots.names import save_name, snapshot_id
from aigod.snapshots.store import read_snapshots, write_snapshots
from aigod.tools._registry import ToolContext, ToolSpec

logger = logging.getLogger(__name__)

# A destructive power does not save twice within this many in-game years.
MIN_YEARS_BETWEEN_SAVES = 2
# The pre-action hook looks at the tools that apply a power (WP h11 item 3).
DESTRUCTIVE_TOOL_GLOB = "cast*"
WORLD_TIME_COMMAND = "aigod_world_time"
SAVE_COMMAND = "save_world"
LOAD_COMMAND = "load_world"
UI_STATE_COMMAND = "get_ui_state"


@dataclass(frozen=True)
class Branch:
    """The new episode of a `branch_from` call, and what it was made from."""

    episode: Episode
    snapshot: Snapshot
    load: dict[str, Any]


def is_destructive_tool(tool_name: str) -> bool:
    """True for the tools that apply a power: `cast`, `cast_path`, `cast_area`."""
    return fnmatch.fnmatchcase(tool_name, DESTRUCTIVE_TOOL_GLOB)


def is_destructive_power(power_id: str, globs: Sequence[str]) -> bool:
    """True when `power_id` matches one of the `[destructive].powers` globs."""
    return any(fnmatch.fnmatchcase(power_id, pattern) for pattern in globs)


async def world_time(bridge: BridgePort) -> tuple[int, float]:
    """`(year, game_time)` from the game, or `(0, 0.0)` when unreadable."""
    try:
        result = await bridge.call(WORLD_TIME_COMMAND, {})
    except HubError:
        return 0, 0.0
    year = result.get("year")
    game_time = result.get("game_time")
    clean_year = year if isinstance(year, int) and not isinstance(year, bool) else 0
    numeric = isinstance(game_time, int | float) and not isinstance(game_time, bool)
    clean_time = float(game_time) if numeric and isfinite(game_time) else 0.0
    return clean_year, clean_time


class SnapshotManager:
    """The episode's safety saves. One per hub, stored as `snapshot_manager`."""

    def __init__(
        self,
        *,
        every_years: int,
        keep: int,
        pre_destructive: bool,
        destructive_globs: Sequence[str],
        episodes_dir: str | Path,
        clock_of: Callable[[], Clock],
        bus_of: Callable[[], Any | None],
    ) -> None:
        self._every_years = every_years
        self._keep = keep
        self._pre_destructive = pre_destructive
        self._destructive_globs = tuple(destructive_globs)
        self._episodes_dir = Path(episodes_dir)
        self._clock_of = clock_of
        self._bus_of = bus_of
        self._lock = asyncio.Lock()
        # The highest `year // every_years` a periodic save covered, if any.
        self._periodic_bucket: int | None = None

    @property
    def destructive_globs(self) -> tuple[str, ...]:
        """The `[destructive].powers` globs this hub saves for."""
        return self._destructive_globs

    async def list(self, episode: Episode) -> list[Snapshot]:
        """Every snapshot of `episode`, oldest first."""
        return await asyncio.to_thread(read_snapshots, episode.path)

    async def take(
        self,
        episode: Episode,
        bridge: BridgePort,
        *,
        reason: SnapshotReason,
        year: int | None = None,
        trigger_seq: int | None = None,
    ) -> Snapshot:
        """Save the world once and record it. `year` None reads it from the game."""
        async with self._lock:
            snapshots = await asyncio.to_thread(read_snapshots, episode.path)
            index = len(snapshots)
            name = save_name(episode.record.episode_id, index, self._keep)
            await bridge.call(SAVE_COMMAND, {"folder": name})
            world_year, game_time = await world_time(bridge)
            snapshot = Snapshot(
                snapshot_id=snapshot_id(index),
                save_name=name,
                year=world_year if year is None else year,
                wall_time=self._clock_of().now_wall(),
                rec_time=self._clock_of().rec_time(),
                reason=reason,
                trigger_seq=trigger_seq,
            )
            await asyncio.to_thread(write_snapshots, episode.path, [*snapshots, snapshot])
            await self._publish(snapshot, game_time=game_time)
            return snapshot

    async def maybe_periodic(
        self, episode: Episode, bridge: BridgePort, *, year: int
    ) -> Snapshot | None:
        """Save when `year` crosses a multiple of `every_years`, else do nothing.

        Counting in `year // every_years` steps rather than comparing
        `year % every_years == 0` keeps every boundary even when a poll skips a
        year. A world that goes backwards (a load, a new world) waits for the
        next boundary instead of saving at once.
        """
        if year < 1:
            return None
        bucket = year // self._every_years
        if self._periodic_bucket is not None:
            if bucket < self._periodic_bucket:
                self._periodic_bucket = bucket
                return None
            if bucket == self._periodic_bucket:
                return None
        if bucket < 1:
            self._periodic_bucket = bucket
            return None
        # Set only after the save lands, so a loading world retries next poll.
        snapshot = await self.take(episode, bridge, reason=SnapshotReason.periodic, year=year)
        self._periodic_bucket = bucket
        return snapshot

    async def pre_destructive(self, ctx: ToolContext, spec: ToolSpec, args: BaseModel) -> None:
        """A `pre_action_hooks` entry: save before a destructive power.

        Refuses the action while the game is loading a world. A save the game
        rejects travels on as `HubError`, so the power does not land unsaved.
        """
        if not self._pre_destructive:
            return
        if not is_destructive_tool(spec.name):
            return
        power_id = getattr(args, "power_id", None)
        if not isinstance(power_id, str) or not is_destructive_power(
            power_id, self._destructive_globs
        ):
            return
        if await self._load_in_progress(ctx.bridge):
            raise HubError(
                HubErrorCode.GAME_REJECTED,
                "the world is loading; the safety save and this power wait for it",
            )
        year, _game_time = await world_time(ctx.bridge)
        if await self._recently_saved(ctx.episode, year):
            return
        await self.take(ctx.episode, ctx.bridge, reason=SnapshotReason.pre_destructive, year=year)

    async def branch_from(
        self,
        episode: Episode,
        bridge: BridgePort,
        *,
        target_snapshot_id: str,
        slug: str,
        now: datetime | None = None,
    ) -> Branch:
        """Load one save and start a new episode that records where it came from.

        The world being left behind is saved first (`branch_point`): loading
        another world throws it away, and the hub never deletes game files.
        """
        snapshots = await asyncio.to_thread(read_snapshots, episode.path)
        source = next((item for item in snapshots if item.snapshot_id == target_snapshot_id), None)
        if source is None:
            raise HubError(
                HubErrorCode.NOT_FOUND, f"no snapshot {target_snapshot_id} in this episode"
            )
        await self.take(episode, bridge, reason=SnapshotReason.branch_point, trigger_seq=None)
        load = await bridge.call(LOAD_COMMAND, {"path": source.save_name})
        branch = await asyncio.to_thread(
            _create_branch_episode,
            self._episodes_dir,
            slug,
            episode.record.scenario_id,
            episode.record.episode_id,
            source,
            now,
        )
        logger.info(
            "branched %s into %s at %s",
            episode.record.episode_id,
            branch.record.episode_id,
            source.save_name,
        )
        return Branch(episode=branch, snapshot=source, load=load)

    async def _load_in_progress(self, bridge: BridgePort) -> bool:
        try:
            ui_state = await bridge.call(UI_STATE_COMMAND, {})
        except HubError as exc:
            # No UI state, no proof the world is loading: the save decides.
            logger.debug("ui state unavailable before a snapshot: %s", exc.code)
            return False
        return ui_state.get("world_loading") is True

    async def _recently_saved(self, episode: Episode, year: int) -> bool:
        """True when the newest save is younger than `MIN_YEARS_BETWEEN_SAVES`."""
        snapshots = await asyncio.to_thread(read_snapshots, episode.path)
        if not snapshots or year < 1:
            return False
        last = snapshots[-1]
        if last.year < 1:
            return False
        return year - last.year < MIN_YEARS_BETWEEN_SAVES

    async def _publish(self, snapshot: Snapshot, *, game_time: float) -> None:
        """Publish `snapshot_taken`, best effort: a bus failure is logged."""
        bus = self._bus_of()
        if bus is None:
            return
        clock = self._clock_of()
        try:
            await bus.publish(
                Event(
                    seq=1,  # The bus assigns the episode-wide sequence.
                    type=HubEventType.snapshot_taken,
                    source=EventSource.hub,
                    year=snapshot.year,
                    game_time=game_time,
                    wall_time=snapshot.wall_time,
                    rec_time=clock.rec_time(),
                    text=f"Saved the world as {snapshot.save_name}",
                    params={
                        "snapshot_id": snapshot.snapshot_id,
                        "save_name": snapshot.save_name,
                        "reason": str(snapshot.reason),
                        "year": snapshot.year,
                    },
                    attribution=Attribution.none,
                    # The default score; `config/importance.toml` sets the same 30.
                    importance=DEFAULT_IMPORTANCE,
                )
            )
        except Exception as exc:  # noqa: BLE001 - the save is already recorded
            logger.warning("snapshot_taken was not published (%s)", type(exc).__name__)


def _create_branch_episode(
    episodes_dir: Path,
    slug: str,
    scenario_id: str | None,
    source_episode_id: str,
    source: Snapshot,
    now: datetime | None,
) -> Episode:
    """Create the branch folder and point it back at where it came from.

    `branched_from` lives under `episode.json` `state`, the open bookkeeping
    block of CONTRACTS.md section 10: `EpisodeRecord` has no field for it.
    """
    episode = Episode.create(episodes_dir, slug, scenario_id, now=now)
    episode.record.state = {
        "branched_from": {"episode_id": source_episode_id, "snapshot_id": source.snapshot_id},
        "branch_save_name": source.save_name,
    }
    episode.save()
    return episode
