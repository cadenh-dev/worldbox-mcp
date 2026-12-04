"""Hub port protocols. CONTRACTS.md section 7.

Implementations live in their own packages. Tests use fakes. Every protocol
is `runtime_checkable`. Methods are async except `Clock`, `ManaLedger.price`,
and `ServiceContainer`.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from aigod.contracts.events import Event
from aigod.contracts.overlay import OverlayMessage


@dataclass
class LlmResponse:
    """Assistant reply from `LlmClient.chat`.

    CONTRACTS.md names this type and does not list fields. `content` is the
    text. `tool_calls` is the tool-call list, empty when the model only talked.
    """

    content: str
    tool_calls: list[dict[str, Any]] = field(default_factory=list)


@runtime_checkable
class BridgePort(Protocol):
    """Game bridge. `call` posts one command and returns the result object."""

    async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]: ...

    async def health(self) -> dict[str, Any]: ...


@runtime_checkable
class Clock(Protocol):
    """Wall clock and OBS recording clock. Both methods are synchronous."""

    def now_wall(self) -> datetime:
        """Current UTC time."""
        ...

    def rec_time(self) -> float | None:
        """Seconds since recording start, or null when not recording."""
        ...


@runtime_checkable
class EventBus(Protocol):
    """Publish and follow normalized events."""

    async def publish(self, event: Event) -> None: ...

    def subscribe(self, filter: Callable[[Event], bool] | None = None) -> AsyncIterator[Event]: ...


@runtime_checkable
class ManaLedger(Protocol):
    """Mana prices and the reserve / commit / refund cycle.

    `price` is synchronous. The other methods are async and return the balance
    after the change. `reserve`, `commit`, and `refund` are named in the
    contract without a parameter list; they take the god, and reserve also
    takes the amount. `ref_seq` ties the line to an action.
    """

    def price(self, god: str, tool: str, args: dict[str, Any]) -> int: ...

    async def reserve(self, god: str, amount: int, ref_seq: int | None = None) -> int: ...

    async def commit(self, god: str, ref_seq: int) -> int: ...

    async def refund(self, god: str, ref_seq: int) -> int: ...

    async def balance(self, god: str) -> int: ...

    async def grant(self, god: str, amount: int, kind: str, ref_seq: int | None = None) -> int: ...


@runtime_checkable
class ServiceContainer(Protocol):
    """Process-wide lookup. Both methods are synchronous."""

    def get(self, port_name: str) -> Any: ...

    def set(self, port_name: str, impl: Any) -> None: ...


@runtime_checkable
class TtsEngine(Protocol):
    """Speech synthesis. `synthesize` returns a wav path."""

    async def synthesize(self, text: str, voice: str) -> Path: ...

    async def voices(self) -> list[str]: ...


@runtime_checkable
class ImageBackend(Protocol):
    """Portrait and image generation. `size` is `(width, height)` in pixels."""

    async def generate(self, prompt: str, size: tuple[int, int], seed: int | None = None) -> bytes:
        """Return PNG bytes."""
        ...


@runtime_checkable
class LlmClient(Protocol):
    """One chat completion, with tools."""

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        model: str,
        max_tokens: int,
    ) -> LlmResponse: ...


@runtime_checkable
class ObsPort(Protocol):
    """OBS websocket. `stop_record` returns the video path."""

    async def start_record(self) -> None: ...

    async def stop_record(self) -> Path: ...

    async def set_scene(self, name: str) -> None: ...

    async def record_status(self) -> dict[str, Any]: ...


@runtime_checkable
class OverlaySink(Protocol):
    """Push one overlay message to connected pages."""

    async def send(self, message: OverlayMessage) -> None: ...
