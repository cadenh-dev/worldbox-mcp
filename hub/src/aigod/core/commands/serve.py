"""`aigod serve`."""

from __future__ import annotations

import argparse
import sys

from aigod.contracts.errors import HubError
from aigod.core.app import run
from aigod.core.commands._support import add_config_argument, fail, load_config_and_dir
from aigod.core.episode import Episode


def _serve(args: argparse.Namespace) -> int:
    if args.episode and args.episode_slug:
        print("use either --episode or --episode-slug", file=sys.stderr)
        return 2
    try:
        config_dir, config = load_config_and_dir(args)
        episode = Episode.open(args.episode) if args.episode else None
        run(config, episode=episode, episode_slug=args.episode_slug, config_dir=config_dir)
    except HubError as exc:
        return fail(exc)
    return 0


def register(subparsers: argparse._SubParsersAction) -> None:
    """Register `serve`."""
    parser = subparsers.add_parser("serve", help="run the hub HTTP server")
    parser.add_argument("--episode", default=None, help="open this episode folder")
    parser.add_argument("--episode-slug", default=None, help="create an episode with this slug")
    add_config_argument(parser)
    parser.set_defaults(handler=_serve)
