"""Tests for l01-books-authoring (`BookStore`, `write_book`, `read_book`)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
from fakes.client import FakeBridgeClient
from fakes.fake_world import FakeWorld
from pydantic import ValidationError

from aigod.contracts.common import Emotion, Role
from aigod.contracts.config import HubConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.logs import Via
from aigod.contracts.studio import CharacterSheet, CreatedWith, Voice
from aigod.core.app import build_app
from aigod.core.testing import write_test_importance
from aigod.gods.permissions import can_use
from aigod.lore.books import store
from aigod.lore.books.store import (
    BookKind,
    clean_book_text,
    clean_book_title,
)
from aigod.mcp_server.pipeline import ToolPipeline
from aigod.tools import load_all
from aigod.tools.lore_books import ReadBookArgs, WriteBookArgs

GOD_TOKEN = "test-god-token"
NARRATOR_TOKEN = "test-narrator-token"
OBSERVER_TOKEN = "test-observer-token"
DIRECTOR_TOKEN = "test-director-token"
HUMAN_TOKEN = "test-human-token"
BRIDGE_TOKEN = "test-bridge-token"

VALID_TEXT = "A" * 220


def _is_file(path: str | Path) -> bool:
    return os.path.isfile(path)


def _read_text(path: str | Path) -> str:
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def _civilized_actor_id(world: FakeWorld) -> int:
    for actor in world.actors:
        if actor.alive and actor.city_id is not None:
            return actor.id
    raise AssertionError("expected at least one living civilized actor in fixture world")


def _uncivilized_actor_id(world: FakeWorld) -> int:
    for actor in world.actors:
        if actor.alive and actor.city_id is None:
            return actor.id
    actor = next(a for a in world.actors if a.alive)
    actor.city_id = None
    return actor.id


def _build_hub(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bridge: FakeBridgeClient,
    *,
    with_bible: bool = True,
    episode_slug: str = "l01-books-test",
) -> Any:
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "gods.toml").write_text(
        "\n".join(
            [
                "[[god]]",
                'id = "zeus"',
                'role = "god"',
                'token_env = "L01_GOD_TOKEN"',
                'persona = "Storm king"',
                "mana = { max = 100, start = 50, regen_per_year = 0 }",
                "",
                "[[god]]",
                'id = "chronicler"',
                'role = "narrator"',
                'token_env = "L01_NARRATOR_TOKEN"',
                'persona = "Voice of history"',
                "",
                "[[god]]",
                'id = "watcher"',
                'role = "observer"',
                'token_env = "L01_OBSERVER_TOKEN"',
                'persona = "Silent watcher"',
                "",
                "[[god]]",
                'id = "cam"',
                'role = "director"',
                'token_env = "L01_DIRECTOR_TOKEN"',
                'persona = "Camera director"',
                "",
            ]
        ),
        encoding="utf-8",
    )
    (cfg_dir / "balance.toml").write_text(
        "\n".join(
            [
                "[tiers]",
                "free = 0",
                "minor = 5",
                "moderate = 20",
                "major = 50",
                "cataclysm = 120",
                "",
                "[power_tiers]",
                '"bless*" = "minor"',
                "",
                "[tool_tiers]",
                'write_book = "minor"',
                "",
                "[modifiers]",
                "radius_cost_per_unit = 2",
                "pulses_cost_per_10 = 1",
                "patron_discount = 0.5",
                "rival_patron_multiplier = 2.0",
                "",
                "[cooldowns_s]",
                "cataclysm = 120",
                "major = 30",
                "",
                "[destructive]",
                'powers = ["tsar_bomba"]',
                "",
            ]
        ),
        encoding="utf-8",
    )
    write_test_importance(cfg_dir)

    monkeypatch.setenv("AIGOD_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("L01_GOD_TOKEN", GOD_TOKEN)
    monkeypatch.setenv("L01_NARRATOR_TOKEN", NARRATOR_TOKEN)
    monkeypatch.setenv("L01_OBSERVER_TOKEN", OBSERVER_TOKEN)
    monkeypatch.setenv("L01_DIRECTOR_TOKEN", DIRECTOR_TOKEN)
    monkeypatch.setenv("AIGOD_DASHBOARD_TOKEN", HUMAN_TOKEN)
    monkeypatch.setenv("L01_BRIDGE_TOKEN", BRIDGE_TOKEN)

    config = HubConfig.model_validate(
        {
            "hub": {
                "host": "127.0.0.1",
                "port": 8730,
                "episodes_dir": str(tmp_path / "episodes"),
                "data_dir": str(tmp_path / "data"),
            },
            "bridge": {"url": "http://127.0.0.1:8723", "token_env": "L01_BRIDGE_TOKEN"},
            "game": {"dir": str(tmp_path / "game"), "stats_db": str(tmp_path / "stats.s3db")},
            "events": {"poll_interval_s": 1.0},
            "snapshots": {"every_years": 25, "keep": 12, "pre_destructive": True},
            "obs": {"enabled": False, "url": "ws://127.0.0.1:4455", "password_env": "OBS_PASSWORD"},
            "tts": {"engine": "kokoro", "live_playback": False},
            "images": {"backend": "local_file"},
        }
    )
    app = build_app(config, episode_slug=episode_slug, config_dir=cfg_dir)
    app.container.set("bridge_port", bridge)
    if not with_bible and app.container.contains("bible_store"):
        app.container._ports.pop("bible_store", None)  # type: ignore[attr-defined]
    return app


class _RecordingBridge:
    """Wrap FakeBridgeClient to record calls and optionally fail one command."""

    def __init__(self, inner: FakeBridgeClient, *, fail_command: str | None = None) -> None:
        self._inner = inner
        self._fail_command = fail_command
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call(self, command: str, args: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((command, dict(args)))
        if self._fail_command == command:
            raise HubError(HubErrorCode.GAME_REJECTED, f"{command} rejected by test")
        return await self._inner.call(command, args)


# --- Validation -----------------------------------------------------------------------------


def test_title_validation_rules() -> None:
    assert clean_book_title("  The First Age  ") == "The First Age"
    assert clean_book_title("A" * 40) == "A" * 40

    with pytest.raises(ValueError):
        clean_book_title("   ")
    with pytest.raises(ValueError):
        clean_book_title("A" * 41)
    with pytest.raises(ValueError):
        clean_book_title("Bad\x07Title")
    with pytest.raises(ValueError):
        clean_book_title("Line\nBreak")


def test_text_cleaning_rules() -> None:
    raw = "First\r\n# Heading\r## Sub\n\x07" + ("x" * 200)
    cleaned = clean_book_text(raw)
    assert cleaned.startswith("First\n\\# Heading\n\\## Sub\n")
    assert "\r" not in cleaned
    assert "\x07" not in cleaned


@pytest.mark.parametrize("length", [200, 4000])
def test_text_accepts_inclusive_length_bounds(length: int) -> None:
    text = "x" * length
    assert clean_book_text(text) == text


@pytest.mark.parametrize("length", [199, 4001])
def test_text_rejects_lengths_outside_bounds(length: int) -> None:
    with pytest.raises(ValueError, match="characters after cleaning"):
        clean_book_text("x" * length)


def test_text_checks_length_after_escaping_headings() -> None:
    with pytest.raises(ValueError, match="characters after cleaning"):
        clean_book_text("#" + "x" * 3999)


def test_args_kind_enum_and_bool_rejection() -> None:
    args = WriteBookArgs.model_validate(
        {"author_actor_id": 1, "title": "Chronicle", "text": VALID_TEXT, "kind": "scripture"}
    )
    assert args.kind == BookKind.scripture

    with pytest.raises(ValidationError):
        WriteBookArgs.model_validate(
            {"author_actor_id": 1, "title": "Chronicle", "text": VALID_TEXT, "kind": "novel"}
        )
    with pytest.raises(ValidationError):
        WriteBookArgs.model_validate(
            {"author_actor_id": True, "title": "Chronicle", "text": VALID_TEXT}
        )
    with pytest.raises(ValidationError):
        ReadBookArgs.model_validate({"book_id": True})


# --- Atomic storage ------------------------------------------------------------------------


def test_atomic_write_retries_permission_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    books_dir = tmp_path / "books"
    books_dir.mkdir()
    target = books_dir / "1.md"
    real_replace = store.os.replace
    attempts = 0

    def replace_after_three_failures(source: Path, destination: Path) -> None:
        nonlocal attempts
        attempts += 1
        if attempts <= 3:
            raise PermissionError("book file is temporarily locked")
        real_replace(source, destination)

    with monkeypatch.context() as patch:
        patch.setattr(store, "_REPLACE_BACKOFF_S", (0,) * len(store._REPLACE_BACKOFF_S))
        patch.setattr(store.os, "replace", replace_after_three_failures)
        store._atomic_write_text(target, VALID_TEXT)

    assert attempts == 4
    assert target.read_text(encoding="utf-8") == VALID_TEXT


def test_atomic_write_removes_temp_file_when_permission_retries_fail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    books_dir = tmp_path / "books"
    books_dir.mkdir()
    target = books_dir / "1.md"
    backoff = (0,) * len(store._REPLACE_BACKOFF_S)
    attempts = 0

    def reject_replace(source: Path, destination: Path) -> None:
        nonlocal attempts
        attempts += 1
        raise PermissionError("book file is locked")

    with monkeypatch.context() as patch:
        patch.setattr(store, "_REPLACE_BACKOFF_S", backoff)
        patch.setattr(store.os, "replace", reject_replace)
        with pytest.raises(PermissionError, match="book file is locked"):
            store._atomic_write_text(target, VALID_TEXT)

    assert attempts == len(backoff) + 1
    assert not list(books_dir.glob("*.tmp"))


# --- Write & Read through ToolPipeline ------------------------------------------------------


async def test_write_book_success_charges_mana_writes_file_and_indexes_bible(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_world: FakeWorld,
    bridge: FakeBridgeClient,
) -> None:
    fake_world.year = 42
    actor_id = _civilized_actor_id(fake_world)
    actor_name = fake_world.actor(actor_id).name
    recorder = _RecordingBridge(bridge)

    app = _build_hub(tmp_path, monkeypatch, recorder)  # type: ignore[arg-type]
    char_store = app.container.get("character_store")
    char_store.save(
        CharacterSheet(
            god_id="zeus",
            name="Zeus the Thunderer",
            title="Sky Father",
            domain="Storms",
            personality="Proud",
            appearance_prompt="Bearded king",
            color_hex="#112233",
            voice=Voice(engine="kokoro", voice_id="af_sky"),
            catchphrases=["By thunder!"],
            portraits={Emotion.neutral: "portraits/neutral.png"},
            created_with=CreatedWith(image_backend="local_file", model="test"),
            version=1,
        )
    )

    pipeline = ToolPipeline(app.container)
    zeus = app.container.get("god_registry").by_token(GOD_TOKEN)
    mana = app.container.get("mana_ledger")
    start_mana = await mana.balance("zeus")

    result = await pipeline.call(
        zeus,
        "write_book",
        {
            "author_actor_id": actor_id,
            "title": "  Book of Storms  ",
            "text": "# Chapter 1\n" + VALID_TEXT,
            "kind": "history",
        },
        Via.mcp,
    )

    data = result.data
    assert {"book_id", "name", "game_name", "renamed", "kind", "file"}.issubset(data.keys())
    assert data["mana_left"] == start_mana - 5
    book_id = data["book_id"]
    assert data["name"] == "Book of Storms"
    assert data["renamed"] is True
    assert data["kind"] == "history"
    assert data["game_name"]

    # Bridge calls: aigod_book_create then aigod_book_set with trimmed title.
    cmd_names = [cmd for cmd, _ in recorder.calls]
    assert "aigod_book_create" in cmd_names
    assert "aigod_book_set" in cmd_names
    assert cmd_names.index("aigod_book_create") < cmd_names.index("aigod_book_set")
    create_args = dict(recorder.calls[cmd_names.index("aigod_book_create")][1])
    set_args = dict(recorder.calls[cmd_names.index("aigod_book_set")][1])
    assert create_args == {"author_actor_id": actor_id}
    assert set_args == {"book_id": book_id, "name": "Book of Storms"}

    # File content exact.
    assert _is_file(data["file"])
    expected_content = (
        "# Book of Storms\n"
        f"_history by {actor_name}, year 42; written by Zeus the Thunderer_\n\n"
        f"\\# Chapter 1\n{VALID_TEXT}\n"
    )
    assert _read_text(data["file"]) == expected_content

    # Bible history index line.
    bible_store = app.container.get("bible_store")
    history_md = bible_store.read_section("history")
    assert '- Y42: Book "Book of Storms" (history) by Zeus the Thunderer' in history_md

    # Minor tier (5 mana) deducted.
    assert await mana.balance("zeus") == start_mana - 5


async def test_write_book_create_refusal_refunds_mana_and_writes_no_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_world: FakeWorld,
    bridge: FakeBridgeClient,
) -> None:
    fake_world.year = 15
    bad_actor_id = _uncivilized_actor_id(fake_world)
    app = _build_hub(tmp_path, monkeypatch, bridge)
    pipeline = ToolPipeline(app.container)
    zeus = app.container.get("god_registry").by_token(GOD_TOKEN)
    mana = app.container.get("mana_ledger")
    start_mana = await mana.balance("zeus")

    with pytest.raises(HubError) as exc_info:
        await pipeline.call(
            zeus,
            "write_book",
            {"author_actor_id": bad_actor_id, "title": "Lost", "text": VALID_TEXT},
            Via.mcp,
        )
    assert exc_info.value.code == HubErrorCode.GAME_REJECTED
    assert await mana.balance("zeus") == start_mana
    books_dir = tmp_path / "data" / "books"
    assert not books_dir.exists() or not list(books_dir.glob("*.md"))

    # Also test no free book slot refusal.
    good_actor_id = _civilized_actor_id(fake_world)
    city_id = fake_world.actor(good_actor_id).city_id
    fake_world.ext["book_facts"] = {"book_slots": {city_id: 0}}
    with pytest.raises(HubError) as slot_exc:
        await pipeline.call(
            zeus,
            "write_book",
            {"author_actor_id": good_actor_id, "title": "No Slot", "text": VALID_TEXT},
            Via.mcp,
        )
    assert slot_exc.value.code == HubErrorCode.GAME_REJECTED
    assert await mana.balance("zeus") == start_mana


async def test_write_book_set_failure_keeps_game_name_and_reports_renamed_false(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_world: FakeWorld,
    bridge: FakeBridgeClient,
) -> None:
    fake_world.year = 20
    actor_id = _civilized_actor_id(fake_world)
    recorder = _RecordingBridge(bridge, fail_command="aigod_book_set")
    app = _build_hub(tmp_path, monkeypatch, recorder)  # type: ignore[arg-type]
    pipeline = ToolPipeline(app.container)
    zeus = app.container.get("god_registry").by_token(GOD_TOKEN)

    result = await pipeline.call(
        zeus,
        "write_book",
        {"author_actor_id": actor_id, "title": "Custom Title", "text": VALID_TEXT},
        Via.mcp,
    )
    data = result.data
    assert data["renamed"] is False
    assert data["name"] == data["game_name"]
    assert data["name"] != "Custom Title"
    assert _read_text(data["file"]).startswith(f"# {data['game_name']}\n")


async def test_write_book_rate_limit_and_restart_persistence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_world: FakeWorld,
    bridge: FakeBridgeClient,
) -> None:
    actor_id = _civilized_actor_id(fake_world)
    fake_world.year = 10
    app = _build_hub(tmp_path, monkeypatch, bridge)
    pipeline = ToolPipeline(app.container)
    zeus = app.container.get("god_registry").by_token(GOD_TOKEN)
    mana = app.container.get("mana_ledger")

    # First book in year 10 succeeds.
    await pipeline.call(
        zeus,
        "write_book",
        {"author_actor_id": actor_id, "title": "First", "text": VALID_TEXT},
        Via.mcp,
    )

    # Second book in year 15 is rejected naming year 20, and mana is refunded.
    fake_world.year = 15
    mana_before = await mana.balance("zeus")
    with pytest.raises(HubError) as exc_info:
        await pipeline.call(
            zeus,
            "write_book",
            {"author_actor_id": actor_id, "title": "Too Soon", "text": VALID_TEXT},
            Via.mcp,
        )
    assert exc_info.value.code == HubErrorCode.GAME_REJECTED
    assert "20" in exc_info.value.message
    assert await mana.balance("zeus") == mana_before

    # Restart (fresh BookStore / fresh app) still enforces the rate limit.
    app2 = _build_hub(tmp_path, monkeypatch, bridge, episode_slug="l01-books-test-2")
    pipeline2 = ToolPipeline(app2.container)
    zeus2 = app2.container.get("god_registry").by_token(GOD_TOKEN)
    human2 = app2.container.get("god_registry").by_token(HUMAN_TOKEN)
    with pytest.raises(HubError) as exc_after_restart:
        await pipeline2.call(
            zeus2,
            "write_book",
            {"author_actor_id": actor_id, "title": "Still Too Soon", "text": VALID_TEXT},
            Via.mcp,
        )
    assert exc_after_restart.value.code == HubErrorCode.GAME_REJECTED
    assert "20" in exc_after_restart.value.message

    # Human is not rate-limited even in year 15.
    await pipeline2.call(
        human2,
        "write_book",
        {"author_actor_id": actor_id, "title": "Human 1", "text": VALID_TEXT},
        Via.dashboard,
    )
    await pipeline2.call(
        human2,
        "write_book",
        {"author_actor_id": actor_id, "title": "Human 2", "text": VALID_TEXT},
        Via.dashboard,
    )

    # Year 0 never blocks and never counts.
    fake_world.year = 0
    await pipeline2.call(
        zeus2,
        "write_book",
        {"author_actor_id": actor_id, "title": "Unknown Year", "text": VALID_TEXT},
        Via.mcp,
    )

    # Year 19 still blocked because year 10 is still the last counted year.
    fake_world.year = 19
    with pytest.raises(HubError):
        await pipeline2.call(
            zeus2,
            "write_book",
            {"author_actor_id": actor_id, "title": "Year 19", "text": VALID_TEXT},
            Via.mcp,
        )

    # Year 20 is allowed.
    fake_world.year = 20
    res = await pipeline2.call(
        zeus2,
        "write_book",
        {"author_actor_id": actor_id, "title": "Allowed Again", "text": VALID_TEXT},
        Via.mcp,
    )
    assert res.data["name"] == "Allowed Again"


async def test_read_book_by_id_list_paging_unknown_and_roles(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_world: FakeWorld,
    bridge: FakeBridgeClient,
) -> None:
    actor_id = _civilized_actor_id(fake_world)
    fake_world.year = 5
    app = _build_hub(tmp_path, monkeypatch, bridge)
    pipeline = ToolPipeline(app.container)
    human = app.container.get("god_registry").by_token(HUMAN_TOKEN)
    observer = app.container.get("god_registry").by_token(OBSERVER_TOKEN)
    director = app.container.get("god_registry").by_token(DIRECTOR_TOKEN)
    narrator = app.container.get("god_registry").by_token(NARRATOR_TOKEN)

    # Write 3 books with distinct mtimes so newest-first order is unambiguous.
    b1 = (
        await pipeline.call(
            human,
            "write_book",
            {"author_actor_id": actor_id, "title": "Book One", "text": VALID_TEXT},
            Via.dashboard,
        )
    ).data
    b2 = (
        await pipeline.call(
            narrator,
            "write_book",
            {"author_actor_id": actor_id, "title": "Book Two", "text": VALID_TEXT, "kind": "poem"},
            Via.mcp,
        )
    ).data
    b3 = (
        await pipeline.call(
            human,
            "write_book",
            {"author_actor_id": actor_id, "title": "Book Three", "text": VALID_TEXT},
            Via.dashboard,
        )
    ).data

    for idx, book in enumerate((b1, b2, b3), start=1):
        ts = 1_700_000_000 + idx * 10
        os.utime(book["file"], (ts, ts))

    # Observer can read by id and list, but cannot write.
    read_one = (
        await pipeline.call(observer, "read_book", {"book_id": b2["book_id"]}, Via.mcp)
    ).data
    assert read_one == {
        "book_id": b2["book_id"],
        "name": "Book Two",
        "kind": "poem",
        "god_id": "chronicler",
        "year": 5,
        "text": VALID_TEXT,
    }

    page1 = (await pipeline.call(observer, "read_book", {"limit": 2, "offset": 0}, Via.mcp)).data
    assert page1["total"] == 3
    assert page1["has_more"] is True
    assert [b["book_id"] for b in page1["books"]] == [b3["book_id"], b2["book_id"]]

    page2 = (await pipeline.call(observer, "read_book", {"limit": 2, "offset": 2}, Via.mcp)).data
    assert page2["total"] == 3
    assert page2["has_more"] is False
    assert [b["book_id"] for b in page2["books"]] == [b1["book_id"]]

    # Unknown book id -> NOT_FOUND.
    with pytest.raises(HubError) as not_found:
        await pipeline.call(observer, "read_book", {"book_id": 999999}, Via.mcp)
    assert not_found.value.code == HubErrorCode.NOT_FOUND

    # Role checks.
    with pytest.raises(HubError) as obs_write:
        await pipeline.call(
            observer,
            "write_book",
            {"author_actor_id": actor_id, "title": "Denied", "text": VALID_TEXT},
            Via.mcp,
        )
    assert obs_write.value.code == HubErrorCode.FORBIDDEN_ROLE

    with pytest.raises(HubError) as dir_write:
        await pipeline.call(
            director,
            "write_book",
            {"author_actor_id": actor_id, "title": "Denied", "text": VALID_TEXT},
            Via.mcp,
        )
    assert dir_write.value.code == HubErrorCode.FORBIDDEN_ROLE

    registry = load_all()
    assert can_use(Role.god, registry.get("write_book"))
    assert can_use(Role.narrator, registry.get("write_book"))
    assert can_use(Role.human, registry.get("write_book"))
    assert not can_use(Role.observer, registry.get("write_book"))
    assert not can_use(Role.director, registry.get("write_book"))
    for role in Role:
        assert can_use(role, registry.get("read_book")) is (role != Role.audience)


async def test_write_book_without_bible_store_still_succeeds(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_world: FakeWorld,
    bridge: FakeBridgeClient,
) -> None:
    fake_world.year = 30
    actor_id = _civilized_actor_id(fake_world)
    app = _build_hub(tmp_path, monkeypatch, bridge, with_bible=False)
    pipeline = ToolPipeline(app.container)
    zeus = app.container.get("god_registry").by_token(GOD_TOKEN)

    result = await pipeline.call(
        zeus,
        "write_book",
        {"author_actor_id": actor_id, "title": "Solo Book", "text": VALID_TEXT},
        Via.mcp,
    )
    assert _is_file(result.data["file"])
    read_res = await pipeline.call(zeus, "read_book", {"book_id": result.data["book_id"]}, Via.mcp)
    assert read_res.data["text"] == VALID_TEXT
