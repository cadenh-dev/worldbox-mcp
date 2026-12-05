"""`aigod recap <episode>`: generate a "Previously on" recap script and audio."""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

from aigod.contracts.config import GodConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.commands._support import add_config_argument, fail, load_config_and_dir
from aigod.core.config import load_gods
from aigod.core.episode import Episode
from aigod.memory.journal.store import JournalStore
from aigod.studio.characters.store import CharacterStore
from aigod.studio.recaps.export import export_recap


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


def _load_gods_optional(config_dir: Path) -> list[GodConfig]:
    gods_path = config_dir / "gods.toml"
    if not gods_path.is_file():
        return []
    return load_gods(gods_path).god


def _recap(args: argparse.Namespace) -> int:
    try:
        config_dir, config = load_config_and_dir(args)
        episode = _find(config.hub.episodes_dir, args.episode)
        gods = _load_gods_optional(config_dir)
        characters = CharacterStore(config.hub.data_dir)
        journals = JournalStore(config.hub.data_dir)
        result = asyncio.run(
            export_recap(
                episode,
                characters=characters,
                journals=journals,
                tts_config=config.tts,
                gods=gods,
                engine_override=args.engine,
                no_audio=args.no_audio,
            )
        )
    except HubError as exc:
        return fail(exc)

    print(result.md_path)
    print(result.json_path)
    if result.wav_path is not None:
        print(result.wav_path)
    duration_text = f"{result.duration_s:.2f}s" if result.duration_s is not None else "no audio"
    print(f"{result.words} words, {duration_text}")
    if result.empty_facts:
        print(f"no highlights or summaries in {episode.record.episode_id}; wrote opener and closer")
    return 0


def register(subparsers: argparse._SubParsersAction) -> None:
    """Register `recap`."""
    parser = subparsers.add_parser(
        "recap",
        help='generate a "Previously on" recap script and narrator audio',
    )
    parser.add_argument("episode", help="episode id or folder")
    parser.add_argument(
        "--no-audio",
        action="store_true",
        help="write only exports/recap.md and exports/recap.json (no WAV)",
    )
    parser.add_argument(
        "--engine",
        default=None,
        help="override [tts].engine (e.g. null, kokoro, piper)",
    )
    add_config_argument(parser)
    parser.set_defaults(handler=_recap)
