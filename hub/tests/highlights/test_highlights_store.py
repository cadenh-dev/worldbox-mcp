"""Reading the stored event log and writing a byte-identical export."""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest
from highlights_support import make_event, write_events

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.studio import Highlight
from aigod.core.episode import Episode
from aigod.highlights.build import build_highlights
from aigod.highlights.store import highlights_payload, read_events, write_highlights

WALL = datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)


def _episode(tmp_path: Path, slug: str = "store") -> Episode:
    return Episode.create(tmp_path / "episodes", slug, now=WALL)


def test_read_events_returns_the_stored_events(tmp_path: Path) -> None:
    episode = _episode(tmp_path)
    events = [make_event(1, year=100), make_event(2, year=101, importance=30)]
    write_events(episode, events)
    assert read_events(episode.path) == events


def test_read_events_needs_an_event_log(tmp_path: Path) -> None:
    with pytest.raises(HubError) as exc:
        read_events(tmp_path / "missing")
    assert exc.value.code == HubErrorCode.NOT_FOUND


def test_the_export_is_byte_identical_across_runs_and_input_orders(tmp_path: Path) -> None:
    episode = _episode(tmp_path)
    events = [make_event(1, year=100, rec_time=100.0), make_event(2, year=110, importance=90)]
    first = write_highlights(episode.path, build_highlights(events)).read_bytes()
    second = write_highlights(episode.path, build_highlights(reversed(events))).read_bytes()
    assert first == second
    assert b"\r" not in first
    assert first.endswith(b"\n")


def test_the_export_holds_the_highlight_contract(tmp_path: Path) -> None:
    episode = _episode(tmp_path)
    events = [make_event(1, year=100, x=5, y=6, text="A city fell")]
    expected = build_highlights(events)
    payload = write_highlights(episode.path, expected).read_text(encoding="utf-8")
    assert json.loads(payload) == [item.model_dump(mode="json") for item in expected]
    assert Highlight.model_validate(json.loads(payload)[0]) == expected[0]


def test_an_empty_export_is_a_json_array(tmp_path: Path) -> None:
    episode = _episode(tmp_path)
    assert highlights_payload([]) == "[]\n"
    assert write_highlights(episode.path, []).read_text(encoding="utf-8") == "[]\n"


def test_write_highlights_creates_the_exports_folder(tmp_path: Path) -> None:
    episode = _episode(tmp_path)
    shutil.rmtree(episode.path / "exports")
    target = write_highlights(episode.path, build_highlights([make_event(1)]))
    assert target.name == "highlights.json"
    assert target.parent == episode.path / "exports"
    assert [entry.name for entry in target.parent.iterdir()] == ["highlights.json"]


def test_existing_export_is_replaced(tmp_path: Path) -> None:
    target = write_highlights(tmp_path, build_highlights([make_event(1)]))
    assert target.read_bytes() != b"[]\n"
    write_highlights(tmp_path, [])
    assert target.read_bytes() == b"[]\n"


def test_replace_permission_error_is_internal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = write_highlights(tmp_path, [])

    def denied(source: Path, destination: Path) -> None:
        raise PermissionError("locked")

    monkeypatch.setattr("aigod.highlights.store.os.replace", denied)
    with pytest.raises(HubError) as exc:
        write_highlights(tmp_path, build_highlights([make_event(1)]))
    assert exc.value.code == HubErrorCode.INTERNAL
    assert target.read_bytes() == b"[]\n"
