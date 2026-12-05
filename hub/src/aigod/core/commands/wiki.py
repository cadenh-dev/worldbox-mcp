"""`aigod wiki snapshot|build <episode>`: capture world state or export static wiki."""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from aigod.bridge.client import HubBridgeClient
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.commands._support import add_config_argument, fail, load_config
from aigod.core.episode import Episode
from aigod.lore.wiki.build import build_wiki, plan_wiki
from aigod.lore.wiki.snapshot import take_world_final


def _wiki_help(args: argparse.Namespace) -> int:
    args.wiki_parser.print_help()
    return 0


def _find(episodes_dir: str, name: str) -> Episode:
    """Resolve an episode by id or folder path."""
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


async def _run_snapshot(config, episode: Episode) -> Path:
    async with HubBridgeClient(config) as bridge:
        return await take_world_final(bridge, episode)


def _snapshot(args: argparse.Namespace) -> int:
    try:
        config = load_config(args)
        episode = _find(config.hub.episodes_dir, args.episode)
        path = asyncio.run(_run_snapshot(config, episode))
    except HubError as exc:
        return fail(exc)
    except Exception as exc:
        return fail(HubError(HubErrorCode.INTERNAL, f"wiki snapshot failed: {exc}"))
    print(path)
    return 0


def _build(args: argparse.Namespace) -> int:
    try:
        config = load_config(args)
        episode = _find(config.hub.episodes_dir, args.episode)
        out_dir = Path(args.out) if args.out else None
        stats_path = Path(config.game.stats_db)
        data_dir = Path(config.hub.data_dir)
        if args.dry_run:
            _data, _files, report = plan_wiki(
                episode,
                out_dir=out_dir,
                stats_path=stats_path,
                data_dir=data_dir,
            )
            for page in report.pages:
                print(page)
            print(f"{len(report.pages)} pages -> {report.out_dir}")
            if report.skipped:
                skipped_text = ", ".join(f"{k}={v}" for k, v in sorted(report.skipped.items()))
                print(f"skipped: {skipped_text}")
            for warning in report.warnings:
                print(f"warning: {warning}", file=sys.stderr)
            return 0
        report = build_wiki(
            episode,
            out_dir=out_dir,
            stats_path=stats_path,
            data_dir=data_dir,
        )
    except HubError as exc:
        return fail(exc)
    except Exception as exc:
        return fail(HubError(HubErrorCode.INTERNAL, f"wiki build failed: {exc}"))

    print(report.out_dir)
    print(f"{len(report.pages)} pages")
    if report.skipped:
        skipped_text = ", ".join(f"{k}={v}" for k, v in sorted(report.skipped.items()))
        print(f"skipped: {skipped_text}")
    for warning in report.warnings:
        print(f"warning: {warning}", file=sys.stderr)
    return 0


def register(subparsers: argparse._SubParsersAction) -> None:
    """Register `wiki snapshot` and `wiki build`."""
    parser = subparsers.add_parser(
        "wiki",
        help="snapshot end-of-episode world state and build the static HTML wiki",
    )
    parser.set_defaults(handler=_wiki_help, wiki_parser=parser)
    commands = parser.add_subparsers(dest="wiki_command")

    snap = commands.add_parser("snapshot", help="capture world_final.json from the live bridge")
    snap.add_argument("episode", help="episode id or folder")
    add_config_argument(snap)
    snap.set_defaults(handler=_snapshot)

    build = commands.add_parser("build", help="export the static HTML wiki folder")
    build.add_argument("episode", help="episode id or folder")
    build.add_argument(
        "--out",
        default=None,
        help="output folder (default: episodes/<id>/exports/wiki/)",
    )
    build.add_argument(
        "--dry-run",
        action="store_true",
        help="print the page list and counts without writing files",
    )
    add_config_argument(build)
    build.set_defaults(handler=_build)
