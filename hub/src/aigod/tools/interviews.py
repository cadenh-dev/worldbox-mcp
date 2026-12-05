"""`interview_unit` tool for director, narrator, and human."""

from __future__ import annotations

from typing import Any, cast

from pydantic import BaseModel, Field, field_validator

from aigod.contracts.common import ContractModel, Role
from aigod.studio.interviews.service import InterviewService
from aigod.tools._registry import ToolContext, ToolRegistry, ToolResult, ToolSpec

INTERVIEW_ROLES = frozenset({Role.director, Role.narrator, Role.human})


class InterviewUnitArgs(ContractModel):
    """Arguments of `interview_unit`."""

    event_seq: int | None = Field(
        default=None,
        ge=1,
        description="Optional event seq to ask about; omit for the newest qualifying event.",
    )

    @field_validator("event_seq", mode="before")
    @classmethod
    def reject_booleans(cls, value: object) -> object:
        if isinstance(value, bool):
            raise ValueError("has the wrong type")
        return value


async def interview_unit(ctx: ToolContext, raw_args: BaseModel) -> ToolResult:
    """Interview a living unit near a recent event."""
    args = cast(InterviewUnitArgs, raw_args)
    if ctx.container.contains("interviews"):
        service = cast(InterviewService, ctx.container.get("interviews"))
    else:
        service = InterviewService(
            clock=ctx.clock,
            episode=ctx.episode,
            container=ctx.container,
            bridge=ctx.bridge,
        )
    result = await service.interview_unit(event_seq=args.event_seq)
    payload: dict[str, Any] = {
        "actor_id": result.actor_id,
        "name": result.name,
        "lines": result.lines,
        "cue_id": result.cue_id,
        "duration_s": result.duration_s,
        "event_seq": result.event_seq,
    }
    if result.kingdom_id is not None:
        payload["kingdom_id"] = result.kingdom_id
    return ToolResult(payload)


def register(registry: ToolRegistry) -> None:
    """Register `interview_unit` in the `speech` group with explicit roles."""
    registry.add(
        ToolSpec(
            name="interview_unit",
            group="speech",
            description=(
                "Interview a living unit near a recent event: generates 1-2 in-character"
                " lines, voices them, logs a speech cue, shows a subtitle, and places a"
                " speech bubble over the unit. Free; read-only for the world."
            ),
            params=InterviewUnitArgs,
            roles=INTERVIEW_ROLES,
            acting=False,
            price_key=None,
            handler=interview_unit,
        )
    )
