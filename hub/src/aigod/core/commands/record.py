"""`aigod record start|stop|status|recover`.

The hub never starts OBS; the human does, with obs-websocket v5 enabled. These
commands control an episode's recording and print what happened. `stop` also
finishes the cue log with the final `rec_time` (the p01 contract).
"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from typing import Any

from aigod.contracts.config import HubConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.commands._support import add_config_argument, fail, load_config
from aigod.core.episode import Episode
from aigod.studio.cues import CueLog, EpisodeClock
from aigod.studio.obs import ObsController, make_controller


def build_controller(config: HubConfig, episode: Episode) -> ObsController:
    """The OBS controller for `episode`. Tests replace this with a FakeObs one."""
    clock = EpisodeClock(episode)
    return make_controller(config, clock, episode, cue_log=CueLog(clock, episode))


def _record_help(args: argparse.Namespace) -> int:
    args.record_parser.print_help()
    return 0


def _start(args: argparse.Namespace) -> int:
    try:
        config = load_config(args)
        episode = _open_episode(config.hub.episodes_dir, args.episode)
        controller = build_controller(config, episode)
        asyncio.run(_run_start(controller))
    except HubError as exc:
        return fail(exc)
    print(f"recording started for {episode.record.episode_id}")
    return 0


def _stop(args: argparse.Namespace) -> int:
    try:
        config = load_config(args)
        episode = _open_episode(config.hub.episodes_dir, args.episode)
        controller = build_controller(config, episode)
        path = asyncio.run(_run_stop(controller))
    except HubError as exc:
        return fail(exc)
    print(path)
    return 0


def _status(args: argparse.Namespace) -> int:
    try:
        config = load_config(args)
        episode = _open_episode(config.hub.episodes_dir, args.episode)
        controller = build_controller(config, episode)
        try:
            obs = asyncio.run(_run_status(controller))
        except HubError as exc:
            obs = {"error": str(exc)}
    except HubError as exc:
        return fail(exc)
    report = {
        "episode_id": episode.record.episode_id,
        "recording": episode.record.recording.model_dump(mode="json"),
        "obs": obs,
    }
    print(json.dumps(report, indent=2))
    return 1 if "error" in obs else 0


def _recover(args: argparse.Namespace) -> int:
    try:
        config = load_config(args)
        episode = _open_episode(config.hub.episodes_dir, args.episode)
        controller = build_controller(config, episode)
        result = asyncio.run(_run_recover(controller))
    except HubError as exc:
        return fail(exc)
    print(json.dumps(result, indent=2))
    return 0


async def _run_start(controller: ObsController) -> None:
    try:
        await controller.start_record()
    finally:
        await controller.close()


async def _run_stop(controller: ObsController) -> Path:
    try:
        return await controller.stop_record()
    finally:
        await controller.close()


async def _run_status(controller: ObsController) -> dict[str, Any]:
    try:
        status = await controller.record_status()
        try:
            status["scene"] = await controller.current_scene()
        except HubError:
            status["scene"] = None
        return status
    finally:
        await controller.close()


async def _run_recover(controller: ObsController) -> dict[str, Any]:
    try:
        return await controller.recover()
    finally:
        await controller.close()


def _open_episode(episodes_dir: str, name: str | None) -> Episode:
    """The episode `name` selects, or the newest episode under `episodes_dir`."""
    if name is not None:
        folder = Path(name)
        if (folder / "episode.json").is_file():
            return Episode.open(folder)
        candidate = Path(episodes_dir) / name
        if (candidate / "episode.json").is_file():
            return Episode.open(candidate)
        for episode in Episode.list(episodes_dir):
            if episode.record.episode_id == name:
                return episode
        raise HubError(HubErrorCode.NOT_FOUND, f"episode not found: {name}")
    episodes = Episode.list(episodes_dir)
    if not episodes:
        raise HubError(
            HubErrorCode.NOT_FOUND,
            f"no episodes in {episodes_dir}; run `aigod episode new --slug <slug>` first",
        )
    return episodes[-1]


def _add_episode_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--episode",
        default=None,
        help="episode id or folder (default: the newest episode)",
    )


def register(subparsers: argparse._SubParsersAction) -> None:
    """Register `record start|stop|status|recover`."""
    parser = subparsers.add_parser("record", help="control OBS recording for an episode")
    parser.set_defaults(handler=_record_help, record_parser=parser)
    commands = parser.add_subparsers(dest="record_command")

    start = commands.add_parser("start", help="start OBS recording and the episode clock")
    _add_episode_argument(start)
    add_config_argument(start)
    start.set_defaults(handler=_start)

    stop = commands.add_parser("stop", help="stop OBS recording and finish the cue log")
    _add_episode_argument(stop)
    add_config_argument(stop)
    stop.set_defaults(handler=_stop)

    status = commands.add_parser("status", help="print the episode and OBS recording state")
    _add_episode_argument(status)
    add_config_argument(status)
    status.set_defaults(handler=_status)

    recover = commands.add_parser(
        "recover",
        help="after a hub restart: rebuild the clock or mark the recording interrupted",
    )
    _add_episode_argument(recover)
    add_config_argument(recover)
    recover.set_defaults(handler=_recover)
