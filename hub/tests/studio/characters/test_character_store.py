"""Tests for `CharacterStore`, validation, concurrency, and folder archiving."""

from __future__ import annotations

import logging
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import pytest
from characters_support import make_sheet

from aigod.contracts.common import Emotion
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.studio.characters.store import CharacterStore, _atomic_write_text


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


def test_store_normalizes_color_hex_to_uppercase_on_save(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "data")
    saved = store.save(make_sheet("ignis", color_hex="#e8572a"))
    assert saved.color_hex == "#E8572A"
    loaded = store.get("ignis")
    assert loaded is not None
    assert loaded.color_hex == "#E8572A"


def test_list_sheets_skips_corrupt_neighbour_with_warning(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    store = CharacterStore(tmp_path / "data")
    store.save(make_sheet("ignis", color_hex="#E8572A"))
    store.save(make_sheet("mira", color_hex="#2A8BE8"))
    broken = store.sheet_path("broken")
    broken.parent.mkdir(parents=True)
    broken.write_text("{corrupt", encoding="utf-8")

    with caplog.at_level(logging.WARNING, logger="aigod.studio.characters.store"):
        listed = store.list_sheets()

    assert [sheet.god_id for sheet in listed] == ["ignis", "mira"]
    assert any("broken" in record.message for record in caplog.records)


def test_store_concurrent_saves_do_not_lose_updates_or_fail(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "data")
    store.save(make_sheet("ignis"))

    workers = 20
    barrier = threading.Barrier(workers)

    def _save_once(index: int) -> int:
        barrier.wait(timeout=5.0)
        return store.save(make_sheet("ignis", name=f"Ignis {index}")).version

    with ThreadPoolExecutor(max_workers=workers) as pool:
        versions = list(pool.map(_save_once, range(workers)))

    assert sorted(versions) == list(range(2, 22))
    latest = store.get("ignis")
    assert latest is not None
    assert latest.version == 21
    assert list(store.god_dir("ignis").glob("*.tmp")) == []


@pytest.mark.skipif(sys.platform != "win32", reason="Windows file-sharing lock test")
def test_store_save_succeeds_while_windows_reader_briefly_holds_file_open(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "data")
    store.save(make_sheet("ignis"))
    target = store.sheet_path("ignis")

    opened = threading.Event()
    release_error: list[BaseException] = []

    def _brief_reader() -> None:
        try:
            with target.open("r", encoding="utf-8") as handle:
                opened.set()
                time.sleep(0.06)
                _ = handle.read()
        except BaseException as exc:  # pragma: no cover
            release_error.append(exc)

    reader = threading.Thread(target=_brief_reader)
    reader.start()
    assert opened.wait(timeout=2.0)

    updated = store.save(make_sheet("ignis", name="Ignis Updated"))
    reader.join(timeout=2.0)

    assert release_error == []
    assert updated.version == 2
    assert updated.name == "Ignis Updated"
    assert list(store.god_dir("ignis").glob("*.tmp")) == []


def test_atomic_write_text_cleans_temp_file_on_permanent_permission_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "character.json"
    attempts = 0

    def _always_deny(src: Path, dst: Path) -> None:
        nonlocal attempts
        attempts += 1
        raise PermissionError("locked")

    monkeypatch.setattr(os, "replace", _always_deny)
    monkeypatch.setattr("aigod.studio.characters.store._REPLACE_BACKOFF_S", (0.0, 0.0, 0.0))

    with pytest.raises(PermissionError):
        _atomic_write_text(target, "{}\n")

    assert attempts == 4
    assert list(tmp_path.glob("*.tmp")) == []


def test_store_get_retries_transient_os_error_and_raises_internal_on_repeat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = CharacterStore(tmp_path / "data")
    expected = store.save(make_sheet("ignis"))
    target = store.sheet_path("ignis")
    original_read_text = Path.read_text
    calls = 0

    def _flaky_read_text(self: Path, *args: object, **kwargs: object) -> str:
        nonlocal calls
        if self == target:
            calls += 1
            if calls == 1:
                raise PermissionError("transient lock")
        return original_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", _flaky_read_text)
    monkeypatch.setattr("aigod.studio.characters.store._READ_RETRY_S", 0.0)
    assert store.get("ignis") == expected
    assert calls == 2

    def _always_fail(self: Path, *args: object, **kwargs: object) -> str:
        if self == target:
            raise PermissionError("persistent lock")
        return original_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", _always_fail)
    with pytest.raises(HubError) as excinfo:
        store.get("ignis")
    assert excinfo.value.code == HubErrorCode.INTERNAL
    assert "invalid character sheet" not in excinfo.value.message


def test_store_archive_wraps_permission_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = CharacterStore(tmp_path / "data")
    store.save(make_sheet("ignis"))

    def _deny_rename(self: Path, dst: Path) -> Path:
        raise PermissionError("folder in use")

    monkeypatch.setattr(Path, "rename", _deny_rename)
    with pytest.raises(HubError) as excinfo:
        store.archive("ignis")
    assert excinfo.value.code == HubErrorCode.INTERNAL
    assert "close programs using the folder" in excinfo.value.message
