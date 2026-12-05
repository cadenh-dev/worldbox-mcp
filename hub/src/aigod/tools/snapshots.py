"""Snapshot tools: list the safety saves, and branch an episode from one.

CONTRACTS.md section 8.2 (snapshots row): `snapshots` and `branch_from`, for the
director and the human. `branch_from` loads the save and starts a new episode
whose `episode.json` `state.branched_from` names the episode and snapshot it
came from (CONTRACTS.md sections 10, DECISIONS D-04).
"""

from __future__ import annotations

from pydantic import Field, field_validator

from aigod.contracts.common import ContractModel, Role
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.snapshots.manager import BRANCH_POINT_SKIPPED, SnapshotManager
from aigod.tools._registry import ToolContext, ToolRegistry, ToolResult, ToolSpec

MANAGER_PORT = "snapshot_manager"
SNAPSHOT_ROLES = frozenset({Role.director, Role.human})
DEFAULT_LIMIT = 20
MAX_LIMIT = 50


class SnapshotsArgs(ContractModel):
    """Arguments of `snapshots`."""

    limit: int = Field(
        default=DEFAULT_LIMIT,
        ge=1,
        le=MAX_LIMIT,
        description="How many snapshots to return, newest first.",
    )
    offset: int = Field(default=0, ge=0, description="How many of the newest snapshots to skip.")


class BranchFromArgs(ContractModel):
    """Arguments of `branch_from`."""

    snapshot_id: str = Field(
        min_length=1, max_length=64, description="Id of the snapshot to branch from."
    )
    slug: str = Field(
        min_length=1,
        max_length=64,
        description='Lowercase letters and digits separated by hyphens, e.g. "what-if-the-plague".',
    )

    @field_validator("snapshot_id")
    @classmethod
    def strip_text(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("must not be empty")
        return cleaned


def _manager(ctx: ToolContext) -> SnapshotManager:
    if not ctx.container.contains(MANAGER_PORT):
        raise HubError(HubErrorCode.NOT_FOUND, "snapshots are not available on this hub")
    return ctx.container.get(MANAGER_PORT)


async def snapshots(ctx: ToolContext, args: SnapshotsArgs) -> ToolResult:
    """One page of this episode's snapshots, newest first."""
    manager = _manager(ctx)
    items = await manager.list(ctx.episode)
    newest_first = list(reversed(items))
    page = newest_first[args.offset : args.offset + args.limit]
    return ToolResult(
        {
            "total": len(items),
            "offset": args.offset,
            "has_more": args.offset + len(page) < len(newest_first),
            "snapshots": [item.model_dump(mode="json") for item in page],
        }
    )


async def branch_from(ctx: ToolContext, args: BranchFromArgs) -> ToolResult:
    """Load one save and start a new episode that records where it came from."""
    manager = _manager(ctx)
    branch = await manager.branch_from(
        ctx.episode,
        ctx.bridge,
        target_snapshot_id=args.snapshot_id,
        slug=args.slug,
    )
    data = {
        "ok": True,
        "episode_id": branch.episode.record.episode_id,
        "restart_required": True,
        "snapshot_id": branch.snapshot.snapshot_id,
        "save_name": branch.snapshot.save_name,
        "year": branch.snapshot.year,
        "branched_from": branch.episode.record.state.get("branched_from", {}),
        "source_episode_id": ctx.episode.record.episode_id,
        "load": branch.load,
        "branch_point": (
            branch.branch_point.model_dump(mode="json") if branch.branch_point is not None else None
        ),
    }
    if branch.branch_point is None:
        data["note"] = BRANCH_POINT_SKIPPED
    return ToolResult(data)


def register(registry: ToolRegistry) -> None:
    """Snapshots: the director and the human list saves and branch from one."""
    registry.add(
        ToolSpec(
            name="snapshots",
            group="snapshots",
            description=(
                "List this episode's safety saves, newest first: snapshot id, save name, "
                "year, reason and trigger. Free: it reads the episode folder, not the game."
            ),
            params=SnapshotsArgs,
            roles=SNAPSHOT_ROLES,
            acting=False,
            price_key=None,
            handler=snapshots,
        )
    )
    registry.add(
        ToolSpec(
            name="branch_from",
            group="snapshots",
            description=(
                "Load a snapshot and create a new episode, saving the current world first "
                "when a separate slot is available. The hub keeps writing to the current "
                "episode until restarted with `aigod serve --episode <new id>`. "
                "Free for the director and human."
            ),
            params=BranchFromArgs,
            roles=SNAPSHOT_ROLES,
            acting=False,
            price_key=None,
            handler=branch_from,
        )
    )
