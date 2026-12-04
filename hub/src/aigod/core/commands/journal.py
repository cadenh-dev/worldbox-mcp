"""`aigod journal`."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from aigod.contracts.common import check_god_id
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.commands._support import (
    add_config_argument,
    fail,
    load_config,
    load_config_and_dir,
)
from aigod.core.config import load_gods
from aigod.core.episode import Episode
from aigod.gods.registry import GodRegistry
from aigod.memory.journal.service import JOURNAL_ROLES
from aigod.memory.journal.store import JournalStore, validate_tag
from aigod.memory.journal.summary import summarize_episode

_MAX_SHOW_LIMIT = 50


def _journal_help(args: argparse.Namespace) -> int:
    args.journal_parser.print_help()
    return 0


def _resolve_data_dir(args: argparse.Namespace) -> Path:
    if args.data_dir is not None:
        return Path(args.data_dir)
    return Path(load_config(args).hub.data_dir)


def _find_episode(episodes_dir: str | Path, name: str) -> Episode:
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


def _show(args: argparse.Namespace) -> int:
    try:
        if args.limit < 1 or args.limit > _MAX_SHOW_LIMIT:
            raise HubError(
                HubErrorCode.BAD_ARGS,
                f"limit must be between 1 and {_MAX_SHOW_LIMIT}",
            )
        if args.tag is not None:
            try:
                validate_tag(args.tag)
            except ValueError as exc:
                raise HubError(HubErrorCode.BAD_ARGS, str(exc)) from exc

        store = JournalStore(_resolve_data_dir(args))
        has_journal = store.journal_path(args.god_id).is_file()
        has_summary = store.summary_path(args.god_id).is_file()
        if not has_journal and not has_summary:
            raise HubError(
                HubErrorCode.NOT_FOUND,
                f"journal not found for god: {args.god_id}",
            )
        entries, total = store.read(args.god_id, limit=args.limit, offset=0, tag=args.tag)
        summary = store.summary_text(args.god_id)
    except HubError as exc:
        return fail(exc)

    payload = {
        "god_id": args.god_id,
        "summary": summary,
        "entries": [entry.model_dump(mode="json") for entry in entries],
        "total": total,
        "has_more": len(entries) < total,
    }
    print(json.dumps(payload, indent=2, ensure_ascii=True))
    return 0


def _summarize(args: argparse.Namespace) -> int:
    try:
        config_dir, config = load_config_and_dir(args)
        episode = _find_episode(config.hub.episodes_dir, args.episode)
        if args.god is not None:
            try:
                check_god_id(args.god)
            except ValueError as exc:
                raise HubError(HubErrorCode.BAD_ARGS, str(exc)) from exc
            targets = [args.god]
        else:
            gods_file = load_gods(config_dir / "gods.toml")
            registry = GodRegistry(gods_file)
            targets = [
                identity.god_id
                for identity in registry.identities()
                if identity.role in JOURNAL_ROLES and registry.is_enabled(identity.god_id)
            ]

        data_dir = Path(args.data_dir) if args.data_dir is not None else Path(config.hub.data_dir)
        store = JournalStore(data_dir)
        asyncio.run(_summarize_all(episode.path, targets, store))
    except HubError as exc:
        return fail(exc)

    for god_id in targets:
        print(f"{god_id}: {store.summary_path(god_id)}")
    return 0


async def _summarize_all(episode_dir: Path, targets: list[str], store: JournalStore) -> None:
    for god_id in targets:
        await summarize_episode(episode_dir, god_id, store)


def register(subparsers: argparse._SubParsersAction) -> None:
    """Register `journal show|summarize`."""
    parser = subparsers.add_parser("journal", help="inspect and summarize god journals")
    parser.set_defaults(handler=_journal_help, journal_parser=parser)
    commands = parser.add_subparsers(dest="journal_command")

    show = commands.add_parser("show", help="print a god's journal entries and summary")
    show.add_argument("god_id", help="god id")
    show.add_argument("--limit", type=int, default=10, help="maximum entries to show (1-50)")
    show.add_argument("--tag", default=None, help="filter entries by tag")
    show.add_argument("--data-dir", default=None, help="override data directory from hub.toml")
    add_config_argument(show)
    show.set_defaults(handler=_show)

    summarize = commands.add_parser("summarize", help="summarize an episode into summary.md")
    summarize.add_argument("episode", help="episode id or folder")
    summarize.add_argument("--god", default=None, help="single god id to summarize")
    summarize.add_argument("--data-dir", default=None, help="override data directory from hub.toml")
    add_config_argument(summarize)
    summarize.set_defaults(handler=_summarize)
