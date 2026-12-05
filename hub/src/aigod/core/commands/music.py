"""`aigod music`: print the music library and, with `--episode`, the mood timeline."""

from __future__ import annotations

import argparse
from pathlib import Path

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.commands._support import add_config_argument, fail, load_config
from aigod.core.episode import Episode
from aigod.studio.music.library import MusicLibrary
from aigod.studio.music.report import format_library, format_mood_timeline


def _find(episodes_dir: str, name: str) -> Episode:
    """The episode named by id or folder path."""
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


def _music(args: argparse.Namespace) -> int:
    try:
        config = load_config(args)
        library = MusicLibrary(config.hub.data_dir)
        lines = format_library(library)
        if args.episode is not None:
            episode = _find(config.hub.episodes_dir, args.episode)
            lines.append("")
            lines.extend(format_mood_timeline(episode))
    except HubError as exc:
        return fail(exc)
    print("\n".join(lines))
    return 0


def register(subparsers: argparse._SubParsersAction) -> None:
    """Register `music`."""
    parser = subparsers.add_parser(
        "music",
        help="print the music library (with --episode also that episode's mood timeline)",
    )
    parser.add_argument(
        "--episode",
        default=None,
        metavar="<id|folder>",
        help="also print the mood timeline from this episode's music cues",
    )
    add_config_argument(parser)
    parser.set_defaults(handler=_music)
