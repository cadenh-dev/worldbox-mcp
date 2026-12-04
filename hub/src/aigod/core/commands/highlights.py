"""`aigod highlights <episode_id>`: write `exports/highlights.json`."""

from __future__ import annotations

import argparse
from pathlib import Path

from aigod.contracts.config import HubConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.commands._support import add_config_argument, fail, load_config
from aigod.core.episode import Episode
from aigod.highlights.build import build_highlights
from aigod.highlights.scoring import PopulationDrop, reader_population_drop
from aigod.highlights.store import read_events, write_highlights
from aigod.stats.reader import StatsReader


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


def _stats(config: HubConfig) -> tuple[StatsReader | None, PopulationDrop | None]:
    """A stats reader and its drop lookup, or (None, None) without a database.

    `game.stats_db` may be `"auto"` or a path that does not exist yet (a
    fresh machine). Highlights still work: they just carry no shock bonus.
    """
    path = Path(config.game.stats_db)
    if not path.is_file():
        return None, None
    reader = StatsReader(path)
    return reader, reader_population_drop(reader)


def _highlights(args: argparse.Namespace) -> int:
    reader: StatsReader | None = None
    try:
        config = load_config(args)
        episode = _find(config.hub.episodes_dir, args.episode_id)
        reader, population = _stats(config)
        items = build_highlights(read_events(episode.path), population=population)
        target = write_highlights(episode.path, items)
    except HubError as exc:
        return fail(exc)
    finally:
        if reader is not None:
            reader.close()
    print(target)
    print(f"{len(items)} highlights")
    return 0


def register(subparsers: argparse._SubParsersAction) -> None:
    """Register `highlights`."""
    parser = subparsers.add_parser(
        "highlights",
        help="score an episode's dramatic moments into exports/highlights.json",
    )
    parser.add_argument("episode_id", help="episode id or folder")
    add_config_argument(parser)
    parser.set_defaults(handler=_highlights)
