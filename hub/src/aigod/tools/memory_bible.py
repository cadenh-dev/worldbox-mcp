"""`bible_*` MCP tools for the shared lore bible (`data/world_bible/`)."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from aigod.contracts.common import Role
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Event
from aigod.memory.bible.store import (
    SECTIONS,
    BibleStore,
    ProposalState,
    check_section,
    clean_lore_text,
    truncate_section_text,
)
from aigod.tools._registry import ToolContext, ToolRegistry, ToolResult, ToolSpec

MAX_PROPOSALS_PER_IDENTITY_EPISODE = 20
DEFAULT_READ_MAX_CHARS = 4000
READ_MAX_CHARS_RANGE = (200, 20000)
PROPOSALS_LIMIT_RANGE = (1, 100)

ACCEPT_ROLES = frozenset({Role.narrator, Role.human})


class BibleReadArgs(BaseModel):
    """Arguments accepted by `bible_read`."""

    model_config = ConfigDict(extra="forbid")

    section: str | None = Field(
        default=None,
        description=(
            "Optional section name (factions, gods, history, places, rules). "
            "Omit to get the index of all sections and the open proposal count."
        ),
    )
    max_chars: int = Field(
        default=DEFAULT_READ_MAX_CHARS,
        ge=READ_MAX_CHARS_RANGE[0],
        le=READ_MAX_CHARS_RANGE[1],
        description="Maximum characters of a section to return (200-20000).",
    )

    @field_validator("max_chars", mode="before")
    @classmethod
    def _reject_bool(cls, value: Any) -> Any:
        if isinstance(value, bool):
            raise ValueError("max_chars must be an integer")
        return value


class BibleProposeArgs(BaseModel):
    """Arguments accepted by `bible_propose`."""

    model_config = ConfigDict(extra="forbid")

    section: str = Field(description=f"Section to extend: one of {', '.join(SECTIONS)}.")
    text: str = Field(
        description=(
            "Proposed lore line (1-1000 characters after cleaning; "
            "newlines collapse to single spaces and a leading '#' is escaped)."
        )
    )

    @field_validator("text", mode="before")
    @classmethod
    def _clean_text(cls, value: Any) -> Any:
        if isinstance(value, str):
            return clean_lore_text(value)
        return value


class BibleProposalsArgs(BaseModel):
    """Arguments accepted by `bible_proposals`."""

    model_config = ConfigDict(extra="forbid")

    state: Literal["open", "accepted", "rejected"] = Field(
        default="open", description="Which proposals to list."
    )
    limit: int = Field(default=20, ge=PROPOSALS_LIMIT_RANGE[0], le=PROPOSALS_LIMIT_RANGE[1])
    offset: int = Field(default=0, ge=0)

    @field_validator("limit", "offset", mode="before")
    @classmethod
    def _reject_bool(cls, value: Any) -> Any:
        if isinstance(value, bool):
            raise ValueError("must be an integer")
        return value


class BibleAcceptArgs(BaseModel):
    """Arguments accepted by `bible_accept`."""

    model_config = ConfigDict(extra="forbid")

    proposal_id: str = Field(description="Proposal id like p000001.")
    text: str | None = Field(
        default=None,
        description="Optional replacement text; defaults to the proposal text.",
    )

    @field_validator("text", mode="before")
    @classmethod
    def _clean_text(cls, value: Any) -> Any:
        if isinstance(value, str):
            return clean_lore_text(value)
        return value


class BibleRejectArgs(BaseModel):
    """Arguments accepted by `bible_reject`."""

    model_config = ConfigDict(extra="forbid")

    proposal_id: str = Field(description="Proposal id like p000001.")


async def bible_read(ctx: ToolContext, raw_args: BaseModel) -> ToolResult:
    """Read the bible index or one section (long sections return the newest text)."""
    args = cast(BibleReadArgs, raw_args)
    store = _get_store(ctx)
    if args.section is None:
        return ToolResult(
            {
                "sections": await asyncio.to_thread(store.list_sections),
                "open_proposals": await asyncio.to_thread(store.open_proposal_count),
            }
        )
    section = check_section(args.section)
    content = await asyncio.to_thread(store.read_section, section)
    text, truncated = truncate_section_text(content, args.max_chars)
    return ToolResult({"section": section, "text": text, "truncated": truncated})


async def bible_propose(ctx: ToolContext, raw_args: BaseModel) -> ToolResult:
    """Append an open lore proposal for the narrator to accept or reject."""
    args = cast(BibleProposeArgs, raw_args)
    store = _get_store(ctx)
    section = check_section(args.section)
    episode_id = ctx.episode.record.episode_id
    god_id = ctx.god.god_id
    count = await asyncio.to_thread(store.count_author_episode, god_id, episode_id)
    if count >= MAX_PROPOSALS_PER_IDENTITY_EPISODE:
        raise HubError(
            HubErrorCode.RATE_LIMITED,
            f"bible proposal limit ({MAX_PROPOSALS_PER_IDENTITY_EPISODE}) reached for "
            f"{god_id} in episode {episode_id}",
        )
    year = await _latest_known_year(ctx)
    proposal = await store.propose(
        section=section,
        text=args.text,
        author=god_id,
        role=ctx.god.role,
        episode_id=episode_id,
        year=year,
        wall_time=ctx.clock.now_wall(),
    )
    return ToolResult({"proposal_id": proposal.proposal_id})


async def bible_proposals(ctx: ToolContext, raw_args: BaseModel) -> ToolResult:
    """List proposals by state, newest first."""
    args = cast(BibleProposalsArgs, raw_args)
    store = _get_store(ctx)
    state = ProposalState(args.state)
    proposals = await asyncio.to_thread(store.read_proposals)
    matching = [p for p in proposals if p.state == state]
    matching.reverse()
    total = len(matching)
    page = matching[args.offset : args.offset + args.limit]
    return ToolResult(
        {
            "proposals": [p.model_dump(mode="json") for p in page],
            "total": total,
            "has_more": args.offset + len(page) < total,
        }
    )


async def bible_accept(ctx: ToolContext, raw_args: BaseModel) -> ToolResult:
    """Accept a proposal: append its line to the section and mark it accepted."""
    args = cast(BibleAcceptArgs, raw_args)
    store = _get_store(ctx)
    proposal = await asyncio.to_thread(store.get_proposal, args.proposal_id)
    if proposal is None:
        raise HubError(HubErrorCode.NOT_FOUND, f"unknown proposal: {args.proposal_id}")
    text = args.text if args.text is not None else proposal.text
    year_text = str(proposal.year) if proposal.year else "unknown"
    line = f"- {text} _({proposal.author}, year {year_text})_"
    decided = await store.decide(
        args.proposal_id,
        state=ProposalState.accepted,
        decided_by=ctx.god.god_id,
        decided_wall=ctx.clock.now_wall(),
        line=(proposal.section, line),
    )
    return ToolResult({"proposal": decided.model_dump(mode="json")})


async def bible_reject(ctx: ToolContext, raw_args: BaseModel) -> ToolResult:
    """Reject a proposal without changing any section."""
    args = cast(BibleRejectArgs, raw_args)
    store = _get_store(ctx)
    proposal = await asyncio.to_thread(store.get_proposal, args.proposal_id)
    if proposal is None:
        raise HubError(HubErrorCode.NOT_FOUND, f"unknown proposal: {args.proposal_id}")
    decided = await store.decide(
        args.proposal_id,
        state=ProposalState.rejected,
        decided_by=ctx.god.god_id,
        decided_wall=ctx.clock.now_wall(),
    )
    return ToolResult({"proposal": decided.model_dump(mode="json")})


def _get_store(ctx: ToolContext) -> BibleStore:
    if ctx.container.contains("bible_store"):
        return cast(BibleStore, ctx.container.get("bible_store"))
    raise HubError(HubErrorCode.INTERNAL, "bible_store is not available")


async def _latest_known_year(ctx: ToolContext) -> int:
    """Latest known event year from the bus's `events.jsonl` tail; 0 without a bus."""
    if not ctx.container.contains("event_bus"):
        return 0
    events_path = ctx.episode.path / "events.jsonl"
    return await asyncio.to_thread(_year_from_events_jsonl, events_path)


def _year_from_events_jsonl(path: Path, chunk_size: int = 8192) -> int:
    if not path.is_file():
        return 0
    with path.open("rb") as handle:
        offset = handle.seek(0, os.SEEK_END)
        if offset == 0:
            return 0
        remainder = b""
        while offset > 0:
            read_start = max(0, offset - chunk_size)
            handle.seek(read_start)
            chunk = handle.read(offset - read_start) + remainder
            offset = read_start
            lines = chunk.split(b"\n")
            if offset > 0:
                remainder = lines[0]
                candidates = lines[1:]
            else:
                remainder = b""
                candidates = lines
            for raw_bytes in reversed(candidates):
                text = raw_bytes.decode("utf-8", errors="replace").rstrip("\r").strip()
                if not text:
                    continue
                try:
                    event = Event.model_validate_json(text)
                except (ValueError, ValidationError):
                    continue
                if event.year != 0:
                    return event.year
    return 0


def register(registry: ToolRegistry) -> None:
    """Register the `bible_*` tools."""
    registry.add(
        ToolSpec(
            name="bible_read",
            group="memory",
            description=(
                "Read the shared lore bible. Without a section: the index of all sections and "
                "the open proposal count. With a section: its text, newest lore last "
                "(long sections return the heading plus the newest max_chars). Free."
            ),
            params=BibleReadArgs,
            roles=None,
            acting=False,
            price_key=None,
            handler=bible_read,
        )
    )
    registry.add(
        ToolSpec(
            name="bible_propose",
            group="memory",
            description=(
                "Propose a lore line for a bible section (1-1000 chars after cleaning). "
                "The narrator or the human accepts or rejects it. Free; up to 20 proposals "
                "per identity per episode, 200 open in total."
            ),
            params=BibleProposeArgs,
            roles=None,
            acting=False,
            price_key=None,
            handler=bible_propose,
        )
    )
    registry.add(
        ToolSpec(
            name="bible_proposals",
            group="memory",
            description="List bible proposals by state, newest first. Free.",
            params=BibleProposalsArgs,
            roles=None,
            acting=False,
            price_key=None,
            handler=bible_proposals,
        )
    )
    registry.add(
        ToolSpec(
            name="bible_accept",
            group="memory",
            description=(
                "Accept a bible proposal: append its line to the section and mark it accepted. "
                "Narrator and human only. Free."
            ),
            params=BibleAcceptArgs,
            roles=ACCEPT_ROLES,
            acting=False,
            price_key=None,
            handler=bible_accept,
        )
    )
    registry.add(
        ToolSpec(
            name="bible_reject",
            group="memory",
            description=(
                "Reject a bible proposal without changing any section. "
                "Narrator and human only. Free."
            ),
            params=BibleRejectArgs,
            roles=ACCEPT_ROLES,
            acting=False,
            price_key=None,
            handler=bible_reject,
        )
    )
