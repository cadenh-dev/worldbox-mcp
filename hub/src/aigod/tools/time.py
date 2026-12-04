"""Time tools (CONTRACTS.md section 8.2 time row; DECISIONS D-11).

`pause`, `resume` and `set_speed` are director and human only. Every other role
calls `request_time_change`: the request is queued for the director and
published as a `time_changed` request event, or applied by the hub itself at
most once per `auto_apply_every_s` real seconds when no director is enabled.
"""

from __future__ import annotations

from pydantic import Field, model_validator

from aigod.contracts.common import ContractModel, Role
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.timectl.arbiter import TimeAction, apply_time_change
from aigod.timectl.events import publish_time_changed
from aigod.tools._registry import ToolContext, ToolRegistry, ToolResult, ToolSpec

DIRECT_ROLES = frozenset({Role.director, Role.human})
REQUEST_ROLES = frozenset({Role.god, Role.narrator, Role.observer})


class NoArgs(ContractModel):
    """These tools take no arguments."""


class SpeedArgs(ContractModel):
    """`set_speed` arguments."""

    speed_id: str = Field(
        min_length=1,
        max_length=64,
        description='World time scale id, for example "x1" or "x5".',
    )


class TimeChangeArgs(ContractModel):
    """`request_time_change` arguments."""

    action: TimeAction
    speed_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=64,
        description='World time scale id; required and only valid for action "set_speed".',
    )
    reason: str | None = Field(
        default=None, min_length=1, max_length=300, description="Why this change is wanted."
    )

    @model_validator(mode="after")
    def speed_id_matches_action(self) -> TimeChangeArgs:
        if self.action == "set_speed" and self.speed_id is None:
            raise ValueError("speed_id is required when action is 'set_speed'")
        if self.action != "set_speed" and self.speed_id is not None:
            raise ValueError("speed_id is only valid when action is 'set_speed'")
        return self


def _request_text(god_id: str, action: str, speed_id: str | None, reason: str | None) -> str:
    text = f"{god_id} requests time change: {action}"
    if speed_id is not None:
        text += f" to {speed_id}"
    if reason is not None:
        text += f" ({reason})"
    return text


def _applied_text(action: str, speed_id: str | None) -> str:
    text = f"Time change applied: {action}"
    if speed_id is not None:
        text += f" to {speed_id}"
    return text


async def _apply_and_publish(
    ctx: ToolContext, action: TimeAction, speed_id: str | None, *, request_id: str | None
) -> dict:
    """Run the game command and publish the applied `time_changed` event."""
    result = await apply_time_change(ctx.bridge, action, speed_id)
    await publish_time_changed(
        ctx,
        params={
            "state": "applied",
            "action": action,
            "speed_id": speed_id,
            "request_id": request_id,
            "applied_by": ctx.god.god_id,
        },
        text=_applied_text(action, speed_id),
        caused_by=ctx.god.god_id,
    )
    return result


async def pause(ctx: ToolContext, _args: NoArgs) -> ToolResult:
    result = await _apply_and_publish(ctx, "pause", None, request_id=None)
    return ToolResult({"ok": True, "action": "pause", **result})


async def resume(ctx: ToolContext, _args: NoArgs) -> ToolResult:
    result = await _apply_and_publish(ctx, "resume", None, request_id=None)
    return ToolResult({"ok": True, "action": "resume", **result})


async def set_speed(ctx: ToolContext, args: SpeedArgs) -> ToolResult:
    result = await _apply_and_publish(ctx, "set_speed", args.speed_id, request_id=None)
    return ToolResult({"ok": True, "action": "set_speed", **result})


async def request_time_change(ctx: ToolContext, args: TimeChangeArgs) -> ToolResult:
    arbiter = ctx.container.get("timectl")
    director = arbiter.director_id()
    if director is None and not arbiter.auto_apply_due():
        raise HubError(
            HubErrorCode.RATE_LIMITED,
            "without a director the hub applies time changes at most once per interval",
            {
                "retry_after_s": arbiter.retry_after_s(),
                "auto_apply_every_s": arbiter.auto_apply_every_s,
            },
        )
    request = arbiter.new_request(
        god_id=ctx.god.god_id,
        action=args.action,
        speed_id=args.speed_id,
        reason=args.reason,
    )
    if director is not None:
        arbiter.enqueue(request)
        await publish_time_changed(
            ctx,
            params={
                "state": "requested",
                "request_id": request.request_id,
                "action": request.action,
                "speed_id": request.speed_id,
                "reason": request.reason,
                "requested_by": request.god_id,
            },
            text=_request_text(request.god_id, request.action, request.speed_id, request.reason),
            caused_by=request.god_id,
        )
        return ToolResult(
            {
                "ok": True,
                "request_id": request.request_id,
                "queued": True,
                "director": director,
                "action": request.action,
            }
        )
    result = await _apply_and_publish(
        ctx, request.action, request.speed_id, request_id=request.request_id
    )
    arbiter.mark_auto_applied()
    return ToolResult(
        {
            "ok": True,
            "request_id": request.request_id,
            "queued": False,
            "applied": True,
            "action": request.action,
            **result,
        }
    )


def register(registry: ToolRegistry) -> None:
    registry.add(
        ToolSpec(
            name="pause",
            group="time",
            description="Pause the simulation. Director and human only; costs no mana.",
            params=NoArgs,
            roles=DIRECT_ROLES,
            acting=False,
            price_key=None,
            handler=pause,
        )
    )
    registry.add(
        ToolSpec(
            name="resume",
            group="time",
            description="Resume the simulation. Director and human only; costs no mana.",
            params=NoArgs,
            roles=DIRECT_ROLES,
            acting=False,
            price_key=None,
            handler=resume,
        )
    )
    registry.add(
        ToolSpec(
            name="set_speed",
            group="time",
            description=(
                'Set the simulation speed by WorldTimeScaleAsset id (for example "x5"). '
                "Director and human only; costs no mana."
            ),
            params=SpeedArgs,
            roles=DIRECT_ROLES,
            acting=False,
            price_key=None,
            handler=set_speed,
        )
    )
    registry.add(
        ToolSpec(
            name="request_time_change",
            group="time",
            description=(
                "Ask for a time change (pause, resume, set_speed). Queued for the director as a "
                "time_changed request; without a director the hub applies it itself, at most "
                "once per auto_apply_every_s real seconds. Costs no mana."
            ),
            params=TimeChangeArgs,
            roles=REQUEST_ROLES,
            acting=False,
            price_key=None,
            handler=request_time_change,
        )
    )
