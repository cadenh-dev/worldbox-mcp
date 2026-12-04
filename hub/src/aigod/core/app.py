"""Composition root: services, /healthz, and uvicorn."""

from __future__ import annotations

import asyncio
import importlib
import pkgutil
from contextlib import asynccontextmanager
from dataclasses import dataclass
from types import ModuleType

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from aigod.contracts.config import HubConfig
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode


@dataclass
class HubApp:
    """A built hub: config, container, and the HTTP app."""

    config: HubConfig
    container: ServiceContainer
    http: Starlette


def discover_service_modules(package: str = "aigod") -> list[ModuleType]:
    """Import every `<package>...service` module that defines PRIORITY and provide.

    Lower PRIORITY runs first. Equal priorities are ordered by module name.
    """
    root = importlib.import_module(package)
    if not hasattr(root, "__path__"):
        return []
    found: list[ModuleType] = []
    prefix = root.__name__ + "."
    for info in pkgutil.walk_packages(root.__path__, prefix=prefix):
        if info.name.rsplit(".", 1)[-1] != "service":
            continue
        module = importlib.import_module(info.name)
        provide = getattr(module, "provide", None)
        priority = getattr(module, "PRIORITY", None)
        if callable(provide) and isinstance(priority, int):
            found.append(module)
    found.sort(key=lambda module: (module.PRIORITY, module.__name__))
    return found


def load_services(
    container: ServiceContainer, config: HubConfig, *, package: str = "aigod"
) -> None:
    """Call `provide` on each discovered service, in priority order."""
    for module in discover_service_modules(package):
        module.provide(container, config)


def build_app(
    config: HubConfig,
    *,
    episode: Episode | None = None,
    episode_slug: str | None = None,
    package: str = "aigod",
) -> HubApp:
    """Load services and build the Starlette app. `/healthz` is always mounted."""
    container = ServiceContainer()
    container.preset_episode = episode
    container.preset_episode_slug = episode_slug
    load_services(container, config, package=package)
    return HubApp(config=config, container=container, http=_http_app(container))


def run(
    config: HubConfig,
    *,
    episode: Episode | None = None,
    episode_slug: str | None = None,
) -> None:
    """Start background tasks and serve HTTP on `hub.host:hub.port`."""
    import uvicorn

    app = build_app(config, episode=episode, episode_slug=episode_slug)
    uvicorn.run(app.http, host=config.hub.host, port=config.hub.port)


def _http_app(container: ServiceContainer) -> Starlette:
    routes: list[Route] = [Route("/healthz", _healthz, methods=["GET"])]
    if container.contains("http_routes"):
        routes.extend(container.get("http_routes"))

    @asynccontextmanager
    async def lifespan(_app: Starlette):
        tasks = [asyncio.create_task(factory()) for factory in container.task_factories]
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)

    return Starlette(routes=routes, lifespan=lifespan)


async def _healthz(_request: Request) -> JSONResponse:
    return JSONResponse({"ok": True})
