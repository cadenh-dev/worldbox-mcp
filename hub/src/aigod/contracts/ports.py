"""Hub port protocols. CONTRACTS.md section 7.

Implementations live in their own packages. Tests use fakes. Every protocol
is `runtime_checkable`. Methods are async except `Clock`, `ManaLedger.price`,
`ServiceContainer`, `TurnGate.settled`, `DecisionLog.next_seq` and the
`PromptPacks` methods.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, TypedDict, runtime_checkable

from pydantic import Field, model_validator

from aigod.contracts.common import ContractModel, _reject_empty_strings
from aigod.contracts.events import Event
from aigod.contracts.logs import ActionRecord
from aigod.contracts.overlay import OverlayMessage

if TYPE_CHECKING:
    # Type-only: these packages import `aigod.contracts`, so a runtime import would be circular.
    from aigod.gods.registry import GodIdentity
    from aigod.tools._registry import ToolSpec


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

    `price` is synchronous. The pipeline passes the tool's `price_key` and
    `units = spec.cost_units(validated_params)` (1 without `cost_units`); the
    ledger multiplies by `units`. `reserve` returns a reservation id after
    checking the balance and the tool's tier cooldown. `commit` and `refund`
    take that id. `grant` adds mana.
    """

    def price(
        self,
        god: str,
        tool: str,
        args: dict[str, Any],
        *,
        price_key: str | None = None,
        units: int = 1,
    ) -> int: ...

    async def reserve(
        self, god: str, amount: int, tool: str, ref_seq: int | None = None
    ) -> str: ...

    async def commit(self, reservation_id: str) -> None: ...

    async def refund(self, reservation_id: str) -> None: ...

    async def balance(self, god: str) -> int: ...

    async def grant(self, god: str, amount: int, kind: str, ref_seq: int | None = None) -> None: ...


@runtime_checkable
class TurnGate(Protocol):
    """Turn order for acting tools (h07).

    `check` raises `NOT_YOUR_TURN`. `settled` is optional and synchronous: the
    pipeline calls it once for every call that passed `check`, after the call
    settles, with `ok` true when mana was committed. A gate may omit it (the
    pipeline probes with `getattr`), so do not rely on `isinstance` to verify it.
    """

    async def check(self, identity: GodIdentity, spec: ToolSpec) -> None: ...

    def settled(self, identity: GodIdentity, spec: ToolSpec, ok: bool) -> None: ...


@runtime_checkable
class DecisionLog(Protocol):
    """Action records (h10).

    `next_seq` is optional and synchronous. Without it the pipeline numbers
    records itself, resuming from `decisions.jsonl`. A log may omit it, so do
    not rely on `isinstance` to verify it.
    """

    def next_seq(self) -> int: ...

    async def record(self, action: ActionRecord) -> None: ...


class PromptPack(TypedDict):
    """One prompt pack in `PromptPacks.list_for`."""

    id: str
    title: str
    description: str


@runtime_checkable
class PromptPacks(Protocol):
    """Persona prompt packs (h15). Both methods are synchronous.

    `render` takes the caller's mana balance (None when there is no ledger);
    the caller fetches it first.
    """

    def list_for(self, identity: GodIdentity) -> list[PromptPack]: ...

    def render(self, pack_id: str, identity: GodIdentity, balance: int | None) -> str: ...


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
