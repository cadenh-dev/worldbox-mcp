"""Episode folders and JSONL logs. CONTRACTS.md section 10."""

from __future__ import annotations

import asyncio
import json
import os
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pydantic import BaseModel, ValidationError

from aigod.contracts.api import EpisodeRecord, EpisodeRecording
from aigod.contracts.errors import HubError, HubErrorCode

_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_JSONL_NAMES = ("events.jsonl", "decisions.jsonl", "mana.jsonl", "cues.jsonl")


@dataclass
class Episode:
    """One episode directory and its `episode.json`."""

    path: Path
    record: EpisodeRecord

    @classmethod
    def create(
        cls,
        episodes_dir: str | Path,
        slug: str,
        scenario_id: str | None = None,
        *,
        now: datetime | None = None,
    ) -> Episode:
        """Create the episode folder and a valid `episode.json`."""
        if _SLUG_RE.fullmatch(slug) is None:
            raise HubError(
                HubErrorCode.BAD_ARGS,
                "slug must be lowercase letters, digits, and hyphens",
            )
        moment = datetime.now(UTC) if now is None else _as_utc(now)
        episode_id = f"{moment.strftime('%Y%m%d-%H%M%S')}-{slug}"
        folder = Path(episodes_dir) / episode_id
        if folder.exists():
            raise HubError(HubErrorCode.BAD_ARGS, f"episode already exists: {episode_id}")
        try:
            record = EpisodeRecord(
                episode_id=episode_id,
                scenario_id=scenario_id,
                started_wall=moment,
                gods=[],
                world={},
                recording=EpisodeRecording(),
            )
        except ValidationError as exc:
            raise HubError(HubErrorCode.BAD_ARGS, f"invalid episode: {exc}") from exc
        folder.mkdir(parents=True)
        for name in ("audio", "images", "exports"):
            (folder / name).mkdir()
        for name in _JSONL_NAMES:
            (folder / name).write_text("", encoding="utf-8")
        (folder / "snapshots.json").write_text("[]\n", encoding="utf-8")
        (folder / "rules.json").write_text("{}\n", encoding="utf-8")
        payload = record.model_dump_json(indent=2) + "\n"
        (folder / "episode.json").write_text(payload, encoding="utf-8")
        return cls(path=folder, record=EpisodeRecord.model_validate_json(payload))

    @classmethod
    def open(cls, path: str | Path) -> Episode:
        """Load `episode.json` from an episode folder."""
        folder = Path(path)
        file = folder / "episode.json"
        if not file.is_file():
            raise HubError(HubErrorCode.NOT_FOUND, f"episode.json not found in {folder}")
        try:
            record = EpisodeRecord.model_validate_json(file.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, ValidationError) as exc:
            raise HubError(HubErrorCode.BAD_ARGS, f"invalid episode.json: {exc}") from exc
        return cls(path=folder, record=record)

    @classmethod
    def list(cls, episodes_dir: str | Path) -> list[Episode]:
        """Return episodes under `episodes_dir`, sorted by folder name."""
        root = Path(episodes_dir)
        if not root.is_dir():
            return []
        found: list[Episode] = []
        for child in sorted(path for path in root.iterdir() if path.is_dir()):
            if (child / "episode.json").is_file():
                found.append(cls.open(child))
        return found


class JsonlWriter:
    """Append one JSON object per line. Concurrent tasks take an asyncio lock."""

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)
        self._lock = asyncio.Lock()

    async def append(self, model: BaseModel) -> None:
        """Write `model_dump_json()` as one flushed line."""
        line = model.model_dump_json() + "\n"
        async with self._lock:
            await asyncio.to_thread(self._write_line, line)

    def _write_line(self, line: str) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(line)
            handle.flush()
            os.fsync(handle.fileno())


class JsonlReader[ModelT: BaseModel]:
    """Iterate JSONL lines as `model` instances. Blank lines are skipped."""

    def __init__(self, path: str | Path, model: type[ModelT]) -> None:
        self._path = Path(path)
        self._model = model

    def __iter__(self) -> Iterator[ModelT]:
        if not self._path.is_file():
            raise HubError(HubErrorCode.NOT_FOUND, f"jsonl file not found: {self._path}")
        with self._path.open(encoding="utf-8") as handle:
            for line in handle:
                text = line.strip()
                if text == "":
                    continue
                yield self._model.model_validate_json(text)


def _as_utc(moment: datetime) -> datetime:
    if moment.utcoffset() != timedelta(0):
        raise HubError(HubErrorCode.BAD_ARGS, "episode time must be UTC")
    return moment.astimezone(UTC)
