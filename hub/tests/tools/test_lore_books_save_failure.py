"""A game book still costs mana when saving the local text fails."""

import pytest
from test_act_money_paths import call, rows
from test_act_money_paths import money_hub as money_hub

from aigod.lore.books.store import BookStore


@pytest.mark.parametrize(
    "failure",
    [
        PermissionError("cannot save book text"),
        UnicodeEncodeError("utf-8", "\ud800", 0, 1, "surrogates not allowed"),
    ],
    ids=["permission", "encoding"],
)
async def test_book_save_permission_error_keeps_charge_and_skips_bible(
    money_hub, bridge, fake_world, caplog, failure
) -> None:
    bible = money_hub.get("bible_store")
    history_before = bible.read_section("history")

    class FailingStore(BookStore):
        async def save(self, *, book_id, **kwargs):
            listing = await bridge.call("aigod_books_list", {})
            assert any(book["id"] == book_id for book in listing["books"])
            raise failure

    money_hub.set("book_store", FailingStore(bible.data_dir))
    actor = next(actor for actor in fake_world.actors if actor.alive and actor.city_id is not None)
    result = await call(
        money_hub,
        "write_book",
        {"author_actor_id": actor.id, "title": "A book in the game", "text": "A" * 220},
    )

    assert result["name"] == "A book in the game"
    assert result["file"] is None and result["saved"] is False
    assert result["error"] == {"code": "INTERNAL", "message": "book text could not be saved"}
    assert bible.read_section("history") == history_before
    ledger = money_hub.get("mana_ledger")
    assert await ledger.balance("ignis") == 95
    assert ledger.open_reservations() == 0
    (decision,) = rows(money_hub, "decisions.jsonl")
    assert decision["ok"] and decision["cost"] == 5
    assert "could not save book" in caplog.text
