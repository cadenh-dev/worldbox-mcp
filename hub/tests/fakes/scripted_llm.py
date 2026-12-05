"""Scripted responses for runner tests. This fake never opens a socket."""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from aigod.contracts.ports import LlmResponse


@dataclass
class ChatRequest:
    messages: list[dict[str, Any]]
    tools: list[dict[str, Any]]
    model: str
    max_tokens: int


class ScriptedLlm:
    def __init__(self, script: Iterable[LlmResponse | Exception]) -> None:
        self.script = deque(script)
        self.requests: list[ChatRequest] = []

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        model: str,
        max_tokens: int,
    ) -> LlmResponse:
        self.requests.append(ChatRequest(deepcopy(messages), deepcopy(tools), model, max_tokens))
        next_item = self.script.popleft()
        if isinstance(next_item, Exception):
            raise next_item
        return next_item.model_copy(update={"model": model}, deep=True)
