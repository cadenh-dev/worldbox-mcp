"""Book commands from CONTRACTS.md section 2.8.

Books live in `world.ext["books"]["books"]`, the handler module's own key. That key is
saved world data: a save carries it and a load puts it back, exactly as the game saves
`SavedMap.books` (`World.world.books.save()`). Each record is a plain dict so a test can
write one directly; its fields mirror `BookData` (`id`, `name`, `book_type`, `author_id`,
`author_name`, `author_city_id`, `language_name`, `religion_name`, `times_read`).

The fake follows WorldBox 0.51.2's `BookManager` and `Book`:

- Every command checks the world first (`RequireWorld`) and the arguments second, as the C#
  commands do: no world plus a bad argument is "no world loaded".
- `aigod_book_create` is `BookManager.generateNewBook(actor)`, the call the city window's
  "write a book" test button makes (`CityWindow.clickTestNewBook`). It fails when the
  author has no city, no language or no culture; when no building of the city has a free
  book slot (`City.getBuildingWithBookSlot`); and when no book type accepts the author
  (`BookManager.getPossibleBookType`). The game names the book from the type's name
  template; the fake has no name generator, so it writes `<type> of <author>`.
- `aigod_book_set` copies `WindowMetaGeneric.onNameChange`: mark the name as custom, then
  `setName`. The name is the CONTRACTS 2.3 rule: 1 to 40 characters after trimming, no
  control characters.
- `aigod_books_list` orders by book id.

Book types are the twelve ids in `BookTypeLibrary.init`. The fake cannot model every
per-unit requirement check (weapon, subspecies, clan), so it models the two the fixture can
express. Most types need the author's kingdom to have a living king (the game also needs
that king to have a clan, which the fake treats as given) and the author's city to have a
leader; the family stories need a family. An author whose kingdom has no king is therefore
rejected with "no book type is available". Live check l01 must handle that rejection: try
another author or report that none can write.
`world.ext["book_facts"]["no_book_type"] = True` stands for "no type accepts this author";
`world.ext["book_facts"]["book_type"]` forces one type id;
`world.ext["book_facts"]["family_actors"]` lists the actor ids that have a family.
"""

from __future__ import annotations

import unicodedata
from typing import Any

from fakes.fake_bridge import FakeBridgeError, require_world
from fakes.fake_world import FakeWorld

EXT_KEY = "books"
LONG_MAX = 9223372036854775807
INT_MAX = 2147483647
PAGE_LIMIT = 500

NAME_MIN = 1
NAME_MAX = 40

# A city with a library has 5 book slots and one with a hall has 3 (BuildingLibrary).
DEFAULT_BOOK_SLOTS = 5

NAME_RULE = (
    f"must be {NAME_MIN} to {NAME_MAX} characters after trimming and contain no control characters"
)

# Book type ids from BookTypeLibrary.init on WorldBox 0.51.2, in library order, with the
# requirement the fake can check. Most types need the kingdom's king (who must have a clan
# in the game) and a city leader; the family stories need a family.
_MOST = ("kingdom_king", "city_leader")
BOOK_TYPES: list[dict[str, Any]] = [
    {"id": "family_story", "needs": ("family",)},
    {"id": "love_story", "needs": _MOST},
    {"id": "friendship_story", "needs": _MOST},
    {"id": "bad_story_about_king", "needs": ("king_not_self", "city_leader")},
    {"id": "fable", "needs": _MOST},
    {"id": "warfare_manual", "needs": _MOST},
    {"id": "economy_manual", "needs": _MOST},
    {"id": "stewardship_manual", "needs": _MOST},
    {"id": "diplomacy_manual", "needs": _MOST},
    {"id": "mathbook", "needs": _MOST},
    {"id": "biology_book", "needs": _MOST},
    {"id": "history_book", "needs": _MOST},
]

# The language and culture every fixture actor belongs to. A test overrides them through
# `world.ext["book_facts"]`.
DEFAULT_LANGUAGE = "Common Tongue"
DEFAULT_CULTURE = "Old Ways"

_BOOK_FIELDS = (
    "id",
    "name",
    "type_id",
    "author_name",
    "language_name",
    "religion_name",
    "times_read",
)


def aigod_books_list(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """One page of books, oldest id first."""
    _reject_unknown(args, {"limit", "offset"})
    require_world(world)
    limit = _arg_int(args, "limit", 1, PAGE_LIMIT, default=50)
    offset = _arg_int(args, "offset", 0, INT_MAX, default=0)
    books = sorted(_books(world), key=lambda book: book["id"])
    page = books[offset : offset + limit]
    return {"books": [_row(book) for book in page], "has_more": offset + limit < len(books)}


def aigod_book_create(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """A living, civilized author writes a book. The game picks the type and the title."""
    _reject_unknown(args, {"author_actor_id"})
    require_world(world)
    author_id = _arg_int(args, "author_actor_id", 0, LONG_MAX)
    if author_id is None:
        raise FakeBridgeError("BAD_ARGS", "author_actor_id: is required")
    actor = world.actor(author_id)
    if actor is None or not actor.alive:
        raise FakeBridgeError("BAD_ARGS", f"actor {author_id} not found")
    _reject(_author_problem(world, actor))
    book_type = _possible_book_type(world, actor)
    _reject(None if book_type is not None else f"no book type is available for actor {actor.id}")
    assert book_type is not None

    books = _books(world)
    book = {
        "id": max((item["id"] for item in books), default=0) + 1,
        "name": f"{book_type} of {actor.name}",
        "type_id": book_type,
        "author_id": actor.id,
        "author_name": actor.name,
        "author_city_id": actor.city_id,
        "language_name": _meta_name(world, "language", actor.id),
        "religion_name": _meta_name(world, "religion", actor.id),
        "times_read": 0,
    }
    books.append(book)
    world.touch()
    return {"book_id": book["id"], "name": book["name"]}


def aigod_book_set(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Rename one book the way the game's meta windows rename an object."""
    _reject_unknown(args, {"book_id", "name"})
    require_world(world)
    book_id = _arg_int(args, "book_id", 0, LONG_MAX)
    if book_id is None:
        raise FakeBridgeError("BAD_ARGS", "book_id: is required")
    if args.get("name") is None:
        raise FakeBridgeError("BAD_ARGS", "name: is required")
    name = _name(args["name"])
    book = next((item for item in _books(world) if item["id"] == book_id), None)
    if book is None:
        raise FakeBridgeError("BAD_ARGS", f"book {book_id} not found")
    book["name"] = name
    world.touch()
    return {"book_id": book["id"], "name": book["name"]}


# State.


def _store(world: FakeWorld) -> dict[str, Any]:
    """The handler's saved state. Only this key survives a save and load."""
    world.saved_ext_keys.add(EXT_KEY)
    state = world.ext.get(EXT_KEY)
    if not isinstance(state, dict):
        state = {}
        world.ext[EXT_KEY] = state
    if not isinstance(state.get("books"), list):
        state["books"] = []
    return state


def _books(world: FakeWorld) -> list[dict[str, Any]]:
    return _store(world)["books"]


def _facts(world: FakeWorld) -> dict[str, Any]:
    """Test overrides: `world.ext["book_facts"]`, which is not saved world data."""
    facts = world.ext.get("book_facts")
    return facts if isinstance(facts, dict) else {}


# Author checks.


def _author_problem(world: FakeWorld, actor: Any) -> str | None:
    """The reason `generateNewBook` would refuse this author, in the order the game fails."""
    city = world.city(actor.city_id) if actor.city_id is not None else None
    if city is None or not city.alive:
        return f"actor {actor.id} is not civilized"
    if _meta_name(world, "language", actor.id) is None:
        return f"actor {actor.id} has no language"
    if _meta_name(world, "culture", actor.id) is None:
        return f"actor {actor.id} has no culture"
    if not _has_free_book_slot(world, city.id):
        return f"city {city.id} has no free book slot"
    return None


def _has_free_book_slot(world: FakeWorld, city_id: int) -> bool:
    """`City.getBuildingWithBookSlot`: a building of the city still has a free slot."""
    written = len([book for book in _books(world) if book.get("author_city_id") == city_id])
    return written < _book_slots(world, city_id)


def _book_slots(world: FakeWorld, city_id: int) -> int:
    """Book slots of a city. Default: one library, 5 slots. A test may set `book_slots`."""
    per_city = _facts(world).get("book_slots")
    if isinstance(per_city, dict):
        key = city_id if city_id in per_city else str(city_id)
        value = per_city.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            return value
    return DEFAULT_BOOK_SLOTS


def _possible_book_type(world: FakeWorld, actor: Any) -> str | None:
    """The book type the game would pick, or None when no type accepts this author."""
    facts = _facts(world)
    if facts.get("no_book_type") is True:
        return None
    forced = facts.get("book_type")
    if isinstance(forced, str) and forced:
        return forced
    for book_type in BOOK_TYPES:
        if all(_meets(world, actor, need) for need in book_type["needs"]):
            return book_type["id"]
    return None


def _meets(world: FakeWorld, actor: Any, need: str) -> bool:
    """One requirement a book type's `requirement_check` reads."""
    if need == "city_leader":
        city = world.city(actor.city_id) if actor.city_id is not None else None
        if city is None or city.leader_actor_id is None:
            return False
        leaderless = _facts(world).get("leaderless_cities")
        return not (isinstance(leaderless, list | tuple | set) and city.id in leaderless)
    if need == "kingdom_king":
        kingdom = world.kingdom(actor.kingdom_id) if actor.kingdom_id is not None else None
        if kingdom is None or kingdom.king_actor_id is None:
            return False
        king = world.actor(kingdom.king_actor_id)
        return king is not None and king.alive
    if need == "family":
        families = _facts(world).get("family_actors")
        return isinstance(families, list | tuple | set) and actor.id in families
    if need == "king_not_self":
        kingdom = world.kingdom(actor.kingdom_id) if actor.kingdom_id is not None else None
        if kingdom is None or actor.is_king or kingdom.king_actor_id is None:
            return False
        king = world.actor(kingdom.king_actor_id)
        return king is not None and king.alive
    return True


def _meta_name(world: FakeWorld, meta_type: str, actor_id: int) -> str | None:
    """The language, culture or religion name of an actor, or None when it has none.

    Fixture actors have a language and a culture and no religion. A test overrides that per
    actor with `world.ext["book_facts"]`, for example `{"language": {"absent": [3]}}` or
    `{"religion": {"names": {4: "Sun Faith"}}}`.
    """
    override = _facts(world).get(meta_type)
    if isinstance(override, dict):
        absent = override.get("absent")
        if isinstance(absent, list | tuple | set) and actor_id in absent:
            return None
        names = override.get("names")
        if isinstance(names, dict):
            key = actor_id if actor_id in names else str(actor_id)
            if key in names:
                value = names[key]
                return value.strip() if isinstance(value, str) and value.strip() else None
    if meta_type == "language":
        return DEFAULT_LANGUAGE
    if meta_type == "culture":
        return DEFAULT_CULTURE
    return None


# Rows and arguments.


def _row(book: dict[str, Any]) -> dict[str, Any]:
    """One `aigod_books_list` row: every CONTRACTS 2.8 key, with an explicit null."""
    row = {
        "id": book["id"],
        "name": _text(book.get("name")) or str(book["id"]),
        "type_id": _text(book.get("type_id")) or "unknown",
        "author_name": _text(book.get("author_name")) or "unknown",
        "language_name": _text(book.get("language_name")),
        "religion_name": _text(book.get("religion_name")),
        "times_read": max(0, int(book.get("times_read", 0))),
    }
    missing = set(_BOOK_FIELDS) - set(row)
    if missing:
        raise FakeBridgeError("GAME_CRASH", f"book row missing {sorted(missing)}")
    return row


def _text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text or None


def _name(value: object) -> str:
    """The trimmed book title, or BAD_ARGS with the CONTRACTS 2.3 rule."""
    if not isinstance(value, str):
        raise FakeBridgeError("BAD_ARGS", "name: must be a string")
    if any(unicodedata.category(char) == "Cc" for char in value):
        raise FakeBridgeError("BAD_ARGS", "name: " + NAME_RULE)
    trimmed = value.strip()
    if not NAME_MIN <= len(trimmed) <= NAME_MAX:
        raise FakeBridgeError("BAD_ARGS", "name: " + NAME_RULE)
    return trimmed


def _reject(problem: str | None) -> None:
    if problem is not None:
        raise FakeBridgeError("GAME_REJECTED", problem)


def _reject_unknown(args: dict[str, Any], allowed: set[str]) -> None:
    unknown = sorted(name for name in args if name not in allowed)
    if unknown:
        known = ", ".join(sorted(allowed)) or "(none)"
        raise FakeBridgeError(
            "BAD_ARGS", f"unknown argument(s) {', '.join(unknown)}; accepted: {known}"
        )


def _arg_int(
    args: dict[str, Any], name: str, minimum: int, maximum: int, default: int | None = None
) -> int | None:
    """An integer argument, or `default` when absent. Integral floats count (CONTRACTS 1)."""
    value = args.get(name)
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise FakeBridgeError("BAD_ARGS", f"{name}: must be an integer")
    if isinstance(value, float):
        if not value.is_integer():
            raise FakeBridgeError("BAD_ARGS", f"{name}: must be an integer")
        value = int(value)
    if value < minimum or value > maximum:
        raise FakeBridgeError("BAD_ARGS", f"{name}: must be between {minimum} and {maximum}")
    return int(value)


HANDLERS = {
    "aigod_books_list": aigod_books_list,
    "aigod_book_create": aigod_book_create,
    "aigod_book_set": aigod_book_set,
}

_LONG = {"type": "integer", "minimum": 0, "maximum": LONG_MAX}
_LIMIT = {"type": "integer", "minimum": 1, "maximum": PAGE_LIMIT}
_OFFSET = {"type": "integer", "minimum": 0, "maximum": INT_MAX}

SCHEMAS: dict[str, dict[str, Any]] = {
    "aigod_books_list": {
        "type": "object",
        "properties": {"limit": _LIMIT, "offset": _OFFSET},
        "additionalProperties": False,
    },
    "aigod_book_create": {
        "type": "object",
        "properties": {"author_actor_id": _LONG},
        "required": ["author_actor_id"],
        "additionalProperties": False,
    },
    "aigod_book_set": {
        "type": "object",
        "properties": {
            "book_id": _LONG,
            "name": {"type": "string", "minLength": NAME_MIN, "maxLength": NAME_MAX},
        },
        "required": ["book_id", "name"],
        "additionalProperties": False,
    },
}

COMMANDS: dict[str, dict[str, Any]] = {
    "aigod_books_list": {"category": "read", "requires_main_thread": True},
    "aigod_book_create": {"category": "action", "requires_main_thread": True},
    "aigod_book_set": {"category": "action", "requires_main_thread": True},
}
