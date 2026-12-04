"""Config models parse the committed files and the scenario example."""

from __future__ import annotations

import tomllib

from aigod.contracts.config import (
    BalanceConfig,
    GodsFile,
    HubConfig,
    ImportanceConfig,
    ScenarioConfig,
)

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
    balance = BalanceConfig.model_validate(
        tomllib.loads((config_dir / "balance.toml").read_text(encoding="utf-8"))
    )
    assert balance.tiers.cataclysm == 120
    assert balance.power_tiers["meteorite*"] == "cataclysm"
    assert balance.cooldowns_s.major == 30
    importance = ImportanceConfig.model_validate(
        tomllib.loads((config_dir / "importance.toml").read_text(encoding="utf-8"))
    )
    assert importance.importance["kingdom_destroyed"] == 90
    assert importance.importance["god_spoke"] == 35
    assert "worldlog_disaster_*" in importance.attribution["disaster"]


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
