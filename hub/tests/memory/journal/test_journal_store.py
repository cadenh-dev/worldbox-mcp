"""Tests for `JournalEntry` and `JournalStore`."""

from __future__ import annotations

import logging
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

import aigod.contracts as contracts_pkg
import aigod.memory.journal.store as store_mod
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.memory.journal import JournalEntry, JournalStore


def _entry(
    idx: int,
    *,
    text: str | None = None,
    tags: list[str] | None = None,
    year: int = 10,
    episode_id: str = "20261201-000000-ep1",
) -> JournalEntry:
    return JournalEntry(
        wall_time=datetime(2026, 12, 1, 0, 0, 0, tzinfo=UTC) + timedelta(seconds=idx),
        episode_id=episode_id,
        year=year,
        text=text or f"Entry {idx}",
        tags=[] if tags is None else tags,
    )


def test_journal_entry_lives_in_memory_journal_not_contracts() -> None:
    assert not hasattr(contracts_pkg, "JournalEntry")
    entry = _entry(1, text="  Kept the peace  ", tags=["war", "war", "diplomacy_1"])
    assert entry.text == "Kept the peace"
    assert entry.tags == ["war", "diplomacy_1"]


def test_journal_store_append_read_newest_first_and_missing_summary(tmp_path: Path) -> None:
    store = JournalStore(tmp_path / "data")
    assert store.summary_text("ignis") == ""
    assert store.read("ignis") == ([], 0)

    count1 = store.append("ignis", _entry(1, tags=["alpha"]))
    count2 = store.append("ignis", _entry(2, tags=["beta"]))
    count3 = store.append("ignis", _entry(3, tags=["alpha", "gamma"]))
    assert (count1, count2, count3) == (1, 2, 3)

    entries, total = store.read("ignis", limit=2, offset=0)
    assert total == 3
    assert [e.text for e in entries] == ["Entry 3", "Entry 2"]

    filtered, filtered_total = store.read("ignis", limit=10, offset=0, tag="alpha")
    assert filtered_total == 2
    assert [e.text for e in filtered] == ["Entry 3", "Entry 1"]


def test_torn_last_line_is_skipped_and_logged_once(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    store = JournalStore(tmp_path / "data")
    store.append("ignis", _entry(1))
    store.append("ignis", _entry(2))

    # Append a torn line without a trailing newline, simulating a crash mid-write.
    path = store.journal_path("ignis")
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write('{"wall_time":"2026-12-01T00:00:05Z","text":"torn')

    with caplog.at_level(logging.WARNING, logger="aigod.memory.journal.store"):
        entries, total = store.read("ignis", limit=10, offset=0)
        assert total == 2
        assert [e.text for e in entries] == ["Entry 2", "Entry 1"]

        # Second read does not log the same torn line again.
        entries_again, total_again = store.read("ignis", limit=10, offset=0)
        assert total_again == 2
        assert [e.text for e in entries_again] == ["Entry 2", "Entry 1"]

    warnings = [r for r in caplog.records if "skipping invalid journal line" in r.message]
    assert len(warnings) == 1

    # Appending after a torn line without trailing newline keeps the new entry intact.
    total_after = store.append("ignis", _entry(3))
    assert total_after == 3
    entries_final, total_final = store.read("ignis", limit=10, offset=0)
    assert total_final == 3
    assert [e.text for e in entries_final] == ["Entry 3", "Entry 2", "Entry 1"]


def test_journal_store_rejects_invalid_god_id_and_read_params(tmp_path: Path) -> None:
    store = JournalStore(tmp_path / "data")
    with pytest.raises(HubError) as excinfo:
        store.read("../bad")
    assert excinfo.value.code == HubErrorCode.BAD_ARGS

    with pytest.raises(HubError) as excinfo:
        store.read("ignis", limit=0)
    assert excinfo.value.code == HubErrorCode.BAD_ARGS

    with pytest.raises(HubError) as excinfo:
        store.read("ignis", tag="Invalid Tag")
    assert excinfo.value.code == HubErrorCode.BAD_ARGS


def test_unicode_line_separators_round_trip(tmp_path: Path) -> None:
    store = JournalStore(tmp_path / "data")
    samples = [
        ("u2028", "First\u2028line"),
        ("u2029", "Second\u2029para"),
        ("u0085", "Third\u0085nel"),
    ]
    for idx, (tag, text) in enumerate(samples, start=1):
        store.append("ignis", _entry(idx, text=text, tags=[tag]))

    entries, total = store.read("ignis", limit=10, offset=0)
    assert total == 3
    assert [e.text for e in entries] == [
        "Third\u0085nel",
        "Second\u2029para",
        "First\u2028line",
    ]


def test_journal_store_accepts_max_text_and_tag_boundaries(tmp_path: Path) -> None:
    store = JournalStore(tmp_path / "data")
    max_text = "x" * 500
    max_tag = "a_b-c0123456789012345678"
    assert len(max_tag) == 24
    tags = [max_tag, "t2", "t3", "t4", "t5"]

    count = store.append("ignis", _entry(1, text=max_text, tags=tags))
    assert count == 1

    entries, total = store.read("ignis", limit=10, offset=0)
    assert total == 1
    assert entries[0].text == max_text
    assert entries[0].tags == tags


def test_atomic_write_retries_permission_error_and_cleans_up_tmp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = JournalStore(tmp_path / "data")
    real_replace = os.replace
    monkeypatch.setattr(store_mod.time, "sleep", lambda _delay: None)

    attempts = 0

    def flaky_replace(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
        nonlocal attempts
        attempts += 1
        if attempts <= 2:
            raise PermissionError("locked by reader")
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", flaky_replace)
    store.write_summary("ignis", "first summary\n")
    assert attempts == 3
    assert store.summary_text("ignis") == "first summary\n"
    assert list(store.god_dir("ignis").glob("*.tmp")) == []

    def always_fail(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
        del src, dst
        raise PermissionError("permanently locked")

    monkeypatch.setattr(os, "replace", always_fail)
    with pytest.raises(PermissionError):
        store.write_summary("ignis", "should not land\n")

    assert store.summary_text("ignis") == "first summary\n"
    assert list(store.god_dir("ignis").glob("*.tmp")) == []
