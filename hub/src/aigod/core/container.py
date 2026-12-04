"""Process-wide service lookup."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any


class ServiceContainer:
    """`ServiceContainer` plus background task factories."""

    def __init__(self) -> None:
        self._ports: dict[str, Any] = {}
        self._tasks: list[Callable[[], Awaitable[None]]] = []
        self.preset_episode: Any = None
        self.preset_episode_slug: str | None = None

    def get(self, port_name: str) -> Any:
        """Return the implementation stored for `port_name`."""
        try:
            return self._ports[port_name]
        except KeyError:
            raise KeyError(port_name) from None

    def set(self, port_name: str, impl: Any) -> None:
        """Store `impl` under `port_name`."""
        self._ports[port_name] = impl

    def contains(self, port_name: str) -> bool:
        """True when `port_name` has been set."""
        return port_name in self._ports

    def add_task(self, coro_factory: Callable[[], Awaitable[None]]) -> None:
        """Register a zero-arg callable. The app starts it on serve."""
        self._tasks.append(coro_factory)

    @property
    def task_factories(self) -> list[Callable[[], Awaitable[None]]]:
        """Factories registered with `add_task`, in registration order."""
        return list(self._tasks)
