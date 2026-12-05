"""Provides `scenario_manager` for an episode that names a scenario.

An episode without `scenario_id` in `episode.json` gets no manager: the hub is then a
plain sandbox, with no objectives and no scoreboard.
"""

from __future__ import annotations

import os
from pathlib import Path

from aigod.contracts.config import HubConfig
from aigod.core.config import resolve_config_dir
from aigod.core.container import ServiceContainer
from aigod.rules.scenarios.load import find_scenario
from aigod.rules.scenarios.manager import ScenarioManager

# After the shared rules service (50), triggers (55), prophecies (56) and bets (57).
PRIORITY = 58


def provide(container: ServiceContainer, config: HubConfig) -> None:
    """Load the episode's scenario and register the manager with the rules engine."""

    del config
    episode = container.get("episode")
    scenario_id = getattr(episode.record, "scenario_id", None)
    if not scenario_id:
        return
    scenario = find_scenario(_config_dir(container), scenario_id)
    manager = ScenarioManager(
        engine=container.get("rules_engine"),
        state=container.get("rules_state"),
        episode=episode,
        container=container,
        scenario=scenario,
    )
    container.set("scenario_manager", manager)
    container.get("rules_engine").register("scenario", manager)


def _config_dir(container: ServiceContainer) -> Path:
    # `config_dir` comes from h01's container; older containers lack it.
    chosen = getattr(container, "config_dir", None)
    if chosen is not None:
        return Path(chosen)
    return resolve_config_dir(None, cwd=Path.cwd(), home=Path.home(), environ=os.environ)
