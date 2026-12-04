"""The [timectl] config section: defaults, validation, committed file, schemas."""

from __future__ import annotations

import tomllib

import pytest
from pydantic import ValidationError

from aigod.contracts.config import HubConfig, TimectlConfig
from aigod.contracts.export_schemas import iter_models


def test_timectl_defaults():
    config = TimectlConfig()
    assert config.turns is False
    assert config.turn_timeout_s == 60
    assert config.auto_apply_every_s == 30


def test_hub_config_timectl_default():
    hub = HubConfig.model_validate(
        {
            "hub": {"host": "127.0.0.1", "port": 8730, "episodes_dir": "e", "data_dir": "d"},
            "bridge": {"url": "http://127.0.0.1:8723", "token_env": "T"},
            "game": {"dir": "auto", "stats_db": "auto"},
            "events": {"poll_interval_s": 1.0},
            "snapshots": {"every_years": 25, "keep": 12, "pre_destructive": True},
            "obs": {"enabled": False, "url": "ws://127.0.0.1:4455", "password_env": "OBS_PASSWORD"},
            "tts": {"engine": "kokoro", "live_playback": False},
            "images": {"backend": "local_file"},
        }
    )
    assert hub.timectl == TimectlConfig()


@pytest.mark.parametrize(
    "field,value",
    [
        ("turn_timeout_s", 0),
        ("turn_timeout_s", -1),
        ("turn_timeout_s", float("nan")),
        ("auto_apply_every_s", 0),
        ("auto_apply_every_s", -0.5),
        ("auto_apply_every_s", float("inf")),
        ("turns", 5),
    ],
)
def test_invalid_values_rejected(field, value):
    with pytest.raises(ValidationError):
        TimectlConfig.model_validate({field: value})


def test_committed_hub_toml_has_timectl_defaults(config_dir):
    data = tomllib.loads((config_dir / "hub.toml").read_text(encoding="utf-8"))
    assert data["timectl"] == {
        "turns": False,
        "turn_timeout_s": 60,
        "auto_apply_every_s": 30,
    }
    hub = HubConfig.model_validate(data)
    assert hub.timectl == TimectlConfig()


def test_timectl_config_is_exported_to_schemas():
    assert TimectlConfig in iter_models()
