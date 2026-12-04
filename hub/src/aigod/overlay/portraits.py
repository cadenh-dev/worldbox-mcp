"""Read-only portrait route and URL helpers for `data/gods/<god_id>/portraits/`."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from pathlib import Path

from starlette.requests import Request
from starlette.responses import FileResponse, Response
from starlette.routing import BaseRoute, Route

from aigod.contracts.common import GOD_ID_RE, Emotion, check_god_id
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.studio import CharacterSheet

PORTRAIT_URL_PREFIX = "/portraits"
_PORTRAIT_FILENAMES: dict[str, Emotion] = {f"{emotion.value}.png": emotion for emotion in Emotion}


def portrait_url(god_id: str, emotion: Emotion | str) -> str:
    """Return `/portraits/<god_id>/<emotion>.png` after validating both parts."""
    try:
        valid_god = check_god_id(god_id)
        valid_emotion = Emotion(emotion)
    except ValueError as exc:
        raise HubError(HubErrorCode.BAD_ARGS, str(exc)) from exc
    return f"{PORTRAIT_URL_PREFIX}/{valid_god}/{valid_emotion.value}.png"


def portrait_urls_for_sheet(
    sheet: CharacterSheet,
    *,
    data_dir: str | Path | None = None,
) -> dict[Emotion, str]:
    """Map emotions on `sheet.portraits` to `/portraits/<god_id>/<emotion>.png`."""
    return _build_portrait_urls(sheet.god_id, sheet.portraits, data_dir=data_dir)


def portrait_urls_for_god(
    god_id: str,
    data_dir: str | Path,
    portraits: Mapping[Emotion | str, str] | None = None,
) -> dict[Emotion, str]:
    """Return `/portraits/<god_id>/<emotion>.png` for existing portrait files."""
    candidates: Mapping[Emotion | str, str] = (
        {emotion: f"portraits/{emotion.value}.png" for emotion in Emotion}
        if portraits is None
        else portraits
    )
    return _build_portrait_urls(god_id, candidates, data_dir=data_dir)


def safe_portrait_path(data_dir: str | Path, god_id: str, filename: str) -> Path | None:
    """Return `data/gods/<god_id>/portraits/<emotion>.png` if valid and present.

    Blocks path traversal, backslashes, drive letters, UNC paths, encoded or
    nested paths, non-portrait files, and symlinks leaving the portraits folder.
    """
    if not isinstance(god_id, str) or GOD_ID_RE.fullmatch(god_id) is None:
        return None
    if not _is_safe_portrait_filename(filename):
        return None
    base = Path(data_dir)
    gods_root = (base / "gods").resolve()
    expected_dir = gods_root / god_id / "portraits"
    portraits_root = expected_dir.resolve()
    if portraits_root != expected_dir:
        return None
    try:
        portraits_root.relative_to(gods_root)
    except ValueError:
        return None
    candidate = (portraits_root / filename).resolve()
    try:
        candidate.relative_to(portraits_root)
    except ValueError:
        return None
    if not candidate.is_file():
        return None
    return candidate


def make_portrait_routes(data_dir: str | Path) -> list[BaseRoute]:
    """Build the read-only `/portraits/<god_id>/<emotion>.png` route."""

    async def portrait_endpoint(request: Request) -> Response:
        god_id = str(request.path_params["god_id"])
        filename = str(request.path_params["file_path"])
        found = await asyncio.to_thread(safe_portrait_path, data_dir, god_id, filename)
        if found is None:
            return Response(status_code=404)
        try:
            stat = await asyncio.to_thread(found.stat)
        except FileNotFoundError:
            return Response(status_code=404)
        headers = {"Cache-Control": "no-cache"}
        response = FileResponse(found, media_type="image/png", stat_result=stat, headers=headers)
        etag = response.headers["etag"]
        validators = request.headers.get("if-none-match", "").split(",")
        if any(tag.strip().removeprefix("W/") in {"*", etag} for tag in validators):
            return Response(status_code=304, headers={**headers, "ETag": etag})
        return response

    return [
        Route("/portraits/{god_id}/{file_path:path}", portrait_endpoint, methods=["GET"]),
    ]


def _is_safe_portrait_filename(filename: object) -> bool:
    if not isinstance(filename, str) or filename == "":
        return False
    if any(ord(char) < 32 for char in filename):
        return False
    if any(token in filename for token in ("/", "\\", ":", "..")):
        return False
    return filename in _PORTRAIT_FILENAMES


def _build_portrait_urls(
    god_id: str,
    portraits: Mapping[Emotion | str, str],
    *,
    data_dir: str | Path | None,
) -> dict[Emotion, str]:
    try:
        valid_god = check_god_id(god_id)
    except ValueError as exc:
        raise HubError(HubErrorCode.BAD_ARGS, str(exc)) from exc
    urls: dict[Emotion, str] = {}
    for raw_emotion in portraits:
        try:
            emotion = Emotion(raw_emotion)
        except ValueError:
            continue
        if data_dir is not None:
            found = safe_portrait_path(data_dir, valid_god, f"{emotion.value}.png")
            if found is None:
                continue
        urls[emotion] = f"{PORTRAIT_URL_PREFIX}/{valid_god}/{emotion.value}.png"
    return urls
