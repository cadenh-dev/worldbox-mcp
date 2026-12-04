"""Fake book commands match CONTRACTS.md section 2.8 on FakeWorld."""

from __future__ import annotations

from importlib import import_module
from pathlib import Path
from types import ModuleType

import pytest
from fakes.fake_world import FakeWorld

from aigod.contracts.bridge import BookNameResult, BooksPage, BookSummary
from aigod.contracts.errors import HubError, HubErrorCode

# Actor 1 is kingdom 1's king and actor 2 leads city 1, so both are living and civilized.
AUTHOR_ID = 2


def fixture_facts(world: FakeWorld) -> dict:
    """The world's `book_facts` override table, created on first use."""
    return world.ext.setdefault("book_facts", {})


async def _call(bridge, name: str, args: dict | None = None) -> dict:
    return await bridge.call(name, args or {})


async def _error(bridge, name: str, args: dict | None = None) -> HubError:
    with pytest.raises(HubError) as caught:
        await bridge.call(name, args or {})
    return caught.value


async def test_list_is_empty_and_paginated_in_a_fresh_world(bridge) -> None:
    page = BooksPage.model_validate(await _call(bridge, "aigod_books_list"))
    assert page.books == []
    assert page.has_more is False


async def test_create_returns_the_new_book_and_lists_it(bridge, fake_world: FakeWorld) -> None:
    created = BookNameResult.model_validate(
        await _call(bridge, "aigod_book_create", {"author_actor_id": AUTHOR_ID})
    )
    assert created.book_id == 1
    assert created.name

    page = BooksPage.model_validate(await _call(bridge, "aigod_books_list"))
    assert [book.id for book in page.books] == [1]
    book = page.books[0]
    assert book.name == created.name
    assert book.author_name == fake_world.actor(AUTHOR_ID).name
    assert book.type_id
    assert book.times_read == 0
    # The fixture actor has a language and no religion.
    assert book.language_name == "Common Tongue"
    assert page.books[0].religion_name is None


async def test_create_exposes_explicit_nulls(bridge) -> None:
    await _call(bridge, "aigod_book_create", {"author_actor_id": AUTHOR_ID})
    row = (await _call(bridge, "aigod_books_list"))["books"][0]
    assert "language_name" in row
    assert "religion_name" in row
    assert row["religion_name"] is None


async def test_list_pages_in_id_order(bridge, fake_world: FakeWorld) -> None:
    for _ in range(3):
        await _call(bridge, "aigod_book_create", {"author_actor_id": AUTHOR_ID})
    first = BooksPage.model_validate(await _call(bridge, "aigod_books_list", {"limit": 2.0}))
    second = BooksPage.model_validate(
        await _call(bridge, "aigod_books_list", {"limit": 2, "offset": 2})
    )
    assert [book.id for book in first.books] == [1, 2]
    assert first.has_more is True
    assert [book.id for book in second.books] == [3]
    assert second.has_more is False


async def test_set_renames_the_book(bridge) -> None:
    created = await _call(bridge, "aigod_book_create", {"author_actor_id": AUTHOR_ID})
    renamed = BookNameResult.model_validate(
        await _call(bridge, "aigod_book_set", {"book_id": created["book_id"], "name": "  Edda  "})
    )
    assert renamed.book_id == created["book_id"]
    assert renamed.name == "Edda"
    listed = BooksPage.model_validate(await _call(bridge, "aigod_books_list"))
    assert listed.books[0].name == "Edda"


@pytest.mark.parametrize(
    "name",
    ["", "   ", "x" * 41, "bad\nname", "bad\u0000name"],
)
async def test_set_rejects_a_bad_name(bridge, name: str) -> None:
    created = await _call(bridge, "aigod_book_create", {"author_actor_id": AUTHOR_ID})
    error = await _error(bridge, "aigod_book_set", {"book_id": created["book_id"], "name": name})
    assert error.detail["bridge_code"] == "BAD_ARGS"
    assert "1 to 40 characters" in error.message
    listed = BooksPage.model_validate(await _call(bridge, "aigod_books_list"))
    assert listed.books[0].name == created["name"]


async def test_set_accepts_forty_characters(bridge) -> None:
    created = await _call(bridge, "aigod_book_create", {"author_actor_id": AUTHOR_ID})
    longest = "x" * 40
    renamed = await _call(
        bridge, "aigod_book_set", {"book_id": created["book_id"], "name": longest}
    )
    assert renamed["name"] == longest


async def test_missing_book_is_not_found(bridge) -> None:
    error = await _error(bridge, "aigod_book_set", {"book_id": 99, "name": "Edda"})
    assert error.code == HubErrorCode.BAD_ARGS
    assert error.detail["bridge_code"] == "BAD_ARGS"
    assert error.message == "book 99 not found"


async def test_dead_or_unknown_author_is_not_found(bridge, fake_world: FakeWorld) -> None:
    fake_world.actor(AUTHOR_ID).alive = False
    dead = await _error(bridge, "aigod_book_create", {"author_actor_id": AUTHOR_ID})
    assert dead.detail["bridge_code"] == "BAD_ARGS"
    assert dead.message == f"actor {AUTHOR_ID} not found"

    unknown = await _error(bridge, "aigod_book_create", {"author_actor_id": 999})
    assert unknown.detail["bridge_code"] == "BAD_ARGS"
    assert unknown.message == "actor 999 not found"
    assert (await _call(bridge, "aigod_books_list"))["books"] == []


@pytest.mark.parametrize(
    ("condition", "message"),
    [
        ("no city", f"actor {AUTHOR_ID} is not civilized"),
        ("dead city", f"actor {AUTHOR_ID} is not civilized"),
        ("no language", f"actor {AUTHOR_ID} has no language"),
        ("no culture", f"actor {AUTHOR_ID} has no culture"),
        ("no slot", "city 1 has no free book slot"),
        ("no type", f"no book type is available for actor {AUTHOR_ID}"),
    ],
)
async def test_create_preconditions(
    bridge, fake_world: FakeWorld, condition: str, message: str
) -> None:
    author = fake_world.actor(AUTHOR_ID)
    facts = fixture_facts(fake_world)
    match condition:
        case "no city":
            author.city_id = None
        case "dead city":
            fake_world.city(author.city_id).alive = False
        case "no language":
            facts["language"] = {"absent": [AUTHOR_ID]}
        case "no culture":
            facts["culture"] = {"absent": [AUTHOR_ID]}
        case "no slot":
            facts["book_slots"] = {author.city_id: 0}
        case "no type":
            facts["no_book_type"] = True
    error = await _error(bridge, "aigod_book_create", {"author_actor_id": AUTHOR_ID})
    assert error.detail["bridge_code"] == "GAME_REJECTED"
    assert error.message == message
    assert (await _call(bridge, "aigod_books_list"))["books"] == []


async def test_create_refuses_a_full_city(bridge, fake_world: FakeWorld) -> None:
    facts = fixture_facts(fake_world)
    facts["book_slots"] = {1: 1}
    await _call(bridge, "aigod_book_create", {"author_actor_id": AUTHOR_ID})
    error = await _error(bridge, "aigod_book_create", {"author_actor_id": AUTHOR_ID})
    assert error.message == "city 1 has no free book slot"


async def test_create_accepts_an_author_with_a_religion(bridge, fake_world: FakeWorld) -> None:
    fixture_facts(fake_world)["religion"] = {"names": {AUTHOR_ID: "Sun Faith"}}
    await _call(bridge, "aigod_book_create", {"author_actor_id": AUTHOR_ID})
    row = (await _call(bridge, "aigod_books_list"))["books"][0]
    assert row["religion_name"] == "Sun Faith"


async def test_the_king_can_write_too(bridge, fake_world: FakeWorld) -> None:
    # A king has a city like any other unit, so a book type that accepts him is found.
    fake_world.kingdom(1).king_actor_id = 1
    created = await _call(bridge, "aigod_book_create", {"author_actor_id": 1})
    assert created["book_id"] == 1


async def test_a_kingdom_without_a_king_has_no_book_type(bridge, fake_world: FakeWorld) -> None:
    # Most book types need the kingdom's king; the fixture's author has no family.
    fake_world.kingdom(1).king_actor_id = None
    error = await _error(bridge, "aigod_book_create", {"author_actor_id": AUTHOR_ID})
    assert error.detail["bridge_code"] == "GAME_REJECTED"
    assert error.message == f"no book type is available for actor {AUTHOR_ID}"
    assert (await _call(bridge, "aigod_books_list"))["books"] == []


async def test_a_family_unlocks_the_family_story(bridge, fake_world: FakeWorld) -> None:
    fake_world.kingdom(1).king_actor_id = None
    fixture_facts(fake_world)["family_actors"] = [AUTHOR_ID]
    await _call(bridge, "aigod_book_create", {"author_actor_id": AUTHOR_ID})
    row = (await _call(bridge, "aigod_books_list"))["books"][0]
    assert row["type_id"] == "family_story"


async def test_commands_reject_a_missing_world(bridge, fake_world: FakeWorld) -> None:
    fake_world.world_loaded = False
    for name, args in (
        ("aigod_books_list", {}),
        ("aigod_book_create", {"author_actor_id": AUTHOR_ID}),
        ("aigod_book_set", {"book_id": 1, "name": "Edda"}),
    ):
        error = await _error(bridge, name, args)
        assert error.detail["bridge_code"] == "GAME_REJECTED", name
        assert error.message == "no world loaded"


async def test_a_missing_world_wins_over_a_bad_argument(bridge, fake_world: FakeWorld) -> None:
    # The C# commands call RequireWorld before they read arguments.
    fake_world.world_loaded = False
    for name, args in (
        ("aigod_books_list", {"limit": 0}),
        ("aigod_book_create", {"author_actor_id": 1.5}),
        ("aigod_book_create", {}),
        ("aigod_book_set", {"book_id": 1.5, "name": "Edda"}),
        ("aigod_book_set", {"book_id": 1, "name": ""}),
        ("aigod_book_set", {"book_id": 1}),
    ):
        error = await _error(bridge, name, args)
        assert error.detail["bridge_code"] == "GAME_REJECTED", (name, args)
        assert error.message == "no world loaded"


@pytest.mark.parametrize(
    ("name", "args", "message"),
    [
        ("aigod_book_create", {"author_actor_id": 1.5}, "author_actor_id: must be an integer"),
        ("aigod_book_create", {}, "author_actor_id: is required"),
        ("aigod_book_create", {"author_actor_id": "2"}, "author_actor_id: must be an integer"),
        ("aigod_books_list", {"limit": 0}, "limit: must be between 1 and 500"),
        ("aigod_books_list", {"offset": -1}, "offset: must be between 0 and 2147483647"),
        (
            "aigod_books_list",
            {"author_id": 2},
            "unknown argument(s) author_id; accepted: limit, offset",
        ),
        ("aigod_book_set", {"book_id": 1}, "name: is required"),
    ],
)
async def test_bad_arguments(bridge, name: str, args: dict, message: str) -> None:
    error = await _error(bridge, name, args)
    assert error.detail["bridge_code"] == "BAD_ARGS"
    assert error.message == message


async def test_fractional_ids_are_bad_args(bridge) -> None:
    error = await _error(bridge, "aigod_book_set", {"book_id": 1.5, "name": "Edda"})
    assert error.message == "book_id: must be an integer"


async def test_books_survive_a_save_and_restore(bridge, fake_world: FakeWorld) -> None:
    created = await _call(bridge, "aigod_book_create", {"author_actor_id": AUTHOR_ID})
    await _call(bridge, "aigod_book_set", {"book_id": created["book_id"], "name": "Kept"})
    await _call(bridge, "save_world", {"folder": "with-book"})

    await _call(bridge, "aigod_book_create", {"author_actor_id": AUTHOR_ID})
    await _call(bridge, "aigod_book_set", {"book_id": created["book_id"], "name": "Lost"})

    await _call(bridge, "load_world", {"path": "/saves/with-book"})
    await _call(bridge, "get_world_state")
    page = BooksPage.model_validate(await _call(bridge, "aigod_books_list"))
    assert [(book.id, book.name) for book in page.books] == [(1, "Kept")]


async def test_a_generated_world_drops_its_books(bridge) -> None:
    await _call(bridge, "aigod_book_create", {"author_actor_id": AUTHOR_ID})
    await _call(bridge, "generate_world", {"zone_x": 2, "zone_y": 2})
    page = BooksPage.model_validate(await _call(bridge, "aigod_books_list"))
    assert page.books == []


async def test_rows_match_the_summary_contract(bridge) -> None:
    await _call(bridge, "aigod_book_create", {"author_actor_id": AUTHOR_ID})
    row = (await _call(bridge, "aigod_books_list"))["books"][0]
    # The pydantic model forbids extra fields, so this also proves the key set.
    summary = BookSummary.model_validate(row)
    assert summary.id == 1
    assert summary.times_read == 0


# The live check: it must cover every command and ask the human about the shelf.


@pytest.fixture
def g09_books(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    return import_module("livecheck.checks.g09_books")


async def test_live_check_covers_every_command(
    bridge, fake_world: FakeWorld, g09_books: ModuleType
) -> None:
    asked: list[str] = []

    def ask(question: str) -> bool:
        asked.append(question)
        return True

    steps = await g09_books.run(bridge, ask)
    assert all(passed for _name, passed, _detail in steps), steps
    names = [name for name, _passed, _detail in steps]
    assert "aigod_books_list" in names
    assert "aigod_book_create" in names
    assert "aigod_book_set" in names
    assert any("shelf" in name for name in names)
    assert asked
    # The live check leaves one renamed book behind, which the list shows.
    page = BooksPage.model_validate(await _call(bridge, "aigod_books_list"))
    assert [book.name for book in page.books] == [g09_books.LIVE_NAME]


async def test_live_check_reports_the_blank_name_rejection(bridge, g09_books: ModuleType) -> None:
    steps = await g09_books.run(bridge, lambda _question: True)
    blank = next(step for step in steps if step[0] == "blank name is BAD_ARGS")
    assert blank[1] is True
    assert blank[2] == "BAD_ARGS"


async def test_live_check_fails_without_a_city_leader(
    bridge, fake_world: FakeWorld, g09_books: ModuleType
) -> None:
    for actor in fake_world.actors:
        actor.is_king = False
    for city in fake_world.cities:
        city.leader_actor_id = None
    steps = await g09_books.run(bridge, lambda _question: True)
    leader = next(step for step in steps if step[0] == "find an eligible author")
    assert leader[1] is False
    assert "no eligible author" in leader[2]


async def test_live_check_skips_a_leader_whose_city_is_full(
    bridge, fake_world: FakeWorld, g09_books: ModuleType
) -> None:
    fixture_facts(fake_world)["book_slots"] = {1: 0}
    steps = await g09_books.run(bridge, lambda _question: True)
    assert all(passed for _name, passed, _detail in steps), steps
    author = next(step for step in steps if step[0] == "find an eligible author")
    assert "skipped 1 leader(s)" in author[2]
    assert "city 1 has no free book slot" in author[2]
    page = BooksPage.model_validate(await _call(bridge, "aigod_books_list"))
    assert len(page.books) == 1
    assert page.books[0].author_name != fake_world.actor(AUTHOR_ID).name


async def test_live_check_skips_a_leader_with_no_book_type(
    bridge, fake_world: FakeWorld, g09_books: ModuleType
) -> None:
    # Only the first city's kingdom lost its king, so the second kingdom's leader can write.
    fake_world.kingdom(1).king_actor_id = None
    steps = await g09_books.run(bridge, lambda _question: True)
    author = next(step for step in steps if step[0] == "find an eligible author")
    assert author[1] is True
    assert "no book type is available" in author[2]


async def test_live_check_reports_no_eligible_author(
    bridge, fake_world: FakeWorld, g09_books: ModuleType
) -> None:
    fixture_facts(fake_world)["no_book_type"] = True
    steps = await g09_books.run(bridge, lambda _question: True)
    author = next(step for step in steps if step[0] == "find an eligible author")
    assert author[1] is False
    assert author[2].startswith("no eligible author among")
    assert "no book type is available" in author[2]
    assert (await _call(bridge, "aigod_books_list"))["books"] == []


async def test_live_check_asks_for_a_scratch_world_first(bridge, g09_books: ModuleType) -> None:
    asked: list[str] = []

    def ask(question: str) -> bool:
        asked.append(question)
        return False

    steps = await g09_books.run(bridge, ask)
    assert steps == [("scratch world", False, "the human declined; load a scratch world and rerun")]
    assert "scratch world" in asked[0]
    assert (await _call(bridge, "aigod_books_list"))["books"] == []


async def test_live_check_points_the_human_at_the_language_or_culture_shelf(
    bridge, g09_books: ModuleType
) -> None:
    asked: list[str] = []

    def ask(question: str) -> bool:
        asked.append(question)
        return True

    await g09_books.run(bridge, ask)
    shelf = [question for question in asked if "shelf" in question]
    assert shelf
    assert all("language" in question and "culture" in question for question in shelf)
    assert not any("kingdom's" in question for question in shelf)
