"""`decisions/service.py` provides `decision_log` and publishes nothing."""

from __future__ import annotations

import inspect
from dataclasses import dataclass
from pathlib import Path

from aigod.contracts.config import HubConfig
from aigod.core.container import ServiceContainer
from aigod.decisions import DecisionLog
from aigod.decisions import log as decisions_log
from aigod.decisions import service as decisions_service
from aigod.decisions.service import PRIORITY, provide


@dataclass
class FakeEpisode:
    """Stand-in for the episode: the log needs only its folder."""

    path: Path


def hub_config(tmp_path: Path) -> HubConfig:
    return HubConfig.model_validate(
        {
            "hub": {
                "host": "127.0.0.1",
                "port": 8730,
                "episodes_dir": str(tmp_path / "episodes"),
                "data_dir": str(tmp_path / "data"),
            },
            "bridge": {"url": "http://127.0.0.1:8723", "token_env": "WORLDBOX_MCP_TOKEN"},
            "game": {"dir": str(tmp_path / "game"), "stats_db": str(tmp_path / "stats.s3db")},
            "events": {"poll_interval_s": 1.0},
            "snapshots": {"every_years": 25, "keep": 12, "pre_destructive": True},
            "obs": {"enabled": False, "url": "ws://127.0.0.1:4455", "password_env": "OBS_PASSWORD"},
            "tts": {"engine": "kokoro", "live_playback": False},
            "images": {"backend": "local_file"},
        }
    )


def test_priority_is_an_int() -> None:
    assert isinstance(PRIORITY, int)
    assert not isinstance(PRIORITY, bool)


def test_provide_sets_decision_log(tmp_path: Path) -> None:
    container = ServiceContainer()
    container.set("episode", FakeEpisode(tmp_path))
    provide(container, hub_config(tmp_path))
    log = container.get("decision_log")
    assert isinstance(log, DecisionLog)
    assert log.next_seq() == 1


def test_no_event_bus_use() -> None:
    """The log must not publish: the pipeline owns the `god_action` event."""
    for module in (decisions_log, decisions_service):
        source = inspect.getsource(module)
        assert "event_bus" not in source
        assert "publish(" not in source
