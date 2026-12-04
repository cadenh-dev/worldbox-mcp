"""`gods/service.py` provides `god_registry` through the h01 service shape."""

from __future__ import annotations

from pathlib import Path

import pytest

from aigod.contracts.config import HubConfig
from aigod.core.container import ServiceContainer
from aigod.gods.registry import GodRegistry
from aigod.gods.service import PRIORITY, provide

_GODS = """
[[god]]
id = "ignis"
role = "god"
token_env = "AIGOD_TOKEN_IGNIS"
persona = "persona"
patron_kingdom = "auto"
mana = { start = 10, max = 20, regen_per_year = 1 }
"""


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


def test_provide_loads_gods_toml(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "gods.toml").write_text(_GODS, encoding="utf-8")
    monkeypatch.setenv("AIGOD_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("AIGOD_TOKEN_IGNIS", "service-token")
    monkeypatch.delenv("AIGOD_DASHBOARD_TOKEN", raising=False)

    container = ServiceContainer()
    provide(container, hub_config(tmp_path))

    registry = container.get("god_registry")
    assert isinstance(registry, GodRegistry)
    identity = registry.by_token("service-token")
    assert identity is not None
    assert identity.god_id == "ignis"
    assert "service-token" not in repr(registry)


def test_missing_gods_file_still_provides_a_registry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    monkeypatch.setenv("AIGOD_CONFIG_DIR", str(config_dir))

    container = ServiceContainer()
    provide(container, hub_config(tmp_path))
    registry = container.get("god_registry")
    assert isinstance(registry, GodRegistry)
    assert registry.by_token("service-token") is None
