"""Hub port protocols. CONTRACTS.md section 7.

Implementations live in their own packages. Tests use fakes. Every protocol
is `runtime_checkable`. Methods are async except `Clock`, `ManaLedger.price`,
and `ServiceContainer`.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from pydantic import Field, model_validator

from aigod.contracts.common import ContractModel, _reject_empty_strings
from aigod.contracts.events import Event
from aigod.contracts.overlay import OverlayMessage


class LlmToolCall(ContractModel):
    """One tool call on an assistant reply."""

    id: str
    name: str
    args: dict[str, Any]


class LlmResponse(ContractModel):
    """Assistant reply from `LlmClient.chat`.

    `content` is the text, or null when the model only called tools.
    An empty string is stored as null.
    """

    content: str | None
    tool_calls: list[LlmToolCall] = Field(default_factory=list)
    model: str
    tokens_in: int = Field(ge=0, allow_inf_nan=False)
    tokens_out: int = Field(ge=0, allow_inf_nan=False)
    usd: float | None = Field(default=None, ge=0, allow_inf_nan=False)

    @model_validator(mode="before")
    @classmethod
    def reject_empty_strings(cls, data: Any) -> Any:
        if isinstance(data, dict) and data.get("content") == "":
            data = {**data, "content": None}
        return _reject_empty_strings(data)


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

    def subscribe(self, filter: Callable[[Event], bool] | None = None) -> AsyncIterator[Event]:
        """Follow published events.

        Implementations are async generators.
        """
        ...


@runtime_checkable
class ManaLedger(Protocol):
    """Mana prices and the reserve / commit / refund cycle.

    `price` is synchronous. `reserve` returns a reservation id after checking
    the balance and the tool's tier cooldown. `commit` and `refund` take that
    id. `grant` adds mana.
    """

    def price(self, god: str, tool: str, args: dict[str, Any]) -> int: ...

    async def reserve(
        self, god: str, amount: int, tool: str, ref_seq: int | None = None
    ) -> str: ...

    async def commit(self, reservation_id: str) -> None: ...

    async def refund(self, reservation_id: str) -> None: ...

    async def balance(self, god: str) -> int: ...

    async def grant(self, god: str, amount: int, kind: str, ref_seq: int | None = None) -> None: ...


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
    """Portrait and image generation. `width` and `height` are pixels."""

    async def generate(
        self, prompt: str, width: int, height: int, seed: int | None = None
    ) -> bytes:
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
