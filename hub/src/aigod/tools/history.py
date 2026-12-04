"""History tools: yearly series and a 50-year digest from the stats database.

The `stats_reader` port (StatsReader over a copy of `stats.s3db`) is the only
source. All of its methods block, so every call runs through
`asyncio.to_thread`, never on the event loop thread. Without the port there is
no stats database and both tools fail with `NOT_FOUND`.

Counters in `<Meta>Yearly<N>` tables are per-interval flows (deaths of that
year); levels such as `population` are snapshots. A summary sums the flows and
takes the difference of the levels. War counts, for the world and for one
kingdom, all come from `WorldLogMessage` rows, which name the kingdom on each
row, so wars started and ended stay consistent with each other; the world's
city counts come from `WorldYearly1` and a kingdom's own events from its log
rows. `peaces_made` in `WorldYearly1` may be a better source for wars ended
once the live check confirms what it counts.
"""

from __future__ import annotations

import asyncio
from typing import Any

from pydantic import Field

from aigod.contracts.common import ContractModel
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.stats.years import year_end_time, year_start_time
from aigod.tools._registry import ToolContext, ToolRegistry, ToolResult, ToolSpec

STATS_PORT = "stats_reader"
WINDOW_YEARS = 50
WORLD_ID = 0
WAR_STARTED = "diplomacy_war_started"
WAR_ENDED = "diplomacy_war_ended"
CITY_CREATED = "city_new"
CITY_DESTROYED = "city_destroyed"
KINGDOM_EVENTS = frozenset({WAR_STARTED, WAR_ENDED, CITY_CREATED, CITY_DESTROYED})


class StatsSeriesArgs(ContractModel):
    """Arguments of `stats_series`."""

    meta: str = Field(
        min_length=1,
        description="Stats object type: World, Kingdom, City, War, Clan, ...",
    )
    id: int = Field(description="Stats object id; 0 for the World meta.")
    field: str = Field(
        min_length=1,
        description="Yearly column to read, for example population, deaths or wars_started.",
    )
    from_year: int | None = Field(default=None, description="First in-game year, inclusive.")
    to_year: int | None = Field(default=None, description="Last in-game year, inclusive.")


class HistorySummaryArgs(ContractModel):
    """Arguments of `history_summary`."""

    kingdom_id: int | None = Field(
        default=None,
        description="One kingdom, or null for the whole world.",
    )


def _reader(ctx: ToolContext) -> Any:
    """The stats reader port, or a clear `NOT_FOUND` when there is none."""
    if not ctx.container.contains(STATS_PORT):
        raise HubError(HubErrorCode.NOT_FOUND, "stats database not available")
    return ctx.container.get(STATS_PORT)


def _sampling_interval(points: list[tuple[int, int | float]]) -> int | None:
    """Year spacing of the returned points, or None for fewer than two.

    The reader picks the interval table itself and strides long series, so
    the honest answer is the gap between consecutive points, not a table
    name.
    """
    if len(points) < 2:
        return None
    return min(second[0] - first[0] for first, second in zip(points, points[1:], strict=False))


async def stats_series(ctx: ToolContext, args: StatsSeriesArgs) -> ToolResult:
    """Yearly `(year, value)` rows of one stats object's counter."""
    reader = _reader(ctx)
    points = await asyncio.to_thread(
        reader.series,
        args.meta,
        args.id,
        args.field,
        from_year=args.from_year,
        to_year=args.to_year,
    )
    if not points:
        latest = await asyncio.to_thread(reader.latest, args.meta, args.id)
        if not latest:
            raise HubError(HubErrorCode.BAD_ARGS, f"{args.meta.lower()} {args.id} not found")
    return ToolResult(
        {
            "meta": args.meta,
            "id": args.id,
            "field": args.field,
            "interval": _sampling_interval(points),
            "points": [[year, value] for year, value in points],
        }
    )


async def _series(
    reader: Any,
    meta: str,
    id: int,
    field: str,
    from_year: int,
    to_year: int,
) -> list[tuple[int, int | float]]:
    return await asyncio.to_thread(
        reader.series, meta, id, field, from_year=from_year, to_year=to_year
    )


async def _population(
    reader: Any, meta: str, id: int, field: str, from_year: int, to_year: int
) -> dict[str, int | float] | None:
    """First and last level in the window and their difference, or None."""
    points = await _series(reader, meta, id, field, from_year, to_year)
    if not points:
        return None
    start, end = points[0][1], points[-1][1]
    return {"start": start, "end": end, "change": end - start}


async def _log_counts(
    reader: Any,
    from_year: int,
    to_year: int,
    *,
    kingdom_id: int | None = None,
    asset_ids: frozenset[str],
) -> dict[str, int]:
    """Count `WorldLogMessage` rows per asset id inside the year window.

    The window is `[year_start_time(from_year), year_end_time(to_year))` in
    game seconds, the same span `series` uses. One `count_log` query
    aggregates every asset, so no log row is ever read into the hub.
    """
    return await asyncio.to_thread(
        reader.count_log,
        sorted(asset_ids),
        year_start_time(from_year),
        year_end_time(to_year),
        kingdom_id=kingdom_id,
    )


def _empty_summary(kingdom_id: int | None) -> dict[str, Any]:
    """A world without a single yearly row has no window to summarize."""
    return {
        "kingdom_id": kingdom_id,
        "from_year": None,
        "to_year": None,
        "population": None,
        "wars_started": None,
        "wars_ended": None,
        "cities_created": None,
        "cities_destroyed": None,
    }


async def history_summary(ctx: ToolContext, args: HistorySummaryArgs) -> ToolResult:
    """A compact digest of the last 50 in-game years."""
    reader = _reader(ctx)
    world = await asyncio.to_thread(reader.latest, "World", WORLD_ID)
    if not world:
        return ToolResult(_empty_summary(args.kingdom_id))
    to_year = world["year"]
    from_year = max(1, to_year - WINDOW_YEARS + 1)
    data: dict[str, Any] = {
        "kingdom_id": args.kingdom_id,
        "from_year": from_year,
        "to_year": to_year,
    }
    if args.kingdom_id is None:
        data["population"] = await _population(
            reader, "World", WORLD_ID, "population_civ", from_year, to_year
        )
        for field in ("cities_created", "cities_destroyed"):
            points = await _series(reader, "World", WORLD_ID, field, from_year, to_year)
            data[field] = sum(value for _year, value in points)
        counts = await _log_counts(
            reader, from_year, to_year, asset_ids=frozenset({WAR_STARTED, WAR_ENDED})
        )
        data["wars_started"] = counts[WAR_STARTED]
        data["wars_ended"] = counts[WAR_ENDED]
    else:
        data["population"] = await _population(
            reader, "Kingdom", args.kingdom_id, "population", from_year, to_year
        )
        if data["population"] is None:
            latest = await asyncio.to_thread(reader.latest, "Kingdom", args.kingdom_id)
            if not latest:
                raise HubError(HubErrorCode.BAD_ARGS, f"kingdom {args.kingdom_id} not found")
        counts = await _log_counts(
            reader,
            from_year,
            to_year,
            kingdom_id=args.kingdom_id,
            asset_ids=KINGDOM_EVENTS,
        )
        data["wars_started"] = counts[WAR_STARTED]
        data["wars_ended"] = counts[WAR_ENDED]
        data["cities_created"] = counts[CITY_CREATED]
        data["cities_destroyed"] = counts[CITY_DESTROYED]
    return ToolResult(data)


def register(registry: ToolRegistry) -> None:
    """History tools: every role may read the world's past (CONTRACTS 8.2)."""
    registry.add(
        ToolSpec(
            name="stats_series",
            group="history",
            description=(
                "Return the yearly history of one counter of one kingdom, city,"
                " war or other stats object as [year, value] points: per-year"
                " counts for flow fields (deaths, wars_started), snapshots for"
                " level fields (population). At most 200 points; interval is the"
                " stride in years between them, null for fewer than two points."
            ),
            params=StatsSeriesArgs,
            roles=None,
            acting=False,
            price_key=None,
            handler=stats_series,
        )
    )
    registry.add(
        ToolSpec(
            name="history_summary",
            group="history",
            description=(
                "Return a compact digest of the last 50 in-game years: population"
                " change, wars started and ended, and cities created and destroyed,"
                " for the whole world or for one kingdom. A kingdom's counts are"
                " the wars and city events it started or was named in by the"
                " game's log, which may name only the attacker."
            ),
            params=HistorySummaryArgs,
            roles=None,
            acting=False,
            price_key=None,
            handler=history_summary,
        )
    )
