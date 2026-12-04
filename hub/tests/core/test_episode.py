"""Episode folders and concurrent JSONL writes."""

from __future__ import annotations

import asyncio
import logging
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import BaseModel, ValidationError

from aigod.contracts.api import EpisodeRecord
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core import episode as episode_module
from aigod.core.episode import Episode, JsonlReader, JsonlWriter


class Row(BaseModel):
    n: int


def test_create_writes_a_valid_episode(tmp_path) -> None:
    moment = datetime(2026, 12, 4, 7, 0, 0, tzinfo=UTC)
    episode = Episode.create(tmp_path, "test", scenario_id="demo", now=moment)
    assert episode.record.episode_id == "20261204-070000-test"
    assert episode.path.name == episode.record.episode_id
    opened = Episode.open(episode.path)
    assert opened.record == episode.record
    payload = (episode.path / "episode.json").read_text(encoding="utf-8")
    loaded = EpisodeRecord.model_validate_json(payload)
    assert loaded.scenario_id == "demo"
    assert loaded.gods == []
    for name in ("events.jsonl", "decisions.jsonl", "mana.jsonl", "cues.jsonl"):
        assert (episode.path / name).read_text(encoding="utf-8") == ""
    assert (episode.path / "snapshots.json").read_text(encoding="utf-8").strip() == "[]"
    assert (episode.path / "audio").is_dir()
    assert (episode.path / "images").is_dir()
    assert (episode.path / "exports").is_dir()
    assert [item.record.episode_id for item in Episode.list(tmp_path)] == [loaded.episode_id]


def test_bad_slug_is_rejected(tmp_path) -> None:
    with pytest.raises(HubError) as exc:
        Episode.create(tmp_path, "Test")
    assert exc.value.code == HubErrorCode.BAD_ARGS


async def test_fifty_concurrent_appends_are_valid_lines(tmp_path) -> None:
    path = tmp_path / "events.jsonl"
    writer = JsonlWriter(path)

    async def one(index: int) -> None:
        await writer.append(Row(n=index))

    await asyncio.gather(*(one(index) for index in range(50)))
    rows = list(JsonlReader(path, Row))
    assert sorted(row.n for row in rows) == list(range(50))
    assert len(path.read_text(encoding="utf-8").splitlines()) == 50


def test_create_maps_file_exists(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(self: Path, *args: object, **kwargs: object) -> None:
        raise FileExistsError(self)

    monkeypatch.setattr(Path, "mkdir", boom)
    with pytest.raises(HubError) as exc:
        Episode.create(tmp_path, "test", now=datetime(2026, 12, 4, tzinfo=UTC))
    assert exc.value.code == HubErrorCode.BAD_ARGS
    assert "already exists" in exc.value.message


def test_save_replaces_episode_json(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    episode = Episode.create(tmp_path, "test", now=datetime(2026, 12, 4, tzinfo=UTC))
    replaced: list[tuple[str, str]] = []
    real = os.replace

    def spy(src: str, dst: str) -> None:
        replaced.append((src, dst))
        real(src, dst)

    monkeypatch.setattr(episode_module.os, "replace", spy)
    episode.record.scenario_id = "later"
    episode.save()
    assert Episode.open(episode.path).record.scenario_id == "later"
    assert replaced
    assert Path(replaced[0][1]) == episode.path / "episode.json"
    assert not (episode.path / ".episode.json.tmp").exists()


def test_reader_skips_an_invalid_trailing_line(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "rows.jsonl"
    path.write_text('{"n": 1}\n{"n":\n', encoding="utf-8")
    caplog.set_level(logging.WARNING)
    rows = list(JsonlReader(path, Row))
    assert [row.n for row in rows] == [1]
    assert "skipping invalid trailing jsonl line" in caplog.text


def test_reader_raises_on_an_invalid_earlier_line(tmp_path: Path) -> None:
    path = tmp_path / "rows.jsonl"
    path.write_text('{"n":\n{"n": 2}\n', encoding="utf-8")
    with pytest.raises(ValidationError):
        list(JsonlReader(path, Row))


async def test_append_skips_fsync_unless_asked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[int] = []
    monkeypatch.setattr(episode_module.os, "fsync", lambda fd: calls.append(fd))
    path = tmp_path / "rows.jsonl"
    await JsonlWriter(path).append(Row(n=1))
    assert calls == []
    await JsonlWriter(path, fsync=True).append(Row(n=2))
    assert calls
