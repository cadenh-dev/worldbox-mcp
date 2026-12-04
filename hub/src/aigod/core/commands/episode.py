"""`aigod episode`."""

from __future__ import annotations

import argparse
from pathlib import Path

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.commands._support import add_config_argument, fail, load_config
from aigod.core.episode import Episode


def _episode_help(args: argparse.Namespace) -> int:
    args.episode_parser.print_help()
    return 0


def _new(args: argparse.Namespace) -> int:
    try:
        config = load_config(args)
        episode = Episode.create(config.hub.episodes_dir, args.slug, args.scenario_id)
    except HubError as exc:
        return fail(exc)
    print(episode.record.episode_id)
    print(episode.path)
    return 0


def _list(args: argparse.Namespace) -> int:
    try:
        config = load_config(args)
        episodes = Episode.list(config.hub.episodes_dir)
    except HubError as exc:
        return fail(exc)
    for episode in episodes:
        print(episode.record.episode_id)
    return 0


def _show(args: argparse.Namespace) -> int:
    try:
        config = load_config(args)
        episode = _find(config.hub.episodes_dir, args.episode_id)
    except HubError as exc:
        return fail(exc)
    print(episode.record.model_dump_json(indent=2))
    return 0


def _find(episodes_dir: str, name: str) -> Episode:
    candidate = Path(name)
    if candidate.is_dir() and (candidate / "episode.json").is_file():
        return Episode.open(candidate)
    folder = Path(episodes_dir) / name
    if folder.is_dir() and (folder / "episode.json").is_file():
        return Episode.open(folder)
    for episode in Episode.list(episodes_dir):
        if episode.record.episode_id == name:
            return episode
    raise HubError(HubErrorCode.NOT_FOUND, f"episode not found: {name}")


def register(subparsers: argparse._SubParsersAction) -> None:
    """Register `episode new|list|show`."""
    parser = subparsers.add_parser("episode", help="create and inspect episode folders")
    parser.set_defaults(handler=_episode_help, episode_parser=parser)
    commands = parser.add_subparsers(dest="episode_command")

    new = commands.add_parser("new", help="create an episode folder")
    new.add_argument("--slug", required=True, help="short name used in the episode id")
    new.add_argument("--scenario-id", default=None, help="scenario id stored in episode.json")
    add_config_argument(new)
    new.set_defaults(handler=_new)

    listing = commands.add_parser("list", help="list episode ids")
    add_config_argument(listing)
    listing.set_defaults(handler=_list)

    show = commands.add_parser("show", help="print one episode.json")
    show.add_argument("episode_id", help="episode id or folder")
    add_config_argument(show)
    show.set_defaults(handler=_show)
