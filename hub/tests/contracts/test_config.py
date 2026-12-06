"""Config models parse the committed files and the scenario example."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest
from pydantic import ValidationError

from aigod.contracts.config import (
    DEFAULT_IMPORTANCE,
    BalanceConfig,
    DirectorConfig,
    GodConfig,
    GodsFile,
    HubConfig,
    ImportanceConfig,
    ScenarioConfig,
    ThoughtsConfig,
)
from aigod.core.config import load_hub_config

SCENARIO = """
id = "last_pantheon"
title = "Last Pantheon Standing"
world = { mode = "generate", template = "default", size = "medium", seed = 42 }
speed = "x5"
max_years = 300
gods = ["ignis", "mira"]
director = "director"

[[objectives]]
id = "survive"
god = "*"
predicate = { exists = { meta = "kingdom", id = "$patron" } }
check = "at_end"
points = 100
"""

LOAD_SCENARIO = """
id = "restore"
title = "Restore"
world = { mode = "load", save = "save3" }
speed = "x1"
max_years = 10
gods = ["ignis"]
"""


def test_gods_example_parses(config_dir) -> None:
    data = tomllib.loads((config_dir / "gods.example.toml").read_text(encoding="utf-8"))
    gods = GodsFile.model_validate(data)
    assert [god.id for god in gods.god] == ["ignis", "mira", "director"]
    ignis = gods.god[0]
    assert ignis.patron_kingdom == "auto"
    assert ignis.mana is not None
    assert ignis.mana.start == 100
    assert ignis.runner is not None
    assert ignis.runner.major_model == "openai:CHOOSE_MODEL"
    director = gods.god[2]
    assert director.role == "director"
    assert director.patron_kingdom is None
    assert director.mana is None
    assert director.runner is not None


def test_patron_defaults_to_null() -> None:
    from aigod.contracts.config import GodConfig

    god = GodConfig.model_validate(
        {
            "id": "ignis",
            "role": "god",
            "token_env": "AIGOD_TOKEN_IGNIS",
            "persona": "chaotic_trickster",
        }
    )
    assert god.patron_kingdom is None
    assert god.mana is None
    assert god.runner is None


def test_hub_balance_and_importance_parse(config_dir) -> None:
    hub = HubConfig.model_validate(
        tomllib.loads((config_dir / "hub.toml").read_text(encoding="utf-8"))
    )
    assert hub.hub.port == 8730
    assert hub.bridge.token_env == "WORLDBOX_MCP_TOKEN"
    assert hub.game.dir == "auto"
    assert hub.game.stats_db == "auto"
    assert hub.tts.device == "auto"
    balance = BalanceConfig.model_validate(
        tomllib.loads((config_dir / "balance.toml").read_text(encoding="utf-8"))
    )
    assert balance.tiers.cataclysm == 120
    assert balance.power_tiers["meteorite*"] == "cataclysm"
    assert balance.cooldowns_s.major == 30
    assert balance.cooldowns_s.cataclysm == 120
    assert balance.cooldowns_s.free == 0
    assert balance.cooldowns_s.minor == 0
    assert balance.cooldowns_s.moderate == 0
    assert balance.modifiers.patron_discount == 0.5
    importance = ImportanceConfig.model_validate(
        tomllib.loads((config_dir / "importance.toml").read_text(encoding="utf-8"))
    )
    assert importance.importance["kingdom_destroyed"] == 90
    assert importance.importance["god_spoke"] == 35
    assert "worldlog_disaster_*" in importance.attribution["disaster"]


@pytest.mark.parametrize("section", ["", "\n[director]\n"], ids=["absent", "empty"])
def test_hub_toml_defaults_to_wider_auto_shots(
    config_dir: Path, tmp_path: Path, section: str
) -> None:
    hub_toml = (config_dir / "hub.toml").read_text(encoding="utf-8")
    assert "director" not in tomllib.loads(hub_toml)
    config_path = tmp_path / "hub.toml"
    config_path.write_text(hub_toml + section, encoding="utf-8")

    assert load_hub_config(config_path).director.zoom_scale == 1.25


@pytest.mark.parametrize("zoom_scale", [0.5, 1, 3.0])
def test_director_accepts_numeric_zoom_scales_in_range(zoom_scale: float) -> None:
    assert DirectorConfig(zoom_scale=zoom_scale).zoom_scale == zoom_scale


@pytest.mark.parametrize("zoom_scale", [0.4, 3.5, float("nan"), float("inf"), True, "1.25"])
def test_director_rejects_invalid_zoom_scales(zoom_scale: object) -> None:
    with pytest.raises(ValidationError, match="zoom_scale"):
        DirectorConfig.model_validate({"zoom_scale": zoom_scale})


def test_director_rejects_unknown_keys() -> None:
    with pytest.raises(ValidationError, match="extra_forbidden"):
        DirectorConfig.model_validate({"zoom": 1.25})


@pytest.mark.parametrize("section", ["", "\n[thoughts]\n"], ids=["absent", "empty"])
def test_hub_toml_thoughts_defaults_when_absent_or_empty(
    config_dir: Path, tmp_path: Path, section: str
) -> None:
    hub_toml = (config_dir / "hub.toml").read_text(encoding="utf-8")
    assert "thoughts" not in tomllib.loads(hub_toml)
    config_path = tmp_path / "hub.toml"
    config_path.write_text(hub_toml + section, encoding="utf-8")

    thoughts = load_hub_config(config_path).thoughts
    assert thoughts.overlay is True
    assert thoughts.bubbles is True
    assert thoughts.bubble_duration_s == 6.0
    assert thoughts.min_interval_s == 8.0


def test_thoughts_config_accepts_bounds() -> None:
    cfg = ThoughtsConfig(
        overlay=False,
        bubbles=True,
        bubble_duration_s=0.5,
        min_interval_s=0.0,
    )
    assert cfg.overlay is False
    assert cfg.bubbles is True
    assert cfg.bubble_duration_s == 0.5
    assert cfg.min_interval_s == 0.0
    assert ThoughtsConfig(bubble_duration_s=60).bubble_duration_s == 60.0


@pytest.mark.parametrize(
    ("field", "bad_value"),
    [
        ("overlay", "true"),
        ("overlay", 1),
        ("bubbles", 0),
        ("bubbles", "false"),
        ("bubble_duration_s", 0.49),
        ("bubble_duration_s", 60.1),
        ("bubble_duration_s", float("nan")),
        ("bubble_duration_s", float("inf")),
        ("bubble_duration_s", float("-inf")),
        ("bubble_duration_s", True),
        ("bubble_duration_s", "6.0"),
        ("min_interval_s", -0.1),
        ("min_interval_s", float("nan")),
        ("min_interval_s", float("inf")),
        ("min_interval_s", False),
        ("min_interval_s", "8.0"),
    ],
)
def test_thoughts_config_rejects_invalid_values(field: str, bad_value: object) -> None:
    with pytest.raises(ValidationError, match=field):
        ThoughtsConfig.model_validate({field: bad_value})


def test_thoughts_config_rejects_unknown_keys() -> None:
    with pytest.raises(ValidationError, match="extra_forbidden"):
        ThoughtsConfig.model_validate({"enabled": True})


def test_director_rejects_patron_and_mana() -> None:
    base = {
        "id": "director",
        "role": "director",
        "token_env": "AIGOD_TOKEN_DIRECTOR",
        "persona": "host",
    }
    with pytest.raises(ValidationError):
        GodConfig.model_validate({**base, "patron_kingdom": "auto"})
    with pytest.raises(ValidationError):
        GodConfig.model_validate({**base, "patron_kingdom": 12})
    with pytest.raises(ValidationError):
        GodConfig.model_validate({**base, "mana": {"start": 1, "max": 1, "regen_per_year": 0}})


def test_cooldown_tiers_and_patron_discount() -> None:
    from aigod.contracts.config import BalanceModifiers, Cooldowns

    cooling = Cooldowns.model_validate({"free": 1, "minor": 2})
    assert cooling.free == 1
    assert cooling.moderate == 0
    assert cooling.cataclysm == 0
    assert (
        BalanceModifiers(
            radius_cost_per_unit=0,
            pulses_cost_per_10=0,
            patron_discount=0,
            rival_patron_multiplier=1,
        ).patron_discount
        == 0
    )
    assert (
        BalanceModifiers(
            radius_cost_per_unit=0,
            pulses_cost_per_10=0,
            patron_discount=1,
            rival_patron_multiplier=1,
        ).patron_discount
        == 1
    )
    with pytest.raises(ValidationError):
        BalanceModifiers(
            radius_cost_per_unit=0,
            pulses_cost_per_10=0,
            patron_discount=1.1,
            rival_patron_multiplier=1,
        )


def test_importance_scores_are_strict_ints() -> None:
    assert DEFAULT_IMPORTANCE == 30
    ok = ImportanceConfig.model_validate({"importance": {"king_killed": 60}, "attribution": {}})
    assert ok.importance["king_killed"] == 60
    with pytest.raises(ValidationError):
        ImportanceConfig.model_validate({"importance": {"king_killed": "60"}, "attribution": {}})
    with pytest.raises(ValidationError):
        ImportanceConfig.model_validate({"importance": {"king_killed": 60.0}, "attribution": {}})
    with pytest.raises(ValidationError):
        ImportanceConfig.model_validate({"importance": {"king_killed": 101}, "attribution": {}})


def test_scenario_example_parses() -> None:
    scenario = ScenarioConfig.model_validate(tomllib.loads(SCENARIO))
    assert scenario.world.mode == "generate"
    assert scenario.world.seed == 42
    assert scenario.director == "director"
    assert scenario.objectives[0].god == "*"
    assert scenario.objectives[0].predicate.root.exists.id == "$patron"
    loaded = ScenarioConfig.model_validate(tomllib.loads(LOAD_SCENARIO))
    assert loaded.world.mode == "load"
    assert loaded.world.save == "save3"
    assert loaded.objectives == []
