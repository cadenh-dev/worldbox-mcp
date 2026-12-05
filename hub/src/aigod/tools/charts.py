"""Overlay chart tool: show animated historical stat charts on stream."""

from __future__ import annotations

import asyncio
import logging
from itertools import count
from typing import Any

from pydantic import Field, field_validator, model_validator

from aigod.contracts.common import ContractModel, Role
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.overlay import OverlayMessage
from aigod.contracts.studio import CueKind
from aigod.core.container import ServiceContainer
from aigod.overlay.charts.core import (
    DEFAULT_DURATION_S,
    MAX_DURATION_S,
    MAX_IDS,
    MAX_TITLE_CHARS,
    MIN_DURATION_S,
    SERIES_COLORS,
    build_chart,
    resolve_series_names,
)
from aigod.tools._registry import ToolContext, ToolRegistry, ToolResult, ToolSpec

logger = logging.getLogger(__name__)

STATS_PORT = "stats_reader"
OVERLAY_SINK_PORT = "overlay_sink"
CUE_LOG_PORT = "cue_log"
CHART_COUNTER_PORT = "chart_counter"

SHOW_CHART_ROLES = frozenset({Role.director, Role.narrator, Role.human})


class ShowChartArgs(ContractModel):
    """Arguments of `show_chart`."""

    meta: str = Field(
        min_length=1,
        description="Stats object type: World, Kingdom, City, War, Clan, ...",
    )
    ids: list[int] = Field(
        min_length=1,
        max_length=MAX_IDS,
        description="1 to 5 distinct stats object ids; order decides line colors.",
    )
    field: str = Field(
        min_length=1,
        description="Yearly counter column to plot, such as population or deaths.",
    )
    from_year: int | None = Field(default=None, ge=1, description="First in-game year, inclusive.")
    to_year: int | None = Field(default=None, ge=1, description="Last in-game year, inclusive.")
    title: str | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_TITLE_CHARS,
        description="Optional chart title (1..60 chars).",
    )
    duration_s: float = Field(
        default=DEFAULT_DURATION_S,
        ge=MIN_DURATION_S,
        le=MAX_DURATION_S,
        allow_inf_nan=False,
        description="Seconds the chart stays visible (3..20).",
    )

    @field_validator("ids", mode="before")
    @classmethod
    def check_ids_no_bools_or_dupes(cls, value: object) -> object:
        if not isinstance(value, list):
            return value
        if any(isinstance(item, bool) for item in value):
            raise ValueError("ids must be integers, not booleans")
        if len(set(value)) != len(value):
            raise ValueError("ids must be distinct")
        return value

    @field_validator("from_year", "to_year", "duration_s", mode="before")
    @classmethod
    def reject_booleans(cls, value: object) -> object:
        if isinstance(value, bool):
            raise ValueError("has the wrong type")
        return value

    @field_validator("meta", "field", "title")
    @classmethod
    def strip_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("must not be empty")
        return cleaned

    @model_validator(mode="after")
    def check_year_span(self) -> ShowChartArgs:
        if (
            self.from_year is not None
            and self.to_year is not None
            and self.from_year > self.to_year
        ):
            raise ValueError("from_year must be <= to_year")
        return self


def _require_port(container: ServiceContainer, port: str, message: str) -> Any:
    if not container.contains(port):
        raise HubError(HubErrorCode.NOT_FOUND, message)
    return container.get(port)


def _next_chart_id(container: ServiceContainer) -> str:
    if not container.contains(CHART_COUNTER_PORT):
        container.set(CHART_COUNTER_PORT, count(1))
    counter: count[int] = container.get(CHART_COUNTER_PORT)
    return f"chart-{next(counter)}"


async def show_chart(ctx: ToolContext, args: ShowChartArgs) -> ToolResult:
    """Plot 1..5 historical stat series on the stream overlay."""
    reader = _require_port(ctx.container, STATS_PORT, "stats database not available")
    sink = _require_port(ctx.container, OVERLAY_SINK_PORT, "overlay not available")

    chart = await asyncio.to_thread(
        build_chart,
        reader,
        args.meta,
        args.ids,
        args.field,
        args.from_year,
        args.to_year,
        None,
        title=args.title,
        duration_s=args.duration_s,
    )
    names = await resolve_series_names(ctx.bridge, args.meta, args.ids)
    color_to_id = dict(zip(SERIES_COLORS, args.ids, strict=False))
    named_series = [
        item.model_copy(update={"name": names.get(color_to_id[item.color_hex], item.name)})
        if item.color_hex in color_to_id
        else item
        for item in chart.series
    ]
    chart = chart.model_copy(
        update={"chart_id": _next_chart_id(ctx.container), "series": named_series}
    )

    await sink.send(OverlayMessage(chart))

    if ctx.container.contains(CUE_LOG_PORT):
        cue_log = ctx.container.get(CUE_LOG_PORT)
        if not getattr(cue_log, "finished", False):
            rec_time = ctx.clock.rec_time()
            if rec_time is not None:
                try:
                    await cue_log.add(
                        CueKind.overlay,
                        start_rec=rec_time,
                        end_rec=rec_time + args.duration_s,
                        text=chart.title,
                        params={
                            "chart_id": chart.chart_id,
                            "meta": args.meta,
                            "field": args.field,
                            "ids": list(args.ids),
                        },
                    )
                except Exception:
                    logger.exception("failed to record chart cue")

    return ToolResult(
        {
            "chart_id": chart.chart_id,
            "title": chart.title,
            "series": [
                {
                    "name": item.name,
                    "color_hex": item.color_hex,
                    "points": len(item.points),
                    "first_year": item.points[0][0],
                    "last_year": item.points[-1][0],
                }
                for item in chart.series
            ],
        }
    )


def register(registry: ToolRegistry) -> None:
    """Register `show_chart` in the `history` group with explicit roles."""
    registry.add(
        ToolSpec(
            name="show_chart",
            group="history",
            description=(
                "Display an animated line chart of 1 to 5 stats series on the"
                " stream overlay for a few seconds. Reads historical yearly data"
                " from the stats database."
            ),
            params=ShowChartArgs,
            roles=SHOW_CHART_ROLES,
            acting=False,
            price_key=None,
            handler=show_chart,
        )
    )
