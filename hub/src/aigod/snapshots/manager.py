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
import re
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
from aigod.core.episode import _SLUG_RE, Episode, _as_utc
from aigod.snapshots.names import SNAPSHOT_PREFIX, save_name, snapshot_id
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
BRANCH_POINT_SKIPPED = "Skipped the branch-point save because only one save slot is configured."
_SNAPSHOT_ID_RE = re.compile(rf"{SNAPSHOT_PREFIX}-(\d+)")


@dataclass(frozen=True)
class Branch:
    """The new episode of a `branch_from` call, and what it was made from."""

    episode: Episode
    snapshot: Snapshot
    load: dict[str, Any]
    branch_point: Snapshot | None


def is_destructive_tool(tool_name: str) -> bool:
    """True for the tools that apply a power: `cast`, `cast_path`, `cast_area`."""
    return fnmatch.fnmatchcase(tool_name, DESTRUCTIVE_TOOL_GLOB)


def is_destructive_power(power_id: str, globs: Sequence[str]) -> bool:
    """True when `power_id` matches one of the `[destructive].powers` globs."""
    return any(fnmatch.fnmatchcase(power_id, pattern) for pattern in globs)


async def world_time(bridge: BridgePort, *, strict: bool = False) -> tuple[int, float]:
    """Read the world time. In strict mode, let the caller handle bridge errors."""
    try:
        result = await bridge.call(WORLD_TIME_COMMAND, {})
    except HubError:
        if strict:
            raise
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
        # The most recent `year // every_years` accounted for by the watcher.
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
        avoid: str | None = None,
    ) -> Snapshot | None:
        """Save the world unless the only slot is protected by `avoid`."""
        async with self._lock:
            snapshots = await self.list(episode)
            return await self._take_locked(
                episode,
                bridge,
                snapshots,
                reason=reason,
                year=year,
                trigger_seq=trigger_seq,
                avoid=avoid,
            )

    async def _take_locked(
        self,
        episode: Episode,
        bridge: BridgePort,
        snapshots: list[Snapshot],
        *,
        reason: SnapshotReason,
        year: int | None = None,
        trigger_seq: int | None = None,
        avoid: str | None = None,
    ) -> Snapshot | None:
        episode_id = episode.record.episode_id
        if avoid is not None and self._keep <= 1:
            return None
        # A skipped rotation slot can leave the ids ahead of the entry count.
        index = len(snapshots)
        for existing in snapshots:
            if match := _SNAPSHOT_ID_RE.fullmatch(existing.snapshot_id):
                index = max(index, int(match[1]) + 1)
        name = save_name(episode_id, index, self._keep)
        if name == avoid:
            # Both the id and the name follow the shifted slot, so `branch_from`
            # loads the save its snapshot id names.
            index += 1
            name = save_name(episode_id, index, self._keep)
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

        The first poll saves only on a boundary. Later polls track the bucket
        to catch boundaries between polls. A world that goes backwards waits
        for the next boundary. A pre-destructive save can cover the same year.
        """
        if year < 1:
            return None
        bucket = year // self._every_years
        async with self._lock:
            previous = self._periodic_bucket
            if bucket == previous:
                return None
            first_mid_period = previous is None and year % self._every_years != 0
            rewound = previous is not None and bucket < previous
            if first_mid_period or rewound:
                self._periodic_bucket = bucket
                return None
            if previous is None:
                # Keep the first boundary due if the save fails and the year advances.
                self._periodic_bucket = bucket - 1
            snapshots = await self.list(episode)
            if (
                snapshots
                and snapshots[-1].reason is SnapshotReason.pre_destructive
                and snapshots[-1].year == year
            ):
                self._periodic_bucket = bucket
                return None
            # Set only after the save lands, so a loading world retries next poll.
            snapshot = await self._take_locked(
                episode, bridge, snapshots, reason=SnapshotReason.periodic, year=year
            )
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
        async with self._lock:
            if await self._load_in_progress(ctx.bridge):
                raise HubError(
                    HubErrorCode.GAME_REJECTED,
                    "the world is loading; the safety save and this power wait for it",
                )
            year, _game_time = await world_time(ctx.bridge)
            snapshots = await self.list(ctx.episode)
            last_year = snapshots[-1].year if snapshots else 0
            if 1 <= last_year <= year < last_year + MIN_YEARS_BETWEEN_SAVES:
                return
            await self._take_locked(
                ctx.episode, ctx.bridge, snapshots, reason=SnapshotReason.pre_destructive, year=year
            )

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

        A branch-point save preserves the world being left behind when a
        separate slot is available.
        """
        if _SLUG_RE.fullmatch(slug) is None:
            raise HubError(
                HubErrorCode.BAD_ARGS,
                "slug must be lowercase letters or digits separated by hyphens",
            )
        moment = _as_utc(self._clock_of().now_wall() if now is None else now)
        episode_id = f"{moment:%Y%m%d-%H%M%S}-{slug}"
        folder = self._episodes_dir / episode_id
        async with self._lock:
            if folder.exists() or folder.is_symlink():
                raise HubError(HubErrorCode.BAD_ARGS, f"episode already exists: {episode_id}")
            snapshots = await self.list(episode)
            source = _branch_source(snapshots, target_snapshot_id)
            branch_point = await self._take_locked(
                episode,
                bridge,
                snapshots,
                reason=SnapshotReason.branch_point,
                avoid=source.save_name,
            )
            if branch_point is None:
                logger.warning(BRANCH_POINT_SKIPPED)
            load = await bridge.call(LOAD_COMMAND, {"path": source.save_name})
            branch = await asyncio.to_thread(
                _create_branch_episode,
                self._episodes_dir,
                slug,
                episode.record.scenario_id,
                episode.record.episode_id,
                source,
                moment,
            )
        logger.info(
            "branched %s into %s at %s",
            episode.record.episode_id,
            branch.record.episode_id,
            source.save_name,
        )
        return Branch(episode=branch, snapshot=source, load=load, branch_point=branch_point)

    async def _load_in_progress(self, bridge: BridgePort) -> bool:
        try:
            ui_state = await bridge.call(UI_STATE_COMMAND, {})
        except HubError as exc:
            # No UI state, no proof the world is loading: the save decides.
            logger.debug("ui state unavailable before a snapshot: %s", exc.code)
            return False
        return ui_state.get("world_loading") is True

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


def _branch_source(snapshots: list[Snapshot], target_snapshot_id: str) -> Snapshot:
    for index, source in enumerate(snapshots):
        if source.snapshot_id == target_snapshot_id:
            if any(item.save_name == source.save_name for item in snapshots[index + 1 :]):
                raise HubError(
                    HubErrorCode.BAD_ARGS,
                    f"snapshot {target_snapshot_id} was overwritten by a newer save",
                )
            return source
    raise HubError(HubErrorCode.NOT_FOUND, f"no snapshot {target_snapshot_id} in this episode")


def _create_branch_episode(
    episodes_dir: Path,
    slug: str,
    scenario_id: str | None,
    source_episode_id: str,
    source: Snapshot,
    now: datetime,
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
