"""Shared builders for the event-bus tests."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel

from aigod.contracts.config import HubConfig

WALL = datetime(2026, 12, 4, 12, 0, 0, tzinfo=UTC)
TOKEN_ENV = "AIGOD_H08_TOKEN"


def hub_config(tmp_path: Path) -> HubConfig:
    """A minimal valid hub config whose episode folder is under `tmp_path`."""
    return HubConfig.model_validate(
        {
            "hub": {
                "host": "127.0.0.1",
                "port": 8730,
                "episodes_dir": str(tmp_path / "episodes"),
                "data_dir": str(tmp_path / "data"),
            },
            "bridge": {"url": "http://127.0.0.1:8723", "token_env": TOKEN_ENV},
            "game": {"dir": str(tmp_path / "game"), "stats_db": str(tmp_path / "stats.s3db")},
            "events": {"poll_interval_s": 1.0},
            "snapshots": {"every_years": 25, "keep": 12, "pre_destructive": True},
            "obs": {"enabled": False, "url": "ws://127.0.0.1:4455", "password_env": "OBS_PASSWORD"},
            "tts": {"engine": "kokoro", "live_playback": False},
            "images": {"backend": "local_file"},
        }
    )


class MemoryWriter:
    """`JsonlWriter` stand-in that keeps models in a list."""

    def __init__(self) -> None:
        self.models: list[BaseModel] = []

    async def append(self, model: BaseModel) -> None:
        self.models.append(model)
