"""`aigod dev fake-hub` serves the overlay without the game."""

from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

from aigod.contracts.errors import HubError
from aigod.core.commands._support import add_config_argument, fail, load_config


def _dev_help(args: argparse.Namespace) -> int:
    args.dev_parser.print_help()
    return 0


def _fake_hub(args: argparse.Namespace) -> int:
    if not math.isfinite(args.speed) or args.speed <= 0:
        print("speed must be a positive number", file=sys.stderr)
        return 2
    try:
        config = load_config(args)
        schedule = None
        if args.replay:
            from aigod.overlay.replay import load_replay

            schedule = load_replay(Path(args.replay))
    except HubError as exc:
        return fail(exc)
    from aigod.overlay.fakehub import serve_fake_hub

    serve_fake_hub(config, schedule, args.speed, loop=args.loop)
    return 0


def register(subparsers: argparse._SubParsersAction) -> None:
    """Register `dev fake-hub`."""
    parser = subparsers.add_parser("dev", help="development helpers")
    parser.set_defaults(handler=_dev_help, dev_parser=parser)
    commands = parser.add_subparsers(dest="dev_command")

    fake = commands.add_parser(
        "fake-hub",
        help="serve the overlay pages and optionally replay a JSONL file",
    )
    fake.add_argument("--replay", default=None, help="events or cues JSONL to play")
    fake.add_argument(
        "--speed",
        type=float,
        default=1.0,
        help="replay speed (1 is realtime, 4 is four times faster)",
    )
    fake.add_argument(
        "--loop",
        action="store_true",
        default=False,
        help="repeat the replay until stopped",
    )
    add_config_argument(fake)
    fake.set_defaults(handler=_fake_hub)
