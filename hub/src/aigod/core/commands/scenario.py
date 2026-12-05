"""`aigod scenario`: list scenario files and start an episode from one.

`run` is the only command that talks to the game. It builds the scenario world
(`generate_world` with the size's zones, or `load_world` with the save name), waits
until the world is playable, closes the startup window, sets the speed, creates the
episode with `scenario_id` (and `state.scenario_seed` for a generated world), then
serves that episode like `aigod serve --episode <folder>`.

The seed is only recorded: the game cannot apply one, and this says so in the plan.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
import time
from pathlib import Path
from typing import Any

from aigod.contracts.common import Role
from aigod.contracts.config import GenerateWorld, GodConfig, GodsFile, HubConfig, ScenarioConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.commands._support import add_config_argument, fail, load_config_and_dir
from aigod.core.config import load_gods
from aigod.core.episode import Episode
from aigod.rules.scenarios.load import find_scenario, list_scenarios, world_command

# The world needs a load-time poll: up to two minutes, once every two seconds.
WORLD_TIMEOUT_S = 120.0
POLL_INTERVAL_S = 2.0
SEED_NOTE = "the game cannot apply a seed; it is recorded in episode.json"

# Same rule as Episode.create (aigod.core.episode).
_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def _scenario_help(args: argparse.Namespace) -> int:
    args.scenario_parser.print_help()
    return 0


def _list(args: argparse.Namespace) -> int:
    try:
        config_dir, _config = load_config_and_dir(args)
        rows = list_scenarios(config_dir)
    except HubError as exc:
        return fail(exc)
    for scenario_id, title, path in rows:
        print(f"{scenario_id}\t{title}\t{path}")
    return 0


def _run(args: argparse.Namespace) -> int:
    try:
        config_dir, config = load_config_and_dir(args)
        scenario = find_scenario(config_dir, args.scenario_id)
        _check_gods(config_dir, scenario)
        command, world_args = world_command(scenario.world)
        slug = args.slug or _slug(scenario.id)
        # Check the slug before any bridge call: a bad slug must not cost the user's world.
        if _SLUG_RE.fullmatch(slug) is None:
            raise HubError(
                HubErrorCode.BAD_ARGS,
                f"bad episode slug {slug!r}: use lowercase letters, digits and single hyphens",
            )
    except HubError as exc:
        return fail(exc)
    if args.dry_run:
        print(_plan(config, config_dir, scenario, command, world_args, slug))
        return 0
    if isinstance(scenario.world, GenerateWorld):
        print(f"seed {scenario.world.seed}: {SEED_NOTE}")
    try:
        episode = asyncio.run(_prepare(config, scenario, command, world_args, slug))
    except HubError as exc:
        return fail(exc)
    print(f"episode {episode.record.episode_id}")
    print(f"serving {config.hub.host}:{config.hub.port}")
    try:
        _run_server(config, episode, config_dir)
    except HubError as exc:
        return fail(exc)
    return 0


async def _prepare(
    config: HubConfig,
    scenario: ScenarioConfig,
    command: str,
    world_args: dict[str, Any],
    slug: str,
) -> Episode:
    """Build the world through the bridge, then create the episode for it."""
    bridge = _make_client(config)
    try:
        await bridge.call(command, world_args)
        await _wait_for_world(bridge)
        await bridge.call("dismiss_window", {})
        await bridge.call("set_speed", {"speed_id": scenario.speed})
    finally:
        await _close(bridge)
    episode = Episode.create(config.hub.episodes_dir, slug, scenario.id)
    if isinstance(scenario.world, GenerateWorld):
        episode.record.state["scenario_seed"] = scenario.world.seed
        episode.save()
    return episode


async def _wait_for_world(
    bridge: Any,
    *,
    timeout_s: float | None = None,
    poll_s: float | None = None,
) -> None:
    """Poll until `aigod_ping` says the world is loaded and `list_kingdoms` has a kingdom."""
    timeout = WORLD_TIMEOUT_S if timeout_s is None else timeout_s
    pause = POLL_INTERVAL_S if poll_s is None else poll_s
    deadline = _now() + timeout
    while True:
        if await _world_ready(bridge):
            return
        if _now() >= deadline:
            raise HubError(
                HubErrorCode.INTERNAL,
                f"no playable world after {timeout:.0f} s; is the game at a save or a menu?",
            )
        await _sleep(pause)


async def _world_ready(bridge: Any) -> bool:
    try:
        ping = await bridge.call("aigod_ping", {})
        kingdoms = await bridge.call("list_kingdoms", {})
    except HubError:
        # No world yet, or the game is still loading: try again.
        return False
    if not isinstance(ping, dict) or ping.get("world_loaded") is not True:
        return False
    items = kingdoms.get("items") if isinstance(kingdoms, dict) else None
    return isinstance(items, list) and bool(items)


def _check_gods(config_dir: Path, scenario: ScenarioConfig) -> dict[str, GodConfig]:
    """Every scenario god and the director must be enabled, and no other god may be."""
    file: GodsFile = load_gods(Path(config_dir) / "gods.toml")
    entries = {entry.id: entry for entry in file.god}
    for god_id in scenario.gods:
        _require(entries, god_id, Role.god, f"god {god_id} of scenario {scenario.id}")
    if scenario.director is not None:
        _require(
            entries,
            scenario.director,
            Role.director,
            f"director {scenario.director} of scenario {scenario.id}",
        )
    for entry in file.god:
        if entry.role is Role.god and _enabled(entry) and entry.id not in scenario.gods:
            raise HubError(
                HubErrorCode.BAD_ARGS,
                f"god {entry.id} is enabled in gods.toml but scenario {scenario.id} "
                f"does not list it (gods: {', '.join(scenario.gods)})",
            )
    return entries


def _require(
    entries: dict[str, GodConfig],
    god_id: str,
    role: Role,
    what: str,
) -> None:
    entry = entries.get(god_id)
    if entry is None:
        raise HubError(HubErrorCode.BAD_ARGS, f"{what} is not in gods.toml")
    if entry.role is not role:
        raise HubError(
            HubErrorCode.BAD_ARGS,
            f"{what} has role {entry.role.value}, not {role.value}",
        )
    if not _enabled(entry):
        raise HubError(
            HubErrorCode.BAD_ARGS,
            f"{what} is disabled: {entry.token_env} is not set",
        )


def _enabled(entry: GodConfig) -> bool:
    return os.environ.get(entry.token_env, "").strip() != ""


def _plan(
    config: HubConfig,
    config_dir: Path,
    scenario: ScenarioConfig,
    command: str,
    world_args: dict[str, Any],
    slug: str,
) -> str:
    """What `run` would do, without touching the game."""
    arguments = " ".join(f"{key}={value}" for key, value in world_args.items())
    lines = [
        f"scenario  {scenario.id}: {scenario.title}",
        f"config    {config_dir}",
        f"world     {command} {arguments}",
    ]
    if isinstance(scenario.world, GenerateWorld):
        lines.append(f"seed      {scenario.world.seed} ({SEED_NOTE})")
    lines.append(f"speed     {scenario.speed}")
    lines.append(f"length    {scenario.max_years} years")
    lines.append(f"gods      {', '.join(scenario.gods)}")
    if scenario.director is not None:
        lines.append(f"director  {scenario.director}")
    lines.append(f"episode   {slug} in {config.hub.episodes_dir}")
    lines.append(f"bridge    {config.bridge.url}")
    return "\n".join(lines)


def _slug(scenario_id: str) -> str:
    """An episode slug from a scenario id: lowercase letters, digits and single hyphens."""
    slug = "".join(char if char.isalnum() else "-" for char in scenario_id.lower())
    parts = [part for part in slug.split("-") if part]
    return "-".join(parts) or "scenario"


def _make_client(config: HubConfig) -> Any:
    """The bridge client `run` uses. Tests replace this with a double."""
    from aigod.bridge.client import HubBridgeClient

    return HubBridgeClient(config)


def _run_server(config: HubConfig, episode: Episode, config_dir: Path) -> None:
    """Serve the new episode, exactly as `aigod serve --episode <folder>` does."""
    from aigod.core.app import run

    run(config, episode=episode, config_dir=config_dir)


async def _close(bridge: Any) -> None:
    close = getattr(bridge, "aclose", None)
    if callable(close):
        await close()


def _now() -> float:
    return time.monotonic()


async def _sleep(seconds: float) -> None:
    await asyncio.sleep(seconds)


def register(subparsers: argparse._SubParsersAction) -> None:
    """Register `scenario list|run`."""
    parser = subparsers.add_parser("scenario", help="start an episode from a scenario file")
    parser.set_defaults(handler=_scenario_help, scenario_parser=parser)
    commands = parser.add_subparsers(dest="scenario_command")

    listing = commands.add_parser("list", help="list scenario ids and titles")
    add_config_argument(listing)
    listing.set_defaults(handler=_list)

    run = commands.add_parser("run", help="build the scenario world, then serve its episode")
    run.add_argument(
        "scenario_id",
        help="scenario id: <config>/scenarios/<id>.toml, or a packaged example",
    )
    run.add_argument("--slug", default=None, help="episode slug (default: the scenario id)")
    run.add_argument(
        "--dry-run",
        action="store_true",
        help="validate the gods and the scenario, print the plan, touch nothing",
    )
    add_config_argument(run)
    run.set_defaults(handler=_run)
