"""Audience poll tools (CONTRACTS.md section 8.2, group `audience`, a03)."""

from __future__ import annotations

from pydantic import BaseModel

from aigod.audience.voting.manager import PollManager
from aigod.audience.voting.models import PollCloseArgs, PollOpenArgs, PollStatusArgs
from aigod.contracts.common import Role
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.tools._registry import ToolContext, ToolRegistry, ToolResult, ToolSpec

POLL_MANAGER_PORT = "poll_manager"
POLL_CONTROL_ROLES = frozenset({Role.director, Role.human})
POLL_STATUS_ROLES = frozenset(role for role in Role if role != Role.audience)


def _manager(ctx: ToolContext) -> PollManager:
    if not ctx.container.contains(POLL_MANAGER_PORT):
        raise HubError(HubErrorCode.NOT_FOUND, "polls are not running")
    return ctx.container.get(POLL_MANAGER_PORT)


async def poll_open(ctx: ToolContext, raw: BaseModel) -> ToolResult:
    """Open a timed viewer poll with 2 to 4 acting-tool options."""
    assert isinstance(raw, PollOpenArgs)
    result = await _manager(ctx).open(raw)
    return ToolResult(result)


async def poll_close(ctx: ToolContext, raw: BaseModel) -> ToolResult:
    """Close the active viewer poll early and run its winning option."""
    assert isinstance(raw, PollCloseArgs)
    result = await _manager(ctx).close("tool")
    return ToolResult(result)


async def poll_status(ctx: ToolContext, raw: BaseModel) -> ToolResult:
    """Return the active or most recently closed viewer poll."""
    assert isinstance(raw, PollStatusArgs)
    result = _manager(ctx).status()
    return ToolResult(result)


def register(registry: ToolRegistry) -> None:
    """Register `poll_open`, `poll_close`, and `poll_status` in group `audience`."""
    registry.add(
        ToolSpec(
            name="poll_open",
            group="audience",
            description=(
                "Open a timed viewer poll with 2 to 4 acting-tool options. Chat viewers "
                "vote with !vote <n>; when the poll closes, the winning option runs as "
                "the audience identity."
            ),
            params=PollOpenArgs,
            roles=POLL_CONTROL_ROLES,
            acting=False,
            price_key=None,
            handler=poll_open,
        )
    )
    registry.add(
        ToolSpec(
            name="poll_close",
            group="audience",
            description="Close the currently open viewer poll immediately and run its winner.",
            params=PollCloseArgs,
            roles=POLL_CONTROL_ROLES,
            acting=False,
            price_key=None,
            handler=poll_close,
        )
    )
    registry.add(
        ToolSpec(
            name="poll_status",
            group="audience",
            description="Read the current or most recently closed viewer poll and its vote counts.",
            params=PollStatusArgs,
            roles=POLL_STATUS_ROLES,
            acting=False,
            price_key=None,
            handler=poll_status,
        )
    )
