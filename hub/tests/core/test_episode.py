"""Episode folders and concurrent JSONL writes."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import pytest
from pydantic import BaseModel

from aigod.contracts.api import EpisodeRecord
from aigod.contracts.errors import HubError, HubErrorCode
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
