"""`aigod character`."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.commands._support import add_config_argument, fail, load_config
from aigod.studio.characters.store import CharacterStore


def _character_help(args: argparse.Namespace) -> int:
    args.character_parser.print_help()
    return 0


def _resolve_data_dir(args: argparse.Namespace) -> Path:
    if args.data_dir is not None:
        return Path(args.data_dir)
    return Path(load_config(args).hub.data_dir)


def _confirm_reset(god_id: str) -> bool:
    try:
        answer = input(f"Archive character folder for '{god_id}'? [y/N] ").strip().lower()
    except EOFError:
        return False
    return answer in {"y", "yes"}


def _show(args: argparse.Namespace) -> int:
    try:
        store = CharacterStore(_resolve_data_dir(args))
        sheet = store.get(args.god_id)
        if sheet is None:
            raise HubError(HubErrorCode.NOT_FOUND, f"character not found for god: {args.god_id}")
    except HubError as exc:
        return fail(exc)
    print(json.dumps(sheet.model_dump(mode="json"), indent=2, ensure_ascii=True))
    return 0


def _reset(args: argparse.Namespace) -> int:
    try:
        store = CharacterStore(_resolve_data_dir(args))
        god_dir = store.god_dir(args.god_id)
        if not god_dir.exists():
            raise HubError(
                HubErrorCode.NOT_FOUND,
                f"character folder not found for god: {args.god_id}",
            )
        if not args.yes and not _confirm_reset(args.god_id):
            print("Cancelled.")
            return 1
        archived = store.archive(args.god_id)
    except HubError as exc:
        return fail(exc)
    except PermissionError:
        return fail(
            HubError(
                HubErrorCode.INTERNAL,
                f"could not archive character folder for {args.god_id}: "
                "close programs using the folder",
            )
        )
    print(archived)
    return 0


def register(subparsers: argparse._SubParsersAction) -> None:
    """Register `character show|reset`."""
    parser = subparsers.add_parser("character", help="inspect and reset god character sheets")
    parser.set_defaults(handler=_character_help, character_parser=parser)
    commands = parser.add_subparsers(dest="character_command")

    show = commands.add_parser("show", help="print a god's character.json")
    show.add_argument("god_id", help="god id")
    show.add_argument("--data-dir", default=None, help="override data directory from hub.toml")
    add_config_argument(show)
    show.set_defaults(handler=_show)

    reset = commands.add_parser("reset", help="archive a god's character folder")
    reset.add_argument("god_id", help="god id")
    reset.add_argument("--data-dir", default=None, help="override data directory from hub.toml")
    reset.add_argument("-y", "--yes", action="store_true", help="skip confirmation prompt")
    add_config_argument(reset)
    reset.set_defaults(handler=_reset)
