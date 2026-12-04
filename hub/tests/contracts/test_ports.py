"""The port protocols are runtime-checkable and use the contract method names."""

from __future__ import annotations

import inspect
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from aigod.contracts.events import Event
from aigod.contracts.overlay import OverlayMessage
from aigod.contracts.ports import (
    BridgePort,
    Clock,
    DecisionLog,
    EventBus,
    ImageBackend,
    LlmClient,
    LlmResponse,
    LlmToolCall,
    ManaLedger,
    ObsPort,
    OverlaySink,
    PromptPack,
    PromptPacks,
    ServiceContainer,
    TtsEngine,
    TurnGate,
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
    def price(
        self,
        god: str,
        tool: str,
        args: dict[str, Any],
        *,
        price_key: str | None = None,
        units: int = 1,
    ) -> int:
        return 0

    async def reserve(self, god: str, amount: int, tool: str, ref_seq: int | None = None) -> str:
        return f"{god}:{tool}:{amount}:{ref_seq}"

    async def commit(self, reservation_id: str) -> None:
        return None

    async def refund(self, reservation_id: str) -> None:
        return None

    async def balance(self, god: str) -> int:
        return 0

    async def grant(self, god: str, amount: int, kind: str, ref_seq: int | None = None) -> None:
        return None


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
    async def generate(
        self, prompt: str, width: int, height: int, seed: int | None = None
    ) -> bytes:
        return prompt.encode("utf-8")[:1] + bytes([width, height, seed or 0])


class _Llm:
    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        model: str,
        max_tokens: int,
    ) -> LlmResponse:
        return LlmResponse(content=model, model=model, tokens_in=0, tokens_out=0, tool_calls=[])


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


def _names(func: object) -> list[str]:
    return list(inspect.signature(func).parameters)


def _return_name(func: object) -> str:
    note = inspect.signature(func).return_annotation
    if note is None or note is type(None):
        return "None"
    if isinstance(note, str):
        return note
    return getattr(note, "__name__", str(note))


def test_mana_and_image_signatures() -> None:
    """`isinstance` on a Protocol does not check parameter lists."""
    assert _names(ManaLedger.price) == ["self", "god", "tool", "args", "price_key", "units"]
    price = inspect.signature(ManaLedger.price).parameters
    assert price["price_key"].kind is inspect.Parameter.KEYWORD_ONLY
    assert price["price_key"].default is None
    assert price["units"].kind is inspect.Parameter.KEYWORD_ONLY
    assert price["units"].default == 1
    assert _return_name(ManaLedger.price) == "int"
    reserve = inspect.signature(ManaLedger.reserve)
    assert _names(ManaLedger.reserve) == ["self", "god", "amount", "tool", "ref_seq"]
    assert reserve.parameters["ref_seq"].default is None
    assert _return_name(ManaLedger.reserve) == "str"
    assert _names(ManaLedger.commit) == ["self", "reservation_id"]
    assert _return_name(ManaLedger.commit) == "None"
    assert _names(ManaLedger.refund) == ["self", "reservation_id"]
    assert _return_name(ManaLedger.refund) == "None"
    assert _names(ManaLedger.balance) == ["self", "god"]
    assert _return_name(ManaLedger.balance) == "int"
    grant = inspect.signature(ManaLedger.grant)
    assert _names(ManaLedger.grant) == ["self", "god", "amount", "kind", "ref_seq"]
    assert grant.parameters["ref_seq"].default is None
    assert _return_name(ManaLedger.grant) == "None"
    generate = inspect.signature(ImageBackend.generate)
    assert _names(ImageBackend.generate) == ["self", "prompt", "width", "height", "seed"]
    assert generate.parameters["seed"].default is None
    assert _return_name(ImageBackend.generate) == "bytes"
    pairs = (
        (ManaLedger.price, _Mana.price),
        (ManaLedger.reserve, _Mana.reserve),
        (ManaLedger.commit, _Mana.commit),
        (ManaLedger.refund, _Mana.refund),
        (ManaLedger.balance, _Mana.balance),
        (ManaLedger.grant, _Mana.grant),
        (ImageBackend.generate, _Images.generate),
    )
    for protocol, fake in pairs:
        assert _names(protocol) == _names(fake)
        assert _return_name(protocol) == _return_name(fake)


def test_subscribe_documents_async_generators() -> None:
    assert EventBus.subscribe.__doc__ is not None
    assert "async generators" in EventBus.subscribe.__doc__


def test_llm_response_defaults_tool_calls() -> None:
    reply = LlmResponse(content="hello", model="deepseek:deepseek-chat", tokens_in=1, tokens_out=2)
    assert reply.tool_calls == []
    assert reply.usd is None


def test_blank_llm_content_is_null() -> None:
    reply = LlmResponse(content="", model="m", tokens_in=0, tokens_out=0)
    assert reply.content is None
    call = LlmToolCall(id="call-1", name="cast", args={"power": "bless"})
    with_call = LlmResponse(
        content=None, tool_calls=[call], model="m", tokens_in=3, tokens_out=4, usd=0.0
    )
    assert with_call.tool_calls[0].name == "cast"
    with pytest.raises(ValidationError):
        LlmResponse(content="x", model="m", tokens_in=-1, tokens_out=0)
    with pytest.raises(ValidationError):
        LlmResponse(content="x", model="m", tokens_in=0, tokens_out=0, usd=-0.01)


def test_llm_args_must_be_a_dict_and_model_must_not_be_empty() -> None:
    with pytest.raises(ValidationError) as caught:
        LlmToolCall(id="call-1", name="cast", args="bless")
    assert any(
        err["loc"] == ("args",) and "dict" in err["msg"].lower() for err in caught.value.errors()
    )
    with pytest.raises(ValidationError) as caught:
        LlmResponse(content="x", model="", tokens_in=0, tokens_out=0)
    assert any("model" in err["msg"] and "empty" in err["msg"] for err in caught.value.errors())


def test_llm_response_rejects_non_finite_numbers() -> None:
    for bad in (float("inf"), float("nan")):
        with pytest.raises(ValidationError):
            LlmResponse(content="x", model="m", tokens_in=0, tokens_out=0, usd=bad)
        with pytest.raises(ValidationError):
            LlmResponse(content="x", model="m", tokens_in=bad, tokens_out=0)
        with pytest.raises(ValidationError):
            LlmResponse(content="x", model="m", tokens_in=0, tokens_out=bad)


class _Gate:
    async def check(self, identity: Any, spec: Any) -> None:
        return None

    def settled(self, identity: Any, spec: Any, ok: bool) -> None:
        return None


class _Log:
    def next_seq(self) -> int:
        return 1

    async def record(self, action: Any) -> None:
        return None


class _Packs:
    def list_for(self, identity: Any) -> list[PromptPack]:
        return [{"id": "gardener", "title": "Gardener", "description": "Grows things."}]

    def render(self, pack_id: str, identity: Any, balance: int | None) -> str:
        return pack_id


def test_pipeline_ports_match_contracts() -> None:
    assert isinstance(_Gate(), TurnGate)
    assert isinstance(_Log(), DecisionLog)
    assert isinstance(_Packs(), PromptPacks)
    assert _names(TurnGate.check) == ["self", "identity", "spec"]
    assert inspect.iscoroutinefunction(TurnGate.check)
    assert _names(TurnGate.settled) == ["self", "identity", "spec", "ok"]
    assert not inspect.iscoroutinefunction(TurnGate.settled)
    assert _names(DecisionLog.next_seq) == ["self"]
    assert not inspect.iscoroutinefunction(DecisionLog.next_seq)
    assert _names(DecisionLog.record) == ["self", "action"]
    assert inspect.iscoroutinefunction(DecisionLog.record)
    assert _names(PromptPacks.list_for) == ["self", "identity"]
    assert _names(PromptPacks.render) == ["self", "pack_id", "identity", "balance"]
    assert not inspect.iscoroutinefunction(PromptPacks.list_for)
    assert not inspect.iscoroutinefunction(PromptPacks.render)
    assert set(PromptPack.__annotations__) == {"id", "title", "description"}
