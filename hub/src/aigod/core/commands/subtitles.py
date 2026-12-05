"""`aigod subtitles <episode>`: export speech cues as `.srt` and `.vtt`."""

from __future__ import annotations

import argparse
from pathlib import Path

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.commands._support import add_config_argument, fail, load_config
from aigod.core.episode import Episode
from aigod.studio.characters.store import CharacterStore
from aigod.studio.subtitles.export import export_episode

FORMATS: tuple[str, ...] = ("srt", "vtt", "both")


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


def _subtitles(args: argparse.Namespace) -> int:
    try:
        config = load_config(args)
        episode = _find(config.hub.episodes_dir, args.episode)
        store = CharacterStore(config.hub.data_dir)
        result = export_episode(episode, store, formats=args.format)
    except HubError as exc:
        return fail(exc)
    for path in result.paths:
        print(path)
    if result.speech_cues == 0:
        print(f"no speech cues in {episode.record.episode_id}; wrote empty subtitle files")
    else:
        print(f"{result.subtitle_count} subtitles from {result.speech_cues} speech cues")
    return 0


def register(subparsers: argparse._SubParsersAction) -> None:
    """Register `subtitles`."""
    parser = subparsers.add_parser(
        "subtitles",
        help="export an episode's speech cues as exports/subtitles.srt and .vtt",
    )
    parser.add_argument("episode", help="episode id or folder")
    parser.add_argument(
        "--format",
        choices=FORMATS,
        default="both",
        help="which file to write (default: both)",
    )
    add_config_argument(parser)
    parser.set_defaults(handler=_subtitles)
