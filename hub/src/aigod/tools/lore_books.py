"""`write_book` and `read_book` MCP tools (l01)."""

from __future__ import annotations

import asyncio
import logging
from typing import Any, cast

from pydantic import BaseModel, Field, field_validator

from aigod.contracts.common import ContractModel, Role
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.lore.books.store import (
    BookKind,
    BookStore,
    clean_book_text,
    clean_book_title,
)
from aigod.tools._registry import ToolContext, ToolRegistry, ToolResult, ToolSpec

logger = logging.getLogger(__name__)

WRITE_ROLES = frozenset({Role.god, Role.narrator, Role.human})
READ_ROLES = frozenset(Role)
DEFAULT_LIST_LIMIT = 10
MAX_LIST_LIMIT = 100


class WriteBookArgs(ContractModel):
    """Arguments accepted by `write_book`."""

    author_actor_id: int = Field(
        ge=0,
        description=(
            "Id of a living civilized unit with a language, culture, and free city book slot."
        ),
    )
    title: str = Field(
        description="Book title (1-40 characters after trimming, no control characters)."
    )
    text: str = Field(
        description=(
            "Book body (200-4000 characters after cleaning; control characters stripped "
            "except newlines, leading '#' escaped)."
        )
    )
    kind: BookKind = Field(
        default=BookKind.tale,
        description="Book kind metadata: history, scripture, poem, or tale.",
    )

    @field_validator("author_actor_id", mode="before")
    @classmethod
    def _reject_bool_actor_id(cls, value: Any) -> Any:
        if isinstance(value, bool):
            raise ValueError("author_actor_id must be an integer")
        return value

    @field_validator("title", mode="before")
    @classmethod
    def _clean_title(cls, value: Any) -> Any:
        return clean_book_title(value)

    @field_validator("text", mode="before")
    @classmethod
    def _clean_text(cls, value: Any) -> Any:
        return clean_book_text(value)


class ReadBookArgs(ContractModel):
    """Arguments accepted by `read_book`."""

    book_id: int | None = Field(
        default=None,
        ge=1,
        description="Book id to read in full. Omit to list books newest first.",
    )
    limit: int = Field(
        default=DEFAULT_LIST_LIMIT,
        ge=1,
        le=MAX_LIST_LIMIT,
        description="Page size when listing books (1-100).",
    )
    offset: int = Field(
        default=0,
        ge=0,
        description="Offset when listing books.",
    )

    @field_validator("book_id", "limit", "offset", mode="before")
    @classmethod
    def _reject_bool_ints(cls, value: Any) -> Any:
        if isinstance(value, bool):
            raise ValueError("must be an integer")
        return value


async def write_book(ctx: ToolContext, raw_args: BaseModel) -> ToolResult:
    """Author a book in the game, save its text, and index it in the world bible."""
    args = cast(WriteBookArgs, raw_args)
    store = _get_store(ctx)
    year = await _current_year(ctx)

    await asyncio.to_thread(
        store.check_rate_limit,
        ctx.god.god_id,
        year,
        is_human=ctx.god.role == Role.human,
    )

    created = await _bridge(
        ctx,
        "aigod_book_create",
        {"author_actor_id": args.author_actor_id},
    )
    book_id = int(created["book_id"])
    game_name = str(created["name"])

    name = game_name
    renamed = False
    try:
        renamed_result = await _bridge(
            ctx,
            "aigod_book_set",
            {"book_id": book_id, "name": args.title},
        )
        name = str(renamed_result.get("name") or args.title)
        renamed = True
    except HubError as exc:
        logger.warning("aigod_book_set failed for book %s: %s", book_id, exc)

    author_name = await _author_display_name(ctx, args.author_actor_id)
    god_name = await _god_display_name(ctx)

    result = {
        "book_id": book_id,
        "name": name,
        "game_name": game_name,
        "renamed": renamed,
        "kind": args.kind.value,
    }
    try:
        path = await store.save(
            book_id=book_id,
            name=name,
            kind=args.kind,
            text=args.text,
            author_name=author_name,
            god_id=ctx.god.god_id,
            god_name=god_name,
            year=year,
            record_rate_limit=ctx.god.role != Role.human,
        )
    except (OSError, ValueError) as exc:
        logger.warning("could not save book %s (%s)", book_id, type(exc).__name__)
        return ToolResult(
            {
                **result,
                "file": None,
                "saved": False,
                "error": {
                    "code": HubErrorCode.INTERNAL.value,
                    "message": "book text could not be saved",
                },
            }
        )

    await _append_bible_index(ctx, year=year, name=name, kind=args.kind, god_name=god_name)

    return ToolResult({**result, "file": path.as_posix()})


async def read_book(ctx: ToolContext, raw_args: BaseModel) -> ToolResult:
    """Read one book by id or list authored books newest first."""
    args = cast(ReadBookArgs, raw_args)
    store = _get_store(ctx)
    if args.book_id is not None:
        book = await asyncio.to_thread(store.read, args.book_id)
        if book is None:
            raise HubError(HubErrorCode.NOT_FOUND, f"unknown book: {args.book_id}")
        return ToolResult(book)
    listing = await asyncio.to_thread(store.list, args.limit, args.offset)
    return ToolResult(listing)


def _get_store(ctx: ToolContext) -> BookStore:
    if ctx.container.contains("book_store"):
        return cast(BookStore, ctx.container.get("book_store"))
    for port in ("bible_store", "character_store"):
        if ctx.container.contains(port):
            store = BookStore(ctx.container.get(port).data_dir)
            ctx.container.set("book_store", store)
            return store
    raise HubError(HubErrorCode.INTERNAL, "book_store is not available")


async def _bridge(ctx: ToolContext, command: str, args: dict[str, Any]) -> dict[str, Any]:
    try:
        return await ctx.bridge.call(command, args)
    except HubError as error:
        if error.detail.get("bridge_code") == "UNKNOWN_COMMAND":
            raise HubError(
                HubErrorCode.INTERNAL,
                f"bridge command missing: {command}",
                {"bridge_code": "UNKNOWN_COMMAND", "command": command},
            ) from error
        raise


async def _current_year(ctx: ToolContext) -> int:
    try:
        year = (await _bridge(ctx, "aigod_world_time", {})).get("year")
    except HubError:
        return 0
    if isinstance(year, int) and not isinstance(year, bool) and year > 0:
        return year
    return 0


async def _author_display_name(ctx: ToolContext, actor_id: int) -> str:
    try:
        actor = await _bridge(ctx, "aigod_actor_get", {"actor_id": actor_id})
    except HubError:
        return f"actor {actor_id}"
    name = actor.get("name")
    if isinstance(name, str) and name.strip():
        return name.strip()
    return f"actor {actor_id}"


async def _god_display_name(ctx: ToolContext) -> str:
    if ctx.container.contains("character_store"):
        char_store = ctx.container.get("character_store")
        sheet = await asyncio.to_thread(char_store.get, ctx.god.god_id)
        if sheet is not None:
            return str(sheet.name)
    return ctx.god.god_id


async def _append_bible_index(
    ctx: ToolContext, *, year: int, name: str, kind: BookKind, god_name: str
) -> None:
    if not ctx.container.contains("bible_store"):
        return
    bible_store = ctx.container.get("bible_store")
    line = f'- Y{year}: Book "{name}" ({kind.value}) by {god_name}'
    try:
        await bible_store.append_line("history", line)
    except Exception:
        logger.warning("failed to append book index line to bible", exc_info=True)


def register(registry: ToolRegistry) -> None:
    """Register `write_book` and `read_book` (CONTRACTS.md section 8.2, lore row)."""
    registry.add(
        ToolSpec(
            name="write_book",
            group="lore",
            description=(
                "Write a short book through a living civilized unit (costs minor mana; "
                "one book per god per 10 in-game years). Stores the text and indexes it "
                "in the world bible."
            ),
            params=WriteBookArgs,
            roles=WRITE_ROLES,
            acting=True,
            price_key="write_book",
            handler=write_book,
        )
    )
    registry.add(
        ToolSpec(
            name="read_book",
            group="lore",
            description=(
                "Read an authored book by id, or list authored books newest first. "
                "Free and read-only."
            ),
            params=ReadBookArgs,
            roles=READ_ROLES,
            acting=False,
            price_key=None,
            handler=read_book,
        )
    )
