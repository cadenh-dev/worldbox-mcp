"""The `highlights` tool: the episode's most dramatic moments, ranked.

Reads the stored `events.jsonl` of the current episode, clusters and scores
it, and returns one page of `Highlight` records (CONTRACTS.md section 5.5).
When the `stats_reader` port (h12) is present, a kingdom that lost more than
30 % of its population inside a highlight's year window adds a shock bonus.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from pydantic import Field

from aigod.contracts.common import ContractModel
from aigod.contracts.studio import Highlight
from aigod.highlights.build import build_highlights
from aigod.highlights.scoring import PopulationDrop, reader_population_drop
from aigod.highlights.store import read_events
from aigod.tools._registry import ToolContext, ToolRegistry, ToolResult, ToolSpec

STATS_PORT = "stats_reader"
DEFAULT_LIMIT = 10
MAX_LIMIT = 50


class HighlightsArgs(ContractModel):
    """Arguments of `highlights`."""

    limit: int = Field(
        default=DEFAULT_LIMIT,
        ge=1,
        le=MAX_LIMIT,
        description="How many highlights to return, best first.",
    )
    offset: int = Field(
        default=0,
        ge=0,
        description="How many of the best highlights to skip.",
    )


def _population(ctx: ToolContext) -> PopulationDrop | None:
    """The h12 drop lookup, or None when this hub has no stats database."""
    if not ctx.container.contains(STATS_PORT):
        return None
    return reader_population_drop(ctx.container.get(STATS_PORT))


def _build(episode_path: Path, population: PopulationDrop | None) -> list[Highlight]:
    """Blocking half of the tool: read the log, cluster, score."""
    return build_highlights(read_events(episode_path), population=population)


async def highlights(ctx: ToolContext, args: HighlightsArgs) -> ToolResult:
    """Ranked highlights of this episode, paginated."""
    items = await asyncio.to_thread(_build, ctx.episode.path, _population(ctx))
    page = items[args.offset : args.offset + args.limit]
    return ToolResult(
        {
            "total": len(items),
            "offset": args.offset,
            "has_more": args.offset + len(page) < len(items),
            "highlights": [item.model_dump(mode="json") for item in page],
        }
    )


def register(registry: ToolRegistry) -> None:
    """History tools: every role may read the episode's highlights."""
    registry.add(
        ToolSpec(
            name="highlights",
            group="history",
            description=(
                "Return the most dramatic moments of this episode as scored"
                " highlights, best first: score, title, start and end year,"
                " padded recording span, tile for the camera, event seqs and"
                " gods. Free: it reads the recorded event log, not the game."
            ),
            params=HighlightsArgs,
            roles=None,
            acting=False,
            price_key=None,
            handler=highlights,
        )
    )
