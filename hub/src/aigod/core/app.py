"""Composition root: services, /healthz, and uvicorn."""

from __future__ import annotations

import asyncio
import importlib
import inspect
import logging
import pkgutil
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import BaseRoute, Route

from aigod.contracts.config import HubConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode

logger = logging.getLogger(__name__)


@dataclass
class HubApp:
    """A built hub: config, container, and the HTTP app."""

    config: HubConfig
    container: ServiceContainer
    http: Starlette


def discover_service_modules(package: str = "aigod") -> list[ModuleType]:
    """Import every `<package>...service` module that defines PRIORITY and provide.

    Lower PRIORITY runs first. Equal priorities are ordered by module name.
    A module named `service` without an int PRIORITY and `provide()` is an error.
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
        if not callable(provide) or isinstance(priority, bool) or not isinstance(priority, int):
            raise HubError(
                HubErrorCode.INTERNAL,
                f"{module.__name__}: service needs int PRIORITY and provide()",
            )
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
    config_dir: Path | None = None,
    package: str = "aigod",
) -> HubApp:
    """Load services and build the Starlette app. `/healthz` is always mounted."""
    container = ServiceContainer()
    container.preset_episode = episode
    container.preset_episode_slug = episode_slug
    container.config_dir = config_dir
    load_services(container, config, package=package)
    return HubApp(config=config, container=container, http=_http_app(container))


def run(
    config: HubConfig,
    *,
    episode: Episode | None = None,
    episode_slug: str | None = None,
    config_dir: Path | None = None,
) -> None:
    """Start background tasks and serve HTTP on `hub.host:hub.port`."""
    import uvicorn

    app = build_app(
        config,
        episode=episode,
        episode_slug=episode_slug,
        config_dir=config_dir,
    )
    uvicorn.run(app.http, host=config.hub.host, port=config.hub.port)


def _http_app(container: ServiceContainer) -> Starlette:
    routes: list[BaseRoute] = [Route("/healthz", _healthz, methods=["GET"])]
    if container.contains("http_routes"):
        routes.extend(container.get("http_routes"))

    @asynccontextmanager
    async def lifespan(_app: Starlette):
        tasks = []
        for factory in container.task_factories:
            task = asyncio.create_task(factory())
            task.add_done_callback(_log_task_crash)
            tasks.append(task)
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            await _run_shutdown_hooks(container)
            await _aclose_ports(container)

    return Starlette(routes=routes, lifespan=lifespan)


def _log_task_crash(task: asyncio.Task[None]) -> None:
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        logger.exception("background task crashed", exc_info=exc)


async def _run_shutdown_hooks(container: ServiceContainer) -> None:
    for hook in reversed(container.shutdown_hooks):
        try:
            result = hook()
            if inspect.isawaitable(result):
                await result
        except Exception:
            logger.exception("shutdown hook failed")


async def _aclose_ports(container: ServiceContainer) -> None:
    for impl in container.port_values():
        aclose = getattr(impl, "aclose", None)
        if not asyncio.iscoroutinefunction(aclose):
            continue
        try:
            await aclose()
        except Exception:
            logger.exception("port aclose failed")


async def _healthz(_request: Request) -> JSONResponse:
    return JSONResponse({"ok": True})
