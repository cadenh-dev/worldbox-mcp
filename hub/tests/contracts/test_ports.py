"""The port protocols are runtime-checkable and use the contract method names."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aigod.contracts.events import Event
from aigod.contracts.overlay import OverlayMessage
from aigod.contracts.ports import (
    BridgePort,
    Clock,
    EventBus,
    ImageBackend,
    LlmClient,
    LlmResponse,
    ManaLedger,
    ObsPort,
    OverlaySink,
    ServiceContainer,
    TtsEngine,
)


class _Bridge:
    async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        return {"name": name, "args": args}

    async def health(self) -> dict[str, Any]:
        return {"ok": True}


class _Clock:
    def now_wall(self) -> datetime:
        return datetime(2026, 12, 3, tzinfo=UTC)

    def rec_time(self) -> float | None:
        return None


class _Bus:
    async def publish(self, event: Event) -> None:
        return None

    def subscribe(self, filter: Callable[[Event], bool] | None = None) -> AsyncIterator[Event]:
        async def _empty() -> AsyncIterator[Event]:
            events: list[Event] = []
            for event in events:
                if filter is None or filter(event):
                    yield event

        return _empty()


class _Mana:
    def price(self, god: str, tool: str, args: dict[str, Any]) -> int:
        return 0

    async def reserve(self, god: str, amount: int, ref_seq: int | None = None) -> int:
        return amount

    async def commit(self, god: str, ref_seq: int) -> int:
        return ref_seq

    async def refund(self, god: str, ref_seq: int) -> int:
        return ref_seq

    async def balance(self, god: str) -> int:
        return 0

    async def grant(self, god: str, amount: int, kind: str, ref_seq: int | None = None) -> int:
        return amount


class _Container:
    def __init__(self) -> None:
        self._items: dict[str, Any] = {}

    def get(self, port_name: str) -> Any:
        return self._items[port_name]

    def set(self, port_name: str, impl: Any) -> None:
        self._items[port_name] = impl


class _Tts:
    async def synthesize(self, text: str, voice: str) -> Path:
        return Path(f"{voice}-{len(text)}.wav")

    async def voices(self) -> list[str]:
        return ["am_adam"]


class _Images:
    async def generate(self, prompt: str, size: tuple[int, int], seed: int | None = None) -> bytes:
        return prompt.encode("utf-8")[:1] + bytes(size) + bytes([seed or 0])


class _Llm:
    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        model: str,
        max_tokens: int,
    ) -> LlmResponse:
        return LlmResponse(content=model, tool_calls=tools)


class _Obs:
    async def start_record(self) -> None:
        return None

    async def stop_record(self) -> Path:
        return Path("episode.mp4")

    async def set_scene(self, name: str) -> None:
        return None

    async def record_status(self) -> dict[str, Any]:
        return {"recording": False}


class _Sink:
    async def send(self, message: OverlayMessage) -> None:
        return None


def test_runtime_checks() -> None:
    assert isinstance(_Bridge(), BridgePort)
    assert isinstance(_Clock(), Clock)
    assert isinstance(_Bus(), EventBus)
    assert isinstance(_Mana(), ManaLedger)
    assert isinstance(_Container(), ServiceContainer)
    assert isinstance(_Tts(), TtsEngine)
    assert isinstance(_Images(), ImageBackend)
    assert isinstance(_Llm(), LlmClient)
    assert isinstance(_Obs(), ObsPort)
    assert isinstance(_Sink(), OverlaySink)
    assert not isinstance(_Clock(), BridgePort)


def test_llm_response_defaults_tool_calls() -> None:
    assert LlmResponse(content="hello").tool_calls == []
