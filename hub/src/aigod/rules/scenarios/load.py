"""Scenario files: lookup, world arguments and objective expansion. CONTRACTS.md 6.6.

A scenario is `<config>/scenarios/<id>.toml`, or a packaged example under
`aigod/rules/scenarios/examples/`. The config folder wins when both exist.

Objectives are bound to gods before they are evaluated:

- `god = "*"` is one objective per scenario god; a named god must be one of the
  scenario's gods, and is only that god.
- `$patron` in an `exists.id` or `stat.id` (and in an `event.kingdom_id` match) is
  the god's patron kingdom id. A god without a patron kingdom cannot score that
  objective: it is kept with `unscorable`, worth 0 points.

A file that does not load is skipped by `list_scenarios` with a warning, so one
bad file cannot hide the rest; `find_scenario` still raises its error.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from aigod.contracts.config import (
    GenerateWorld,
    Objective,
    ObjectiveCheck,
    ScenarioConfig,
    WorldSetup,
)
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.rules import Predicate
from aigod.core.config import load_scenario

logger = logging.getLogger(__name__)

SCENARIOS_DIRNAME = "scenarios"
EXAMPLES_DIR = Path(__file__).resolve().parent / "examples"
PATRON_PLACEHOLDER = "$patron"
GENERATE_TEMPLATE = "default"
# CONTRACTS.md 6.6: `generate_world` sizes a map in zones of 64 tiles.
ZONE_SIZES: dict[str, tuple[int, int]] = {"small": (4, 4), "medium": (6, 6), "large": (8, 8)}
NO_PATRON_REASON = "no patron kingdom"

# Leaves whose `id` may name the god's patron kingdom.
_ID_LEAVES = ("exists", "stat")
# Combinators whose child list or child predicate is searched too.
_COMBINATORS = ("all", "any", "not")
_SCENARIO_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")


class PatronRequired(Exception):
    """The predicate names `$patron` and the god has no patron kingdom."""


@dataclass(frozen=True)
class BoundObjective:
    """One scenario objective bound to one god. `unscorable` holds the reason."""

    objective_id: str
    god_id: str
    check: ObjectiveCheck
    points: int
    predicate: Predicate
    unscorable: str | None = None


# --- lookup ---------------------------------------------------------------------------------


def scenario_files(config_dir: str | Path) -> dict[str, Path]:
    """`scenario id -> file`, the config folder first, then the packaged examples."""
    found: dict[str, Path] = {}
    for directory in (Path(config_dir) / SCENARIOS_DIRNAME, EXAMPLES_DIR):
        for path in sorted(directory.glob("*.toml")):
            found.setdefault(path.stem, path)
    return found


def list_scenarios(config_dir: str | Path) -> list[tuple[str, str, Path]]:
    """`(scenario id, title, file)` for every scenario both places hold, sorted by id.

    A file that does not load is skipped and named in a warning: one bad file
    must not hide the rest of the list.
    """
    rows: list[tuple[str, str, Path]] = []
    for scenario_id, path in sorted(scenario_files(config_dir).items()):
        try:
            title = load_scenario(path).title
        except (HubError, OSError, UnicodeDecodeError) as exc:
            logger.warning("scenario file %s is invalid and was skipped: %s", path.name, exc)
            continue
        rows.append((scenario_id, title, path))
    return rows


def find_scenario(config_dir: str | Path, scenario_id: str) -> ScenarioConfig:
    """Load one scenario by id. Unknown ids are `NOT_FOUND` with the ids that exist."""
    files = scenario_files(config_dir)
    path = files.get(scenario_id) if _SCENARIO_ID_RE.fullmatch(scenario_id) else None
    if path is None:
        known = ", ".join(sorted(files)) or "none"
        raise HubError(
            HubErrorCode.NOT_FOUND,
            f"scenario {scenario_id} not found (known: {known})",
        )
    scenario = load_scenario(path)
    if scenario.id != scenario_id:
        raise HubError(
            HubErrorCode.BAD_ARGS,
            f"{path.name} holds scenario {scenario.id!r}, not {scenario_id!r}",
        )
    _require_objective_gods(scenario)
    return scenario


def _require_objective_gods(scenario: ScenarioConfig) -> None:
    """An objective god must be one of the scenario's gods (CONTRACTS.md 6.6)."""
    for objective in scenario.objectives:
        if objective.god != "*" and objective.god not in scenario.gods:
            raise HubError(
                HubErrorCode.BAD_ARGS,
                f"objective {objective.id} names god {objective.god}, which scenario "
                f"{scenario.id} does not list (gods: {', '.join(scenario.gods)})",
            )


# --- world ----------------------------------------------------------------------------------


def world_command(world: WorldSetup) -> tuple[str, dict[str, Any]]:
    """The bridge command and arguments that build the scenario world."""
    if isinstance(world, GenerateWorld):
        return "generate_world", generate_arguments(world)
    return "load_world", {"path": world.save}


def generate_arguments(world: GenerateWorld) -> dict[str, int]:
    """`generate_world` arguments: the size name picks both zone counts."""
    if world.template != GENERATE_TEMPLATE:
        raise HubError(
            HubErrorCode.BAD_ARGS,
            f"template {world.template!r} is not supported; use {GENERATE_TEMPLATE!r}",
        )
    zones = ZONE_SIZES.get(world.size)
    if zones is None:
        raise HubError(
            HubErrorCode.BAD_ARGS,
            f"size {world.size!r} is not supported; use one of {', '.join(ZONE_SIZES)}",
        )
    return {"zone_x": zones[0], "zone_y": zones[1]}


# --- objectives -----------------------------------------------------------------------------


def expand_objectives(
    scenario: ScenarioConfig,
    patrons: Mapping[str, int | None],
) -> list[BoundObjective]:
    """Bind every objective to the gods that can score it, in file and god order."""
    bound: list[BoundObjective] = []
    for objective in scenario.objectives:
        for god_id in _targets(scenario, objective):
            try:
                predicate = substitute_patron(objective.predicate, patrons.get(god_id))
            except PatronRequired:
                bound.append(
                    BoundObjective(
                        objective_id=objective.id,
                        god_id=god_id,
                        check=objective.check,
                        points=objective.points,
                        predicate=objective.predicate,
                        unscorable=NO_PATRON_REASON,
                    )
                )
                continue
            bound.append(
                BoundObjective(
                    objective_id=objective.id,
                    god_id=god_id,
                    check=objective.check,
                    points=objective.points,
                    predicate=predicate,
                )
            )
    return bound


def substitute_patron(predicate: Predicate, patron: int | None) -> Predicate:
    """`predicate` with `$patron` replaced by `patron`. Raises `PatronRequired`."""
    data = predicate.model_dump(mode="json", by_alias=True)
    if not replace_patron(data, patron):
        return predicate
    if patron is None:
        raise PatronRequired(PATRON_PLACEHOLDER)
    return Predicate.model_validate(data)


def uses_patron(predicate: Predicate) -> bool:
    """True when `predicate` still names `$patron` somewhere an id is allowed."""
    return bool(replace_patron(predicate.model_dump(mode="json", by_alias=True), None))


def replace_patron(node: Any, patron: int | None) -> int:
    """Replace `$patron` in `node` in place; return how many placeholders it held."""
    if isinstance(node, list):
        return sum(replace_patron(item, patron) for item in node)
    if not isinstance(node, dict):
        return 0
    found = 0
    for key in _COMBINATORS:
        if key in node:
            found += replace_patron(node[key], patron)
    for key in _ID_LEAVES:
        leaf = node.get(key)
        if isinstance(leaf, dict) and leaf.get("id") == PATRON_PLACEHOLDER:
            found += 1
            if patron is not None:
                leaf["id"] = patron
    event = node.get("event")
    if isinstance(event, dict) and event.get("kingdom_id") == PATRON_PLACEHOLDER:
        found += 1
        if patron is not None:
            event["kingdom_id"] = patron
    return found


def _targets(scenario: ScenarioConfig, objective: Objective) -> list[str]:
    return list(scenario.gods) if objective.god == "*" else [objective.god]
