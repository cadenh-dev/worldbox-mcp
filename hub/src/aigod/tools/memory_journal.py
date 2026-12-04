"""`journal_write` and `journal_read` MCP tools for private per-god memory."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any, cast

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Event
from aigod.memory.journal.store import (
    MAX_TAGS,
    MAX_TEXT_LENGTH,
    JournalEntry,
    JournalStore,
    normalize_tags,
    validate_tag,
)
from aigod.tools._registry import ToolContext, ToolRegistry, ToolResult, ToolSpec

MAX_WRITES_PER_EPISODE = 200
MAX_READ_LIMIT = 50


class JournalWriteArgs(BaseModel):
    """Arguments accepted by `journal_write`."""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(
        min_length=1,
        max_length=MAX_TEXT_LENGTH,
        description="Private journal entry (1-500 characters after trimming whitespace).",
    )
    tags: list[str] = Field(
        default_factory=list,
        max_length=MAX_TAGS,
        description="Up to 5 tags, each matching ^[a-z0-9_-]{1,24}$.",
    )

    @field_validator("text", mode="before")
    @classmethod
    def _strip_text(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator("tags")
    @classmethod
    def _validate_tags(cls, value: list[str]) -> list[str]:
        return normalize_tags(value)


class JournalReadArgs(BaseModel):
    """Arguments accepted by `journal_read`."""

    model_config = ConfigDict(extra="forbid")

    limit: int = Field(
        default=10,
        ge=1,
        le=MAX_READ_LIMIT,
        description="Maximum entries to return (1-50).",
    )
    offset: int = Field(
        default=0,
        ge=0,
        description="Number of newest entries to skip.",
    )
    tag: str | None = Field(
        default=None,
        description="Optional tag filter matching ^[a-z0-9_-]{1,24}$.",
    )

    @field_validator("limit", "offset", mode="before")
    @classmethod
    def _reject_bool_ints(cls, value: Any) -> Any:
        if isinstance(value, bool):
            raise ValueError("must be an integer")
        return value

    @field_validator("tag")
    @classmethod
    def _validate_tag(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return validate_tag(value)


async def journal_write(ctx: ToolContext, raw_args: BaseModel) -> ToolResult:
    """Append one entry to the caller's private journal."""
    args = cast(JournalWriteArgs, raw_args)
    store = _get_store(ctx)
    year = await _latest_known_year(ctx)
    entry = JournalEntry(
        wall_time=ctx.clock.now_wall(),
        episode_id=ctx.episode.record.episode_id,
        year=year,
        text=args.text,
        tags=args.tags,
    )
    count = await asyncio.to_thread(
        store.append,
        ctx.god.god_id,
        entry,
        max_per_episode=MAX_WRITES_PER_EPISODE,
    )
    return ToolResult({"entry": entry.model_dump(mode="json"), "count": count})


async def journal_read(ctx: ToolContext, raw_args: BaseModel) -> ToolResult:
    """Read entries from the caller's own journal, newest first."""
    args = cast(JournalReadArgs, raw_args)
    store = _get_store(ctx)
    entries, total = await asyncio.to_thread(
        store.read,
        ctx.god.god_id,
        args.limit,
        args.offset,
        args.tag,
    )
    has_more = args.offset + len(entries) < total
    return ToolResult(
        {
            "entries": [entry.model_dump(mode="json") for entry in entries],
            "total": total,
            "has_more": has_more,
        }
    )


def _get_store(ctx: ToolContext) -> JournalStore:
    if ctx.container.contains("journal_store"):
        return cast(JournalStore, ctx.container.get("journal_store"))
    raise HubError(HubErrorCode.INTERNAL, "journal_store is not available")


async def _latest_known_year(ctx: ToolContext) -> int:
    """Return the latest known event year from `events.jsonl` without calling the bridge."""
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
    """Register `journal_write` and `journal_read`."""
    registry.add(
        ToolSpec(
            name="journal_write",
            group="memory",
            description=(
                "Append a private note to your cross-episode journal (1-500 chars, up to 5 tags). "
                "Free; up to 200 writes per episode."
            ),
            params=JournalWriteArgs,
            roles=None,
            acting=False,
            price_key=None,
            handler=journal_write,
        )
    )
    registry.add(
        ToolSpec(
            name="journal_read",
            group="memory",
            description=(
                "Read your own private journal entries, newest first, with optional tag filtering "
                "and pagination. Free."
            ),
            params=JournalReadArgs,
            roles=None,
            acting=False,
            price_key=None,
            handler=journal_read,
        )
    )
