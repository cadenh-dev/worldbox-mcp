"""Live check for books: list, create one by a living city leader, rename it.

Run with `uv run aigod livecheck g09` while WorldBox is up with a loaded world that has at
least one living city leader. Use a scratch world: nothing in the bridge deletes a book, so
this check leaves one renamed book (and uses up one book slot of a city) behind. The first
question asks the human to confirm the world is a scratch world. The check:

1. lists books and validates every row of CONTRACTS.md 2.8;
2. walks living city leaders (unit ids from the chronicle first, then a bounded id scan) and
   creates a book with the first one the game accepts. A leader whose city has no free book
   slot, or for whom no book type is available, is skipped (up to a bound); the check fails
   with "no eligible author" when none is accepted;
3. confirms the list shows the title the command returned;
4. renames the book, confirms the new name in the list, and asks the human to check the
   book's tooltip on a shelf.

The game has no book-name window: books appear as tooltips on a city, kingdom, culture,
language or religion window's book shelf. The new book shows on the author's language and
culture windows at once; the city window's shelf refreshes later (CONTRACTS.md 2.8), and the
kingdom window has no shelf. The questions therefore point at the language or culture window.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Mapping
from typing import Any

WP_ID = "g09"
TITLE = "Books"

Step = tuple[str, bool, str]

# CONTRACTS.md 2.8: every key a book row carries, with language and religion nullable.
ROW_KEYS = (
    "id",
    "name",
    "type_id",
    "author_name",
    "language_name",
    "religion_name",
    "times_read",
)
LIST_LIMIT = 500
LIVE_NAME = "AiGod Test Book"
MISSING_BOOK_ID = 9_223_372_036_854_775_807
MAX_EVENT_PAGES = 10
# Actor ids start at 1 in a new world, so a leader of a young world is found quickly.
MAX_ACTOR_SCAN = 600
# How many city leaders to try before giving up: some cities are full or have no book type.
MAX_AUTHOR_TRIES = 20
# GAME_REJECTED reasons (CONTRACTS.md 2.8) that only mean "try another author".
RETRY_REASONS = ("no free book slot", "no book type is available")


def _code(error: Exception) -> str | None:
    detail = getattr(error, "detail", None)
    code = detail.get("bridge_code") if isinstance(detail, Mapping) else None
    if not isinstance(code, str):
        code = getattr(error, "code", None)
    return code if isinstance(code, str) else None


def _row_problem(row: Mapping[str, Any]) -> str | None:
    """One validation problem with a book row, or None."""
    missing = [key for key in ROW_KEYS if key not in row]
    if missing:
        return "missing " + ", ".join(missing)
    book_id = row["id"]
    if not isinstance(book_id, int) or isinstance(book_id, bool) or book_id < 0:
        return "id must be a non-negative integer"
    for key in ("name", "type_id", "author_name"):
        value = row[key]
        if not isinstance(value, str) or value == "":
            return f"{key} must be a non-empty string"
    for key in ("language_name", "religion_name"):
        value = row[key]
        if value is not None and (not isinstance(value, str) or value == ""):
            return f"{key} must be a string or null"
    times_read = row["times_read"]
    if not isinstance(times_read, int) or isinstance(times_read, bool) or times_read < 0:
        return "times_read must be a non-negative integer"
    return None


async def _list_books(bridge: Any) -> tuple[list[Mapping[str, Any]], str | None]:
    """Every book, walking pages on `has_more`. Returns the rows and a problem, if any."""
    books: list[Mapping[str, Any]] = []
    while True:
        page = await bridge.call("aigod_books_list", {"limit": LIST_LIMIT, "offset": len(books)})
        if not isinstance(page, Mapping) or not isinstance(page.get("books"), list):
            return books, "aigod_books_list returned no books array"
        for row in page["books"]:
            if not isinstance(row, Mapping):
                return books, "a book row is not an object"
            if problem := _row_problem(row):
                return books, problem
            books.append(row)
        if page.get("has_more") is False:
            return books, None
        if not page["books"]:
            return books, "aigod_books_list returned an empty page with has_more=true"


async def _recent_unit_ids(bridge: Any) -> list[int]:
    """Unit ids from the chronicle feed, newest event last."""
    ids: list[int] = []
    cursor = 0
    try:
        for _ in range(MAX_EVENT_PAGES):
            feed = await bridge.call("aigod_events_since", {"cursor": cursor, "limit": 1000})
            events = feed.get("events", [])
            ids.extend(
                event["unit_id"]
                for event in events
                if isinstance(event, Mapping)
                and isinstance(event.get("unit_id"), int)
                and event["unit_id"] >= 0
            )
            next_cursor = feed.get("next_cursor")
            if not events or not isinstance(next_cursor, int) or next_cursor <= cursor:
                break
            cursor = next_cursor
    except Exception:  # noqa: BLE001 - the chronicle plugin is optional
        pass
    return ids


async def _leader_ids_from_cities(bridge: Any) -> list[int]:
    """Leader ids from `aigod_meta_get` of each city (first page only)."""
    ids: list[int] = []
    try:
        page = await bridge.call("aigod_meta_list", {"type": "city", "limit": 50})
    except Exception:  # noqa: BLE001 - fall back to the id scan
        return ids
    items = page.get("items") if isinstance(page, Mapping) else None
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, Mapping) or not isinstance(item.get("id"), int):
            continue
        try:
            meta = await bridge.call("aigod_meta_get", {"type": "city", "id": item["id"]})
        except Exception:  # noqa: BLE001 - try the next city
            continue
        extra = meta.get("extra") if isinstance(meta, Mapping) else None
        leader = extra.get("leader_id") if isinstance(extra, Mapping) else None
        if isinstance(leader, int):
            ids.append(leader)
    return ids


async def _city_leaders(bridge: Any) -> AsyncIterator[tuple[int, str, int]]:
    """Living city leaders one at a time: id, name and the city each leads.

    Chronicle ids come first because they are the units that just acted. The scan is lazy,
    so a world whose first leader can write costs no more calls than finding that leader.
    """
    candidates = await _recent_unit_ids(bridge)
    # City leaders named by the cities themselves: an old world's unit ids are far above
    # MAX_ACTOR_SCAN, so the id scan alone finds nobody there.
    candidates += await _leader_ids_from_cities(bridge)
    seen: set[int] = set()
    for actor_id in [*dict.fromkeys(candidates), *range(1, MAX_ACTOR_SCAN + 1)]:
        if actor_id in seen:
            continue
        seen.add(actor_id)
        try:
            detail = await bridge.call("aigod_actor_get", {"actor_id": actor_id})
        except Exception:  # noqa: BLE001 - a not-found id is expected while scanning
            continue
        if not isinstance(detail, Mapping) or detail.get("alive") is not True:
            continue
        city_id = detail.get("city_id")
        if detail.get("is_city_leader") is True and isinstance(city_id, int):
            yield int(detail["id"]), str(detail.get("name") or detail["id"]), city_id


async def _create_with_a_leader(bridge: Any, steps: list[Step]) -> tuple[Any, int, str, int] | None:
    """The first accepted `aigod_book_create`: result, author id, name and city.

    A refusal that only means "another author may work" moves on to the next leader, up to
    MAX_AUTHOR_TRIES. Any other error ends the check at once.
    """
    tried = 0
    skipped: list[str] = []
    async for actor_id, name, city_id in _city_leaders(bridge):
        tried += 1
        try:
            created = await bridge.call("aigod_book_create", {"author_actor_id": actor_id})
        except Exception as error:  # noqa: BLE001
            message = str(getattr(error, "message", error))
            if _code(error) == "GAME_REJECTED" and any(r in message for r in RETRY_REASONS):
                skipped.append(f"actor {actor_id}: {message}")
                if tried < MAX_AUTHOR_TRIES:
                    continue
                break
            steps.append(("aigod_book_create", False, f"actor {actor_id}: {message}"))
            return None
        detail = _tried_detail(actor_id, name, city_id, skipped)
        steps.append(("find an eligible author", True, detail))
        return created, actor_id, name, city_id
    if tried == 0:
        detail = f"no eligible author: no living city leader in the first {MAX_ACTOR_SCAN} units"
    else:
        detail = f"no eligible author among {tried} city leader(s): " + "; ".join(skipped)
    steps.append(("find an eligible author", False, detail))
    return None


def _tried_detail(actor_id: int, name: str, city_id: int, skipped: list[str]) -> str:
    detail = f"actor {actor_id} '{name}', city {city_id}"
    if skipped:
        detail += f" (skipped {len(skipped)} leader(s): {'; '.join(skipped)})"
    return detail


async def _create_book(bridge: Any, ask: Callable[[str], bool], steps: list[Step]) -> int | None:
    """Create a book with a living leader. Returns the book id, or None on a failure."""
    accepted = await _create_with_a_leader(bridge, steps)
    if accepted is None:
        return None
    created, actor_id, name, city_id = accepted

    book_id = created.get("book_id") if isinstance(created, Mapping) else None
    title = created.get("name") if isinstance(created, Mapping) else None
    if not isinstance(book_id, int) or isinstance(book_id, bool):
        steps.append(("aigod_book_create", False, f"missing book_id in {created!r}"))
        return None
    if not isinstance(title, str) or title == "":
        steps.append(("aigod_book_create", False, f"missing name in {created!r}"))
        return book_id
    steps.append(("aigod_book_create", True, f"book {book_id} '{title}' by {name}"))

    books, problem = await _list_books(bridge)
    found = next((row for row in books if row.get("id") == book_id), None)
    if problem is not None:
        steps.append(("aigod_books_list shows the new book", False, problem))
    elif found is None:
        steps.append(
            ("aigod_books_list shows the new book", False, f"book {book_id} is not listed")
        )
    elif found.get("name") != title:
        steps.append(
            (
                "aigod_books_list shows the new book",
                False,
                f"listed title {found.get('name')!r}, created title {title!r}",
            )
        )
    elif found.get("author_name") != name:
        steps.append(
            (
                "aigod_books_list shows the new book",
                False,
                f"listed author {found.get('author_name')!r}, expected {name!r}",
            )
        )
    else:
        steps.append(("aigod_books_list shows the new book", True, f"{len(books)} book(s) listed"))

    steps.append(
        (
            "book shelf shows the new book",
            ask(
                f"Open the language window or the culture window of {name} (city {city_id}) "
                f"and hover its book shelf: is the new book '{title}' there? "
                "(The city window's shelf refreshes later; the kingdom window has no shelf.)"
            ),
            f"expected the new book on the shelf of {name}'s language or culture",
        )
    )
    return book_id


async def _rename_book(
    bridge: Any, book_id: int, ask: Callable[[str], bool], steps: list[Step]
) -> None:
    try:
        renamed = await bridge.call(
            "aigod_book_set", {"book_id": book_id, "name": f"  {LIVE_NAME}  "}
        )
    except Exception as error:  # noqa: BLE001
        steps.append(("aigod_book_set", False, str(error)))
        return
    name = renamed.get("name") if isinstance(renamed, Mapping) else None
    steps.append(
        (
            "aigod_book_set",
            name == LIVE_NAME,
            f"name is now {name!r} (sent '  {LIVE_NAME}  ')",
        )
    )

    books, problem = await _list_books(bridge)
    listed = next((row for row in books if row.get("id") == book_id), None)
    if problem is not None:
        steps.append(("aigod_books_list shows the new name", False, problem))
    elif listed is None or listed.get("name") != LIVE_NAME:
        steps.append(
            (
                "aigod_books_list shows the new name",
                False,
                f"listed title {None if listed is None else listed.get('name')!r}",
            )
        )
    else:
        steps.append(("aigod_books_list shows the new name", True, LIVE_NAME))

    try:
        await bridge.call("aigod_book_set", {"book_id": book_id, "name": " "})
    except Exception as error:  # noqa: BLE001
        code = _code(error)
        steps.append(("blank name is BAD_ARGS", code == "BAD_ARGS", code or str(error)))
    else:
        steps.append(("blank name is BAD_ARGS", False, "expected a rejection"))

    steps.append(
        (
            "book shelf shows the new name",
            ask(
                f"Hover the same book (book {book_id}) on the language or culture window's "
                f"shelf: is the title now '{LIVE_NAME}'?"
            ),
            f"expected the title '{LIVE_NAME}'",
        )
    )


async def _unknown_book(bridge: Any, steps: list[Step]) -> None:
    """An id that is not a book is BAD_ARGS with the contract message."""
    try:
        await bridge.call("aigod_book_set", {"book_id": MISSING_BOOK_ID, "name": LIVE_NAME})
    except Exception as error:  # noqa: BLE001
        code = _code(error)
        message = getattr(error, "message", str(error))
        steps.append(
            (
                "missing book is not found",
                code == "BAD_ARGS" and message == f"book {MISSING_BOOK_ID} not found",
                message,
            )
        )
    else:
        steps.append(("missing book is not found", False, "expected a rejection"))


async def run(bridge: Any, ask: Callable[[str], bool]) -> list[Step]:
    """List books, create one with a living leader, rename it, and ask the human."""
    steps: list[Step] = []
    if not ask(
        "Use a scratch world: this check adds a book that nothing can delete and uses up a "
        "city's book slot. Is the world loaded in the game a scratch world?"
    ):
        return [("scratch world", False, "the human declined; load a scratch world and rerun")]
    steps.append(("scratch world", True, "the human confirmed a scratch world"))
    try:
        ping = await bridge.call("aigod_ping", {})
    except Exception as error:  # noqa: BLE001
        return [("aigod_ping", False, str(error))]
    if not isinstance(ping, Mapping) or ping.get("world_loaded") is not True:
        if not ask("Load or generate a world with at least one city. Is it loaded now?"):
            return [("world loaded", False, "world_loaded is false")]
        try:
            ping = await bridge.call("aigod_ping", {})
        except Exception as error:  # noqa: BLE001
            return [("aigod_ping", False, str(error))]
        if not isinstance(ping, Mapping) or ping.get("world_loaded") is not True:
            return [("world loaded", False, "world_loaded is false")]
    steps.append(("world loaded", True, "world_loaded=true"))

    try:
        books, problem = await _list_books(bridge)
    except Exception as error:  # noqa: BLE001
        steps.append(("aigod_books_list", False, str(error)))
        return steps
    steps.append(("aigod_books_list", problem is None, problem or f"{len(books)} book(s)"))
    if problem is not None:
        return steps

    book_id = await _create_book(bridge, ask, steps)
    if book_id is not None:
        await _rename_book(bridge, book_id, ask, steps)

    await _unknown_book(bridge, steps)
    return steps
