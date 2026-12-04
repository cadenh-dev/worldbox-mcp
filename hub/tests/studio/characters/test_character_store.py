"""Tests for `CharacterStore`, validation, and folder archiving."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from characters_support import make_sheet

from aigod.contracts.common import Emotion
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.studio.characters.store import CharacterStore


def test_store_round_trip_and_version_bump(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "data")
    assert not store.exists("ignis")
    assert store.get("ignis") is None

    initial = make_sheet("ignis", portraits={Emotion.neutral: "portraits\\neutral.png"})
    saved_v1 = store.save(initial)
    assert saved_v1.version == 1
    assert saved_v1.portraits[Emotion.neutral] == "portraits/neutral.png"
    assert store.exists("ignis")

    loaded = store.get("ignis")
    assert loaded == saved_v1

    # Saving again bumps version even if caller passes version=1.
    saved_v2 = store.save(initial)
    assert saved_v2.version == 2
    assert store.get("ignis") == saved_v2

    saved_v3 = store.save(saved_v2)
    assert saved_v3.version == 3


def test_list_sheets_ignores_archives_and_non_god_dirs(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    store = CharacterStore(data_dir)
    store.save(make_sheet("mira", color_hex="#2A8BE8"))
    store.save(make_sheet("ignis", color_hex="#E8572A"))
    (data_dir / "gods" / "ignis.20261204-000000").mkdir(parents=True)
    (data_dir / "gods" / "notes.txt").write_text("ignore", encoding="utf-8")

    listed = store.list_sheets()
    assert [sheet.god_id for sheet in listed] == ["ignis", "mira"]


@pytest.mark.parametrize(
    ("overrides", "needle"),
    [
        ({"name": "x" * 25}, "name"),
        ({"name": "   "}, "name"),
        ({"title": "x" * 41}, "title"),
        ({"title": ""}, "title"),
        ({"domain": ""}, "domain"),
        ({"personality": "  "}, "personality"),
        ({"appearance_prompt": "x" * 601}, "appearance_prompt"),
        ({"appearance_prompt": ""}, "appearance_prompt"),
        ({"catchphrases": ["a", "b", "c", "d"]}, "catchphrases"),
        ({"catchphrases": ["ok", ""]}, "catchphrases"),
    ],
)
def test_store_save_validation_errors(
    tmp_path: Path, overrides: dict[str, object], needle: str
) -> None:
    store = CharacterStore(tmp_path / "data")
    sheet = make_sheet("ignis").model_copy(update=overrides)
    with pytest.raises(HubError) as excinfo:
        store.save(sheet)
    assert excinfo.value.code == HubErrorCode.BAD_ARGS
    assert needle in excinfo.value.message


@pytest.mark.parametrize(
    "bad_path",
    [
        "/tmp/neutral.png",
        "C:/portraits/neutral.png",
        "../other/neutral.png",
        "portraits/../../neutral.png",
        "",
        ".",
    ],
)
def test_store_rejects_non_relative_or_escaping_portrait_paths(
    tmp_path: Path, bad_path: str
) -> None:
    store = CharacterStore(tmp_path / "data")
    sheet = make_sheet("ignis").model_copy(update={"portraits": {Emotion.neutral: bad_path}})
    with pytest.raises(HubError) as excinfo:
        store.save(sheet)
    assert excinfo.value.code == HubErrorCode.BAD_ARGS


def test_store_rejects_invalid_god_id_and_corrupt_json(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "data")
    with pytest.raises(HubError) as excinfo:
        store.exists("../escape")
    assert excinfo.value.code == HubErrorCode.BAD_ARGS

    bad_file = store.sheet_path("ignis")
    bad_file.parent.mkdir(parents=True)
    bad_file.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(HubError) as excinfo:
        store.get("ignis")
    assert excinfo.value.code == HubErrorCode.BAD_ARGS


def test_store_archive_moves_entire_folder_without_deleting(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "data")
    store.save(make_sheet("ignis", portraits={Emotion.neutral: "portraits/neutral.png"}))
    portrait = store.god_dir("ignis") / "portraits" / "neutral.png"
    portrait.parent.mkdir(parents=True)
    portrait.write_bytes(b"PNGDATA")
    journal = store.god_dir("ignis") / "journal.jsonl"
    journal.write_text('{"note": "kept"}\n', encoding="utf-8")

    stamp = datetime(2026, 12, 4, 12, 30, 45, tzinfo=UTC)
    archived = store.archive("ignis", now=stamp)

    assert archived == store.gods_dir / "ignis.20261204-123045"
    assert not store.exists("ignis")
    assert not store.god_dir("ignis").exists()
    assert (archived / "character.json").is_file()
    assert (archived / "portraits" / "neutral.png").read_bytes() == b"PNGDATA"
    assert (archived / "journal.jsonl").read_text(encoding="utf-8") == '{"note": "kept"}\n'

    # Re-creating and archiving in the same second uses a suffix instead of overwriting.
    store.save(make_sheet("ignis"))
    archived_second = store.archive("ignis", now=stamp)
    assert archived_second == store.gods_dir / "ignis.20261204-123045-1"
    assert archived.is_dir()
    assert archived_second.is_dir()


def test_store_archive_missing_raises_not_found(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "data")
    with pytest.raises(HubError) as excinfo:
        store.archive("ignis")
    assert excinfo.value.code == HubErrorCode.NOT_FOUND
