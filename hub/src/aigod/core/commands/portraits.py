"""`aigod portraits <god_id> [--force]`."""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.commands._support import add_config_argument, fail, load_config
from aigod.studio.characters.store import CharacterStore
from aigod.studio.images import (
    DEFAULT_PORTRAIT_STYLE,
    PORTRAIT_EMOTIONS,
    create_image_backend,
    ensure_portraits,
)


def _resolve_inputs(args: argparse.Namespace) -> tuple[Path, Path, str, str | None]:
    has_all_overrides = (
        args.data_dir is not None and args.episodes_dir is not None and args.backend is not None
    )
    if args.config_dir is not None or not has_all_overrides:
        config = load_config(args)
        data_dir = Path(args.data_dir) if args.data_dir is not None else Path(config.hub.data_dir)
        episodes_dir = (
            Path(args.episodes_dir)
            if args.episodes_dir is not None
            else Path(config.hub.episodes_dir)
        )
        backend_name = args.backend if args.backend is not None else config.images.backend
        model = args.model if args.model is not None else config.images.model
        return data_dir, episodes_dir, backend_name, model

    return (
        Path(args.data_dir),
        Path(args.episodes_dir),
        args.backend,
        args.model,
    )


def _portraits(args: argparse.Namespace) -> int:
    try:
        data_dir, episodes_dir, backend_name, model = _resolve_inputs(args)
        store = CharacterStore(data_dir)
        sheet = store.get(args.god_id)
        if sheet is None:
            raise HubError(HubErrorCode.NOT_FOUND, f"character not found for god: {args.god_id}")
        backend = create_image_backend(
            backend_name,
            data_dir=data_dir,
            model=model,
        )
        updated = asyncio.run(
            ensure_portraits(
                sheet,
                backend,
                args.style,
                store=store,
                episodes_dir=episodes_dir,
                force=args.force,
                seed=args.seed,
            )
        )
    except HubError as exc:
        return fail(exc)
    except OSError as exc:
        return fail(
            HubError(
                HubErrorCode.INTERNAL,
                f"could not read or write portrait files: {exc.strerror or exc}",
            )
        )

    god_dir = store.god_dir(updated.god_id)
    for emotion in PORTRAIT_EMOTIONS:
        rel = updated.portraits.get(emotion)
        if rel is not None:
            print(f"{emotion.value}: {god_dir / rel}")
    return 0


def register(subparsers: argparse._SubParsersAction) -> None:
    """Register `portraits <god_id> [--force] [--seed N]`."""
    parser = subparsers.add_parser("portraits", help="generate or cache god expression portraits")
    parser.add_argument("god_id", help="god id")
    parser.add_argument(
        "--force",
        action="store_true",
        help="regenerate portraits even if they exist or an episode is active",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=None,
        help="image seed for all four expressions (default: derived, or random with --force)",
    )
    parser.add_argument(
        "--style",
        default=DEFAULT_PORTRAIT_STYLE,
        help="base art style prompt (defaults to DECISIONS O-01)",
    )
    parser.add_argument("--backend", default=None, help="override [images].backend from hub.toml")
    parser.add_argument("--model", default=None, help="override image backend model")
    parser.add_argument("--data-dir", default=None, help="override data directory from hub.toml")
    parser.add_argument(
        "--episodes-dir",
        default=None,
        help="override episodes directory from hub.toml",
    )
    add_config_argument(parser)
    parser.set_defaults(handler=_portraits)
