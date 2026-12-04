"""Websocket, static pages, component list, and episode media."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Mapping
from pathlib import Path

from pydantic import ValidationError
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import BaseRoute, Mount, Route, WebSocketRoute
from starlette.staticfiles import StaticFiles
from starlette.websockets import WebSocket

from aigod.contracts.overlay import HelloMessage, OverlayMessage
from aigod.overlay.media import safe_media_path
from aigod.overlay.portraits import make_portrait_routes
from aigod.overlay.sink import OverlayHub
from aigod.overlay.tokens import accepted_token

UNAUTHORIZED_CLOSE = 4401
HELLO_TIMEOUT_S = 10.0
_COMPONENT_JS = re.compile(r"^[A-Za-z0-9_-]+\.js$")


def make_routes(
    hub: OverlayHub,
    *,
    static_root: Path,
    episodes_dir: str | Path,
    data_dir: str | Path | None = None,
    environ: Mapping[str, str] | None = None,
    hello_timeout_s: float = HELLO_TIMEOUT_S,
) -> list[BaseRoute]:
    """Routes the overlay service appends to `http_routes`.

    `/overlay/components/` is registered before the static mount so the JSON
    list is not replaced by a directory index.
    """
    pages = static_root
    components = pages / "overlay" / "components"

    async def websocket_endpoint(websocket: WebSocket) -> None:
        await _serve_socket(websocket, hub, environ, hello_timeout_s=hello_timeout_s)

    async def components_endpoint(_request: Request) -> JSONResponse:
        names = await asyncio.to_thread(component_scripts, components)
        return JSONResponse(names, headers={"Cache-Control": "no-store"})

    async def media_endpoint(request: Request) -> Response:
        episode_id = str(request.path_params["episode_id"])
        relative = str(request.path_params["file_path"])
        found = await asyncio.to_thread(safe_media_path, episodes_dir, episode_id, relative)
        if found is None:
            return Response(status_code=404)
        return FileResponse(found)

    routes: list[BaseRoute] = [
        WebSocketRoute("/ws", websocket_endpoint),
        Route("/overlay/components", components_endpoint, methods=["GET"]),
        Route("/overlay/components/", components_endpoint, methods=["GET"]),
        Route("/media/{episode_id}/{file_path:path}", media_endpoint, methods=["GET"]),
    ]
    if data_dir is not None:
        routes.extend(make_portrait_routes(data_dir))
    routes.extend(
        [
            Mount("/overlay", app=StaticFiles(directory=pages / "overlay", html=True)),
            Mount("/dashboard", app=StaticFiles(directory=pages / "dashboard", html=True)),
            Mount("/tree", app=StaticFiles(directory=pages / "tree", html=True)),
            Mount("/shared", app=StaticFiles(directory=pages / "shared", html=False)),
        ]
    )
    return routes


def component_scripts(components_dir: Path) -> list[str]:
    """File names of `overlay/overlay/components/*.js`, sorted."""
    if not components_dir.is_dir():
        return []
    names = [
        path.name
        for path in components_dir.iterdir()
        if path.is_file() and _COMPONENT_JS.fullmatch(path.name)
    ]
    return sorted(names)


async def _serve_socket(
    websocket: WebSocket,
    hub: OverlayHub,
    environ: Mapping[str, str] | None,
    *,
    hello_timeout_s: float = HELLO_TIMEOUT_S,
) -> None:
    await websocket.accept()
    try:
        hello = await asyncio.wait_for(_read_hello(websocket), timeout=hello_timeout_s)
    except TimeoutError:
        hello = None
    if hello is None or not accepted_token(hello.token, page=hello.page, environ=environ):
        await _close_unauthorized(websocket)
        return
    await hub.attach(websocket, hello.page)
    try:
        while True:
            incoming = await websocket.receive()
            if incoming["type"] == "websocket.disconnect":
                break
    except asyncio.CancelledError:
        raise
    except Exception:
        return
    finally:
        await hub.detach(websocket)


async def _read_hello(websocket: WebSocket) -> HelloMessage | None:
    try:
        payload = await websocket.receive_json()
    except asyncio.CancelledError:
        raise
    except Exception:
        return None
    return parse_hello(payload)


def parse_hello(payload: object) -> HelloMessage | None:
    """Return a `hello`, or None when the first message is anything else."""
    if not isinstance(payload, dict):
        return None
    try:
        message = OverlayMessage.model_validate(payload)
    except ValidationError:
        return None
    if not isinstance(message.root, HelloMessage):
        return None
    return message.root


async def _close_unauthorized(websocket: WebSocket) -> None:
    try:
        await websocket.close(code=UNAUTHORIZED_CLOSE)
    except asyncio.CancelledError:
        raise
    except Exception:
        return
