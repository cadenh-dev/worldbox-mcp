"""Helpers for the shorts tests: config folder, episodes, highlights, cues, sheets."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from aigod.contracts.common import Emotion
from aigod.contracts.studio import CharacterSheet, CreatedWith, Cue, CueKind, Highlight, Voice
from aigod.core.episode import Episode
from aigod.core.testing import make_test_config_dir
from aigod.studio.characters.store import CharacterStore

WALL = datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)

HUB_TOML = """\
[hub]
host = "127.0.0.1"
port = 8730
episodes_dir = "{episodes}"
data_dir = "{data}"
[bridge]
url = "http://127.0.0.1:8723"
token_env = "WORLDBOX_MCP_TOKEN"
[game]
dir = "{game}"
stats_db = "{stats_db}"
[events]
poll_interval_s = 1.0
[snapshots]
every_years = 25
keep = 12
pre_destructive = true
[obs]
enabled = false
url = "ws://127.0.0.1:4455"
password_env = "OBS_PASSWORD"
[tts]
engine = "kokoro"
live_playback = false
[images]
backend = "local_file"
"""


def make_config_dir(root: Path) -> Path:
    """A test config folder whose `hub.toml` points every path inside `root`."""
    config_dir = make_test_config_dir(root)
    (config_dir / "hub.toml").write_text(
        HUB_TOML.format(
            episodes=(root / "episodes").as_posix(),
            data=(root / "data").as_posix(),
            game=(root / "game").as_posix(),
            stats_db=(root / "stats.s3db").as_posix(),
        ),
        encoding="utf-8",
    )
    return config_dir


def make_episode(
    root: Path,
    slug: str = "demo",
    *,
    recording_file: Path | str | None = None,
) -> Episode:
    """A fresh episode folder under `root / 'episodes'` with optional recording file."""
    episode = Episode.create(root / "episodes", slug, now=WALL)
    if recording_file is not None:
        episode.record.recording.file = str(recording_file)
        episode.save()
    return episode


def make_highlight(
    highlight_id: str,
    *,
    score: float = 100.0,
    title: str = "Fall of Oakhaven",
    start_year: int = 140,
    end_year: int = 145,
    start_rec: float | None = 30.0,
    end_rec: float | None = 45.0,
    gods: list[str] | None = None,
) -> Highlight:
    """One valid `Highlight` with overridable fields."""
    return Highlight(
        highlight_id=highlight_id,
        score=score,
        title=title,
        start_year=start_year,
        end_year=end_year,
        start_rec=start_rec,
        end_rec=end_rec,
        x=10,
        y=20,
        event_seqs=[1, 2],
        gods=["ignis"] if gods is None else gods,
    )


def write_highlights(episode: Episode, highlights: list[Highlight]) -> Path:
    """Write `highlights` to `exports/highlights.json`."""
    target = episode.path / "exports" / "highlights.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = [item.model_dump(mode="json") for item in highlights]
    target.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8", newline="\n")
    return target


def make_cue(
    cue_id: str,
    *,
    kind: CueKind = CueKind.speech,
    start_rec: float = 0.0,
    end_rec: float | None = None,
    god_id: str | None = None,
    text: str | None = None,
) -> Cue:
    """One valid cue with overridable fields."""
    return Cue(
        cue_id=cue_id,
        kind=kind,
        start_rec=start_rec,
        end_rec=end_rec,
        god_id=god_id,
        text=text,
    )


def write_cues(episode: Episode, cues: list[Cue], *, closed: bool = False) -> Path:
    """Write `cues` to `cues.closed.jsonl` or `cues.jsonl`."""
    name = "cues.closed.jsonl" if closed else "cues.jsonl"
    path = episode.path / name
    path.write_text("".join(cue.model_dump_json() + "\n" for cue in cues), encoding="utf-8")
    return path


def write_sheet(store: CharacterStore, god_id: str, name: str) -> CharacterSheet:
    """Save a minimal valid character sheet for `god_id` with `name`."""
    return store.save(
        CharacterSheet(
            god_id=god_id,
            name=name,
            title=f"Title of {god_id}",
            domain="testing",
            personality="plain",
            appearance_prompt="a test deity",
            color_hex="#E8572A",
            voice=Voice(engine="kokoro", voice_id="am_adam", speed=1.0, pitch=0.0),
            catchphrases=[],
            portraits={Emotion.neutral: "portraits/neutral.png"},
            created_with=CreatedWith(image_backend="local_file", model="test", seed=1),
            version=1,
        )
    )
