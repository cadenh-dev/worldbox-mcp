"""Helpers for recap tests: config folder, episodes, highlights, sheets, summaries."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from aigod.contracts.common import Emotion, Role
from aigod.contracts.config import GodConfig, ManaPool
from aigod.contracts.studio import CharacterSheet, CreatedWith, Highlight, Voice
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


def make_config_dir(root: Path, *, gods_toml: str | None = None) -> Path:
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
    if gods_toml is not None:
        (config_dir / "gods.toml").write_text(gods_toml, encoding="utf-8")
    return config_dir


def make_episode(root: Path, slug: str = "demo", *, gods: list[str] | None = None) -> Episode:
    """A fresh episode folder under `root / "episodes"`."""
    ep = Episode.create(root / "episodes", slug, now=WALL)
    if gods is not None:
        ep.record.gods = list(gods)
        ep.save()
    return ep


def make_highlight(
    highlight_id: str,
    *,
    score: float,
    title: str,
    start_year: int = 10,
    end_year: int | None = None,
    gods: list[str] | None = None,
) -> Highlight:
    """Build a valid `Highlight`."""
    return Highlight(
        highlight_id=highlight_id,
        score=score,
        title=title,
        start_year=start_year,
        end_year=start_year if end_year is None else end_year,
        event_seqs=[1],
        gods=gods or [],
    )


def write_highlights(episode: Episode, highlights: list[Highlight]) -> Path:
    """Write `exports/highlights.json` in `episode`."""
    path = episode.path / "exports" / "highlights.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = [h.model_dump(mode="json") for h in highlights]
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path


def write_sheet(
    store: CharacterStore,
    god_id: str,
    name: str,
    *,
    voice: Voice | None = None,
) -> CharacterSheet:
    """Save a minimal valid character sheet for `god_id`."""
    return store.save(
        CharacterSheet(
            god_id=god_id,
            name=name,
            title=f"Title of {god_id}",
            domain="domain",
            personality="calm",
            appearance_prompt="portrait",
            color_hex="#AABBCC",
            voice=voice or Voice(engine="kokoro", voice_id="am_adam", speed=1.0, pitch=0.0),
            catchphrases=[],
            portraits={Emotion.neutral: "portraits/neutral.png"},
            created_with=CreatedWith(image_backend="local_file", model="none"),
            version=1,
        )
    )


def make_god_config(god_id: str, *, role: Role = Role.god) -> GodConfig:
    """Build a minimal `GodConfig`."""
    return GodConfig(
        id=god_id,
        role=role,
        token_env=f"AIGOD_TOKEN_{god_id.upper()}",
        persona="default",
        patron_kingdom="auto" if role == Role.god else None,
        mana=ManaPool(start=100, max=300, regen_per_year=10) if role == Role.god else None,
    )
