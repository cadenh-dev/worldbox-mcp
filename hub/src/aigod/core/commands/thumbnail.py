"""`aigod thumbnail <episode> [--title TEXT] [--no-atlas]`."""

from __future__ import annotations

import argparse
import asyncio
import os
from pathlib import Path

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.commands._support import add_config_argument, fail, load_config_and_dir
from aigod.core.config import load_gods
from aigod.core.episode import Episode


def _find_episode(episodes_dir: str, name: str) -> Episode:
    """Return the episode named by id or folder path."""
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


def _write_atomic(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.parent / f".{target.name}.tmp"
    try:
        temporary.write_bytes(data)
        try:
            os.replace(temporary, target)
        except PermissionError as exc:
            raise HubError(HubErrorCode.INTERNAL, f"cannot replace {target}: {exc}") from exc
    finally:
        temporary.unlink(missing_ok=True)


async def _capture_and_compose(
    client,
    *,
    x: float,
    y: float,
    gods,
    title: str,
    include_atlas: bool,
) -> tuple[bytes, bytes | None]:
    from aigod.studio.thumbnails.capture import capture_atlas, capture_highlight
    from aigod.studio.thumbnails.compose import compose_thumbnail

    try:
        shot_bytes = await capture_highlight(client, x, y)
        thumbnail_bytes = await asyncio.to_thread(compose_thumbnail, shot_bytes, gods, title)
        atlas_bytes = await capture_atlas(client) if include_atlas else None
    finally:
        await client.aclose()
    return thumbnail_bytes, atlas_bytes


def _thumbnail(args: argparse.Namespace) -> int:
    from aigod.bridge.client import HubBridgeClient
    from aigod.studio.thumbnails.content import (
        choose_best_highlight,
        choose_title,
        choose_top_gods,
    )

    try:
        config_dir, config = load_config_and_dir(args)
        episode = _find_episode(config.hub.episodes_dir, args.episode)
        gods_toml = config_dir / "gods.toml"
        roster_ids = (
            {entry.id for entry in load_gods(gods_toml).god} if gods_toml.is_file() else set()
        )
        highlight = choose_best_highlight(episode.path)
        if highlight.x is None or highlight.y is None:
            raise HubError(HubErrorCode.INTERNAL, "selected highlight is missing coordinates")
        title = choose_title(highlight, args.title)
        gods = choose_top_gods(episode.path, config.hub.data_dir, roster_ids=roster_ids)

        client = HubBridgeClient(config)
        thumbnail_bytes, atlas_bytes = asyncio.run(
            _capture_and_compose(
                client,
                x=highlight.x,
                y=highlight.y,
                gods=gods,
                title=title,
                include_atlas=not args.no_atlas,
            )
        )

        images_dir = episode.path / "images"
        thumbnail_path = images_dir / "thumbnail.png"
        _write_atomic(thumbnail_path, thumbnail_bytes)
        print(thumbnail_path)

        if atlas_bytes is not None:
            atlas_path = images_dir / "atlas.png"
            _write_atomic(atlas_path, atlas_bytes)
            print(atlas_path)
    except HubError as exc:
        return fail(exc)
    except OSError as exc:
        return fail(
            HubError(
                HubErrorCode.INTERNAL,
                f"could not read or write thumbnail files: {exc.strerror or exc}",
            )
        )
    return 0


def register(subparsers: argparse._SubParsersAction) -> None:
    """Register `thumbnail <episode> [--title TEXT] [--no-atlas]`."""
    parser = subparsers.add_parser(
        "thumbnail",
        help="capture and compose an episode thumbnail and political map atlas",
    )
    parser.add_argument("episode", help="episode id or folder")
    parser.add_argument("--title", default=None, help="override thumbnail title (max 60 chars)")
    parser.add_argument(
        "--no-atlas",
        action="store_true",
        help="skip capturing images/atlas.png",
    )
    add_config_argument(parser)
    parser.set_defaults(handler=_thumbnail)
