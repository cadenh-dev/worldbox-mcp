"""`aigod shorts <episode> [--top N] [--dry-run]`: export vertical highlight clips."""

from __future__ import annotations

import argparse
import shlex
from pathlib import Path

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.commands._support import add_config_argument, fail, load_config
from aigod.core.episode import Episode
from aigod.studio.characters.store import CharacterStore
from aigod.studio.shorts.render import SHORTS_SUBDIR, export_shorts, plan_shorts
from aigod.studio.shorts.select import DEFAULT_TOP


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


def _shorts(args: argparse.Namespace) -> int:
    try:
        config = load_config(args)
        episode = _find(config.hub.episodes_dir, args.episode)
        store = CharacterStore(config.hub.data_dir)
        if args.dry_run:
            _video_info, _src_path, plan = plan_shorts(episode, store, top=args.top)
            for item in plan:
                clip = item.clip
                print(
                    f"[{clip.rank:02d}] {clip.highlight.highlight_id} "
                    f"({clip.start_rec:.3f}s..{clip.end_rec:.3f}s, {clip.duration_s:.3f}s) "
                    f"-> {item.out_path}"
                )
                print(shlex.join(item.command))
            return 0
        manifest_path, entries = export_shorts(episode, store, top=args.top)
    except HubError as exc:
        return fail(exc)

    shorts_dir = episode.path / SHORTS_SUBDIR
    for entry in entries:
        out_path = shorts_dir / entry.file
        if entry.ok:
            print(out_path)
        else:
            print(f"FAILED {out_path}: {entry.error}")
    print(manifest_path)

    if entries and all(not entry.ok for entry in entries):
        return 1
    return 0


def register(subparsers: argparse._SubParsersAction) -> None:
    """Register `shorts`."""
    parser = subparsers.add_parser(
        "shorts",
        help="cut the top highlights into 1080x1920 vertical clips with burned-in captions",
    )
    parser.add_argument("episode", help="episode id or folder")
    parser.add_argument(
        "--top",
        type=int,
        default=DEFAULT_TOP,
        help="number of top highlights to export (1..20, default: 5)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print selected ranges and ffmpeg commands without writing files",
    )
    add_config_argument(parser)
    parser.set_defaults(handler=_shorts)
