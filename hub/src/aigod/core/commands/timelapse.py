"""`aigod timelapse render <episode> [--fps N] [--dry-run]`: build the map timelapse.

Every decade the service captured one political-map PNG into
`images/timelapse/`. This command turns them into `exports/timelapse.mp4`,
with the year burned in the corner. `--dry-run` prints the frame list and the
ffmpeg command and writes nothing, so a human can check the decades collected
so far without waiting for a render.
"""

from __future__ import annotations

import argparse
import shlex
from pathlib import Path

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.commands._support import add_config_argument, fail, load_config
from aigod.core.episode import Episode
from aigod.studio.timelapse.render import (
    DEFAULT_FPS,
    HOLD_LAST_S,
    plan_timelapse,
    render_timelapse,
)


def _timelapse_help(args: argparse.Namespace) -> int:
    args.timelapse_parser.print_help()
    return 0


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


def _render(args: argparse.Namespace) -> int:
    try:
        config = load_config(args)
        episode = _find(config.hub.episodes_dir, args.episode)
        plan = plan_timelapse(episode, fps=args.fps, hold_last_s=HOLD_LAST_S)
        if args.dry_run:
            for frame in plan.frames:
                print(f"Year {frame.year}: {frame.path}")
            print(f"{len(plan.frames)} frames -> {plan.out_path}")
            print(shlex.join(plan.command))
            return 0
        out_path = render_timelapse(episode, fps=args.fps, hold_last_s=HOLD_LAST_S)
    except HubError as exc:
        return fail(exc)

    print(f"{len(plan.frames)} frames")
    print(out_path)
    return 0


def register(subparsers: argparse._SubParsersAction) -> None:
    """Register `timelapse render`."""
    parser = subparsers.add_parser(
        "timelapse",
        help="render the political map frames captured once per decade into an MP4",
    )
    parser.set_defaults(handler=_timelapse_help, timelapse_parser=parser)
    commands = parser.add_subparsers(dest="timelapse_command")

    render = commands.add_parser("render", help="render exports/timelapse.mp4")
    render.add_argument("episode", help="episode id or folder")
    render.add_argument(
        "--fps",
        type=int,
        default=DEFAULT_FPS,
        help=f"frames per second of the timelapse (default: {DEFAULT_FPS})",
    )
    render.add_argument(
        "--dry-run",
        action="store_true",
        help="print the frames and the ffmpeg command without writing files",
    )
    add_config_argument(render)
    render.set_defaults(handler=_render)
