"""Hub fixtures with real auth and a fake game bridge."""

from inspect import signature
from pathlib import Path

import pytest

from aigod.contracts.config import HubConfig
from aigod.core.app import build_app
from aigod.core.testing import make_test_config_dir
from aigod.gods.registry import DASHBOARD_TOKEN_ENV

GOD_TOKEN = "h03-test-god"
OBSERVER_TOKEN = "h03-test-observer"
DASHBOARD_TOKEN = "h03-test-dashboard"


@pytest.fixture
def hub_app(tmp_path: Path, monkeypatch, bridge):
    cfg_dir = make_test_config_dir(tmp_path)
    (cfg_dir / "gods.toml").write_text(
        """
[[god]]
id = "ignis"
role = "god"
token_env = "H03_GOD_TOKEN"
persona = "gardener"
patron_kingdom = 1

[[god]]
id = "watcher"
role = "observer"
token_env = "H03_OBSERVER_TOKEN"
persona = "observer"
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("AIGOD_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("H03_GOD_TOKEN", GOD_TOKEN)
    monkeypatch.setenv("H03_OBSERVER_TOKEN", OBSERVER_TOKEN)
    monkeypatch.setenv(DASHBOARD_TOKEN_ENV, DASHBOARD_TOKEN)
    monkeypatch.setenv("H03_BRIDGE_TOKEN", "h03-test-bridge")
    config = HubConfig.model_validate(
        {
            "hub": {
                "host": "127.0.0.1",
                "port": 8730,
                "episodes_dir": str(tmp_path / "episodes"),
                "data_dir": str(tmp_path / "data"),
            },
            "bridge": {"url": "http://127.0.0.1:8723", "token_env": "H03_BRIDGE_TOKEN"},
            "game": {"dir": str(tmp_path / "game"), "stats_db": str(tmp_path / "stats.s3db")},
            "events": {"poll_interval_s": 1.0},
            "snapshots": {"every_years": 25, "keep": 12, "pre_destructive": True},
            "obs": {"enabled": False, "url": "ws://127.0.0.1:4455", "password_env": "OBS_PASSWORD"},
            "tts": {"engine": "kokoro", "live_playback": False},
            "images": {"backend": "local_file"},
        }
    )
    options = {"config_dir": cfg_dir} if "config_dir" in signature(build_app).parameters else {}
    app = build_app(config, episode_slug="mcp-test", **options)
    app.container.set("bridge_port", bridge)
    return app
