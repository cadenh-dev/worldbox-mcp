"""Overlay server with no game bridge, for page development."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from starlette.applications import Starlette

from aigod.contracts.config import HubConfig
from aigod.overlay.paths import overlay_static_root
from aigod.overlay.replay import Scheduled, play
from aigod.overlay.routes import make_routes
from aigod.overlay.sink import OverlayHub


def build_fake_app(
    config: HubConfig,
    schedule: list[Scheduled] | None = None,
    speed: float = 1.0,
) -> Starlette:
    """Starlette app that serves the overlay pages and an optional replay."""
    hub = OverlayHub()
    routes = make_routes(
        hub,
        static_root=overlay_static_root(),
        episodes_dir=Path(config.hub.episodes_dir),
    )

    @asynccontextmanager
    async def lifespan(_app: Starlette) -> AsyncIterator[None]:
        task: asyncio.Task[None] | None = None
        if schedule:
            task = asyncio.create_task(play(hub, schedule, speed))
        try:
            yield
        finally:
            if task is not None:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task

    return Starlette(routes=routes, lifespan=lifespan)


def serve_fake_hub(
    config: HubConfig,
    schedule: list[Scheduled] | None,
    speed: float,
) -> None:
    """Serve on `hub.host:hub.port`. The access log is off so a URL token is not written."""
    import uvicorn

    uvicorn.run(
        build_fake_app(config, schedule, speed),
        host=config.hub.host,
        port=config.hub.port,
        access_log=False,
    )
