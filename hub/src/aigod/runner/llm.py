"""LLM adapters and the runner's model price table."""

from __future__ import annotations

import json
import logging
import os
import socket
import tomllib
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

import httpx
from pydantic import Field, PrivateAttr

from aigod.contracts.common import ContractModel
from aigod.contracts.ports import LlmResponse, LlmToolCall

logger = logging.getLogger(__name__)

MILLION = 1_000_000

Message = dict[str, Any]


class ModelPrice(ContractModel):
    input_usd_per_million: Decimal = Field(ge=0, allow_inf_nan=False)
    output_usd_per_million: Decimal = Field(ge=0, allow_inf_nan=False)
    max_input_tokens: int = Field(gt=0)

    def cost(self, tokens_in: int, tokens_out: int) -> Decimal:
        return (
            tokens_in * self.input_usd_per_million + tokens_out * self.output_usd_per_million
        ) / MILLION


class ModelConfig(ModelPrice):
    base_url: str | None = None
    api_key_env: Literal[
        "OPENAI_API_KEY", "DEEPSEEK_API_KEY", "GEMINI_API_KEY", "ANTHROPIC_API_KEY"
    ]
    adapter: Literal["openai", "anthropic"] = "openai"
    output_token_parameter: Literal["max_tokens", "max_completion_tokens"] = "max_tokens"
    disable_thinking: bool = False


def load_model_tables(path: Path) -> dict[str, Any]:
    with path.open("rb") as stream:
        models = tomllib.load(stream, parse_float=Decimal).get("models")
    if not isinstance(models, dict):
        raise ValueError("models_file needs a [models] table")
    return models


class LlmRequestError(Exception):
    """A provider failure with a sanitized message and optional HTTP status."""

    def __init__(
        self, message: str, status: int | None = None, *, uncertain_charge: bool = False
    ) -> None:
        super().__init__(message)
        self.status = status
        # A 5xx answer means the provider did not finish the request: providers do not
        # bill it, so it settles at 0 like a failure before sending. 408 stays uncertain.
        self.uncertain_charge = uncertain_charge or status == 408

    @property
    def retryable(self) -> bool:
        return self.status == 429 or (self.status is not None and 500 <= self.status < 600)

    @property
    def stop_reason(self) -> Literal["auth", "config"] | None:
        if self.status in {401, 403}:
            return "auth"
        if self.status == 404:
            return "config"
        return None


def api_key(env: str) -> str:
    key = os.environ.get(env, "").strip()
    if not key:
        raise LlmRequestError(f"{env} is unset", 401)
    return key


def _provider_error(exc: Exception) -> LlmRequestError:
    status = getattr(exc, "status_code", None)
    if isinstance(status, int):
        return LlmRequestError(f"LLM provider returned HTTP {status}", status)
    # Both SDKs wrap transport errors. Connect and pool failures occur before a send.
    cause: BaseException | None = exc
    while cause is not None:
        if isinstance(
            cause,
            (
                httpx.ConnectError,
                httpx.ConnectTimeout,
                httpx.PoolTimeout,
                ConnectionRefusedError,
                socket.gaierror,
                ImportError,
            ),
        ):
            return LlmRequestError(f"LLM request failed ({type(cause).__name__})")
        cause = cause.__cause__
    return LlmRequestError(
        f"LLM request failed ({type(exc).__name__})",
        uncertain_charge=True,
    )


class ChatCompletion(LlmResponse):
    """Preserve provider-only continuation data outside the shared response shape."""

    _reasoning: str | None = PrivateAttr(default=None)
    _tool_extras: dict[str, Any] = PrivateAttr(default_factory=dict)

    def add_continuation_data(self, message: Message) -> None:
        if self._reasoning:
            message["reasoning_content"] = self._reasoning
        for call in message["tool_calls"]:
            extra = self._tool_extras.get(call["id"])
            if extra is not None:
                call["extra_content"] = extra


def _response(
    model: str,
    price: ModelPrice | None,
    content: str | None,
    calls: list[LlmToolCall],
    tokens_in: int,
    tokens_out: int,
) -> ChatCompletion:
    return ChatCompletion(
        model=model,
        content=content,
        tool_calls=calls,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        usd=None if price is None else float(price.cost(tokens_in, tokens_out)),
    )


def _openai_calls(message: Any) -> list[LlmToolCall]:
    calls = []
    for call in message.tool_calls or ():
        try:
            args = json.loads(call.function.arguments)
            calls.append(LlmToolCall(id=call.id, name=call.function.name, args=args))
        except (AttributeError, TypeError, ValueError):
            logger.warning("LLM returned a malformed function call")
    return calls


class OpenAICompatClient:
    """Use Chat Completions against an OpenAI-compatible endpoint."""

    def __init__(
        self,
        base_url: str | None,
        api_key_env: str,
        model: str,
        *,
        price: ModelPrice | None = None,
        output_token_parameter: str = "max_tokens",
        disable_thinking: bool = False,
    ) -> None:
        self.base_url = base_url
        self.api_key_env = api_key_env
        self.model = model
        self.price = price
        self.output_token_parameter = output_token_parameter
        self.disable_thinking = disable_thinking
        self._client: Any = None

    def _sdk(self) -> Any:
        if self._client is None:
            key = api_key(self.api_key_env)
            from openai import AsyncOpenAI

            self._client = AsyncOpenAI(
                api_key=key, base_url=self.base_url, max_retries=0, timeout=60
            )
        return self._client

    async def chat(
        self, messages: list[Message], tools: list[Message], model: str, max_tokens: int
    ) -> LlmResponse:
        options: dict[str, Any] = {self.output_token_parameter: max_tokens}
        if tools:
            options["tools"] = tools
        if self.disable_thinking:
            options["extra_body"] = {"thinking": {"type": "disabled"}}
        try:
            reply = await self._sdk().chat.completions.create(
                model=self.model, messages=messages, **options
            )
            usage = reply.usage
            if usage is None:
                raise LlmRequestError("LLM provider omitted token usage", uncertain_charge=True)
            total = getattr(usage, "total_tokens", None)
            tokens_out = usage.completion_tokens
            if total is not None:
                tokens_out = max(tokens_out, total - usage.prompt_tokens)
            message = reply.choices[0].message if reply.choices else None
            response = _response(
                model,
                self.price,
                message.content if message is not None else None,
                _openai_calls(message) if message is not None else [],
                usage.prompt_tokens,
                tokens_out,
            )
            if message is not None:
                response._reasoning = getattr(message, "reasoning_content", None)
                response._tool_extras = {
                    call.id: call.extra_content
                    for call in message.tool_calls or ()
                    if getattr(call, "extra_content", None) is not None
                }
            return response
        except LlmRequestError:
            raise
        except Exception as exc:
            raise _provider_error(exc) from None

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.close()


def _anthropic_messages(messages: list[Message]) -> tuple[str, list[Message]]:
    """Translate the shared transcript into Anthropic tool-use blocks."""
    system: list[str] = []
    turns: list[Message] = []
    for message in messages:
        role = message["role"]
        if role == "system":
            system.append(message["content"])
        elif role == "tool":
            block = {
                "type": "tool_result",
                "tool_use_id": message["tool_call_id"],
                "content": message["content"],
            }
            if turns[-1]["role"] == "user" and isinstance(turns[-1]["content"], list):
                turns[-1]["content"].append(block)
            else:
                turns.append({"role": "user", "content": [block]})
        elif role == "assistant" and message.get("tool_calls"):
            blocks = []
            if message["content"]:
                blocks.append({"type": "text", "text": message["content"]})
            blocks.extend(
                {
                    "type": "tool_use",
                    "id": call["id"],
                    "name": call["function"]["name"],
                    "input": json.loads(call["function"]["arguments"]),
                }
                for call in message["tool_calls"]
            )
            turns.append({"role": role, "content": blocks})
        else:
            turns.append(message)
    return "\n\n".join(system), turns


class AnthropicClient:
    """Use the Anthropic Messages API with the same runner transcript."""

    def __init__(
        self,
        api_key_env: str,
        model: str,
        *,
        base_url: str | None = None,
        price: ModelPrice | None = None,
    ) -> None:
        self.base_url = base_url
        self.api_key_env = api_key_env
        self.model = model
        self.price = price
        self._client: Any = None

    def _sdk(self) -> Any:
        if self._client is None:
            key = api_key(self.api_key_env)
            from anthropic import AsyncAnthropic

            self._client = AsyncAnthropic(
                api_key=key, base_url=self.base_url, max_retries=0, timeout=60
            )
        return self._client

    async def chat(
        self, messages: list[Message], tools: list[Message], model: str, max_tokens: int
    ) -> LlmResponse:
        system, turns = _anthropic_messages(messages)
        declarations = [
            {
                "name": tool["function"]["name"],
                "description": tool["function"]["description"],
                "input_schema": tool["function"]["parameters"],
            }
            for tool in tools
        ]
        try:
            reply = await self._sdk().messages.create(
                model=self.model,
                system=system,
                messages=turns,
                max_tokens=max_tokens,
                **({"tools": declarations} if declarations else {}),
            )
            usage = reply.usage
            return _response(
                model,
                self.price,
                "\n".join(block.text for block in reply.content if block.type == "text") or None,
                [
                    LlmToolCall(id=block.id, name=block.name, args=block.input)
                    for block in reply.content
                    if block.type == "tool_use"
                ],
                usage.input_tokens
                + (getattr(usage, "cache_creation_input_tokens", None) or 0)
                + (getattr(usage, "cache_read_input_tokens", None) or 0),
                usage.output_tokens,
            )
        except LlmRequestError:
            raise
        except Exception as exc:
            raise _provider_error(exc) from None

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.close()
