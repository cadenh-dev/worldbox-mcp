"""The [audience] config section: defaults, validation, committed file, schemas."""

from __future__ import annotations

import tomllib

import pytest
from pydantic import ValidationError

from aigod.contracts.config import AudienceConfig, HubConfig
from aigod.contracts.export_schemas import iter_models


def test_audience_defaults() -> None:
    config = AudienceConfig()
    assert config.enabled is False
    assert config.platforms == []
    assert config.command_prefix == "!"
    assert config.user_cooldown_s == 5.0
    assert config.banned_users == []
    assert config.twitch_channel is None
    assert config.youtube_video_id is None
    assert config.youtube_mode == "auto"
    assert config.youtube_poll_interval_s == 5.0


def test_blank_ids_normalize_to_none_and_nonblank_is_preserved() -> None:
    config = AudienceConfig.model_validate(
        {
            "twitch_channel": "",
            "youtube_video_id": "   ",
        }
    )
    assert config.twitch_channel is None
    assert config.youtube_video_id is None

    url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    with_values = AudienceConfig.model_validate(
        {
            "twitch_channel": "worldbox_gods",
            "youtube_video_id": url,
        }
    )
    assert with_values.twitch_channel == "worldbox_gods"
    assert with_values.youtube_video_id == url


@pytest.mark.parametrize(
    "payload",
    [
        {"platforms": ["twitch", "twitch"]},
        {"platforms": ["youtube", "youtube"]},
        {"platforms": ["discord"]},
        {"command_prefix": ""},
        {"command_prefix": " "},
        {"command_prefix": "! "},
        {"command_prefix": "a\tb"},
        {"command_prefix": "!!!!!"},
        {"user_cooldown_s": -0.1},
        {"user_cooldown_s": float("nan")},
        {"youtube_mode": "scrape"},
        {"youtube_poll_interval_s": 4.9},
        {"youtube_poll_interval_s": float("inf")},
        {"unknown_key": True},
    ],
)
def test_invalid_audience_values_rejected(payload: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        AudienceConfig.model_validate(payload)


def test_hub_config_without_audience_loads_with_defaults() -> None:
    hub = HubConfig.model_validate(
        {
            "hub": {"host": "127.0.0.1", "port": 8730, "episodes_dir": "e", "data_dir": "d"},
            "bridge": {"url": "http://127.0.0.1:8723", "token_env": "T"},
            "game": {"dir": "auto", "stats_db": "auto"},
            "events": {"poll_interval_s": 1.0},
            "snapshots": {"every_years": 25, "keep": 12, "pre_destructive": True},
            "obs": {
                "enabled": False,
                "url": "ws://127.0.0.1:4455",
                "password_env": "OBS_PASSWORD",
            },
            "tts": {"engine": "kokoro", "live_playback": False},
            "images": {"backend": "local_file"},
        }
    )
    assert hub.audience == AudienceConfig()


def test_committed_hub_toml_parses_with_audience_defaults(config_dir) -> None:
    data = tomllib.loads((config_dir / "hub.toml").read_text(encoding="utf-8"))
    hub = HubConfig.model_validate(data)
    assert hub.audience == AudienceConfig()


def test_audience_config_is_exported_to_schemas() -> None:
    assert AudienceConfig in iter_models()
