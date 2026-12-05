"""Run one god through the same tools and policies as an MCP caller."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from aigod.contracts.config import DEFAULT_IMPORTANCE, RunnerConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Attribution, Event, EventSource
from aigod.contracts.ports import LlmClient, LlmResponse, LlmToolCall
from aigod.core.container import ServiceContainer
from aigod.gods.registry import GodIdentity
from aigod.mcp_server.pipeline import CallUsage
from aigod.memory.journal.summary import memory_context
from aigod.runner.budget import AccountingError, Budget, BudgetExceeded
from aigod.runner.llm import ChatCompletion, LlmRequestError, Message
from aigod.tools._registry import ToolResult

logger = logging.getLogger(__name__)

MAX_TOOL_CALLS = 6
MAX_OUTPUT_TOKENS = 1024
BACKOFF_S = (1.0, 2.0, 4.0)
MIN_IMPORTANCE = 40
EVENT_PAGE_SIZE = 50
EVENT_PAGES_PER_FEED = 4
MAJOR_TOOLS = frozenset({"prophesy", "start_war", "end_war"})
MAJOR_EVENTS = frozenset(
    {"prophecy_declared", "prophecy_resolved", "diplomacy_war_started", "diplomacy_war_ended"}
)
EVENT_FILTERS = {
    "important": {"min_importance": MIN_IMPORTANCE},
    "major": {"types": sorted(MAJOR_EVENTS)},
}


class GodLoop:
    def __init__(
        self,
        container: ServiceContainer,
        god_id: str,
        config: RunnerConfig,
        clients: Mapping[str, LlmClient],
        budget: Budget,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.container = container
        self.god_id = god_id
        self.config = config
        self.clients = clients
        self.budget = budget
        self.sleep = sleep
        self._subscriptions: dict[str, str] = {}
        self._seen_events: dict[int, dict[str, Any]] = {}
        self._dropped = 0

    async def run(self) -> None:
        registry = self.container.get("god_registry")
        try:
            while registry.is_enabled(self.god_id):
                identity = registry.get(self.god_id)
                try:
                    await self.turn(identity)
                except BudgetExceeded as exc:
                    await self._publish_stop(f"{exc.scope}_budget", exc.message)
                    return
                except HubError as exc:
                    logger.warning("Runner %s turn failed (%s)", self.god_id, exc.code)
                except AccountingError as exc:
                    await self._publish_stop("accounting", str(exc))
                    return
                except LlmRequestError as exc:
                    if reason := exc.stop_reason:
                        await self._publish_stop(reason, str(exc))
                        return
                    logger.warning("Runner %s: %s", self.god_id, exc)
                await self.sleep(self.config.think_every_s)
        finally:
            if registry.is_enabled(self.god_id):
                for subscription_id in self._subscriptions.values():
                    try:
                        await self._call(
                            registry.get(self.god_id),
                            "unsubscribe",
                            {"subscription_id": subscription_id},
                        )
                    except HubError as exc:
                        if exc.code != HubErrorCode.NOT_FOUND:
                            logger.warning(
                                "Runner %s unsubscribe failed (%s)", self.god_id, exc.code
                            )

    async def turn(self, identity: GodIdentity) -> None:
        self._check_budget()
        specs = self.container.get("tool_registry").list_for(identity)
        tools = [
            {
                "type": "function",
                "function": {
                    "name": spec.name,
                    "description": spec.description,
                    "parameters": spec.input_schema(),
                },
            }
            for spec in specs
        ]
        acting = {spec.name for spec in specs if spec.acting}
        try:
            messages = await self._context(identity, {spec.name for spec in specs})
            events = list(self._seen_events.values())
        finally:
            self._seen_events.clear()
            self._dropped = 0

        model = self.config.routine_model
        if any(event["importance"] >= 70 or event["type"] in MAJOR_EVENTS for event in events):
            model = self.config.major_model
        completed: list[dict[str, Any]] = []
        remaining = MAX_TOOL_CALLS
        while remaining:
            reply = await self._chat(model, messages, tools)
            self._check_budget()
            if model != self.config.major_model and any(
                call.name in MAJOR_TOOLS for call in reply.tool_calls
            ):
                model = self.config.major_model
                # Start the major model with the facts from the turn so far.
                # Provider-specific continuation data stays with the original model.
                instructions = (
                    "Review this turn as a major decision. "
                    "Decide whether a prophecy or war action is warranted."
                )
                decision = {"review": instructions, "completed_tools": completed}
                messages = [
                    messages[0],
                    {
                        "role": "user",
                        "content": messages[1]["content"] + "\n" + json.dumps(decision),
                    },
                ]
                continue
            calls = reply.tool_calls[:remaining]
            if not calls:
                return
            remaining -= len(calls)
            assistant = _assistant_message(reply.content, calls)
            if isinstance(reply, ChatCompletion):
                reply.add_continuation_data(assistant)
            messages.append(assistant)
            # One reply may produce several actions. Book its usage on the first action.
            usage: CallUsage | None = CallUsage(
                reply.model, reply.tokens_in, reply.tokens_out, reply.usd
            )
            for call in calls:
                self._check_budget()
                action_usage = usage if call.name in acting else None
                result = await self._execute(identity, call, action_usage)
                completed.append({"name": call.name, "args": call.args, "result": result})
                if action_usage is not None:
                    usage = None
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.id,
                        "content": json.dumps(result, ensure_ascii=False),
                    }
                )

    def _check_budget(self) -> None:
        if scope := self.budget.exhausted(self.god_id):
            raise BudgetExceeded(scope)

    async def _chat(self, model: str, messages: list[Message], tools: list[Message]) -> LlmResponse:
        if model not in self.clients or model not in self.budget.prices:
            raise LlmRequestError(f"Unknown runner model {model}", 404)

        async def submit(max_tokens: int) -> LlmResponse:
            return await self.clients[model].chat(messages, tools, model, max_tokens)

        # Providers tokenize differently. Use roughly four UTF-8 bytes per token
        # for failed requests without usage. The budget caps this at the input limit.
        payload = json.dumps(
            {"messages": messages, "tools": tools, "model": model, "max_tokens": MAX_OUTPUT_TOKENS},
            ensure_ascii=False,
            separators=(",", ":"),
        )
        estimate = (len(payload.encode("utf-8")) + 3) // 4
        for delay in BACKOFF_S:
            try:
                return await self.budget.request(
                    self.god_id, model, MAX_OUTPUT_TOKENS, submit, estimated_input_tokens=estimate
                )
            except LlmRequestError as exc:
                if not exc.retryable:
                    raise
                await self.sleep(delay)
        return await self.budget.request(
            self.god_id, model, MAX_OUTPUT_TOKENS, submit, estimated_input_tokens=estimate
        )

    async def _drain_events(self, identity: GodIdentity) -> None:
        for feed, event_filter in EVENT_FILTERS.items():
            for _ in range(EVENT_PAGES_PER_FEED):
                if feed not in self._subscriptions:
                    result = await self._call(identity, "subscribe", {"filter": event_filter})
                    self._subscriptions[feed] = result.data["subscription_id"]
                try:
                    result = await self._call(
                        identity,
                        "wait_events",
                        {
                            "subscription_id": self._subscriptions[feed],
                            "timeout_s": 0,
                            "max": EVENT_PAGE_SIZE,
                        },
                    )
                except HubError as exc:
                    if exc.code != HubErrorCode.NOT_FOUND:
                        raise
                    del self._subscriptions[feed]
                    continue
                self._dropped += result.data["dropped"]
                page = result.data["events"]
                if not page:
                    break
                for event in page:
                    if feed == "important" or event["importance"] < MIN_IMPORTANCE:
                        self._seen_events[event["seq"]] = event

    async def _context(self, identity: GodIdentity, available: set[str]) -> list[Message]:
        who = (await self._call(identity, "whoami", {})).data
        await self._drain_events(identity)
        instructions = [
            "You are playing WorldBox through the hub. Observe before acting and give an intent "
            "for actions. Use tools to affect the game or to speak. "
            "Use at most six tool calls this turn. Return without a tool call when done."
        ]
        if self.container.contains("prompt_packs") and identity.config.persona:
            packs = self.container.get("prompt_packs")
            try:
                instructions.append(
                    packs.render(identity.config.persona, identity, who.get("mana"))
                )
            except HubError as exc:
                if exc.code != HubErrorCode.NOT_FOUND:
                    raise
                logger.warning("Runner %s persona pack was not found", self.god_id)
        if "create_character" in available and self.container.contains("character_store"):
            if not self.container.get("character_store").exists(self.god_id):
                instructions.append("Call create_character first to make your character sheet.")
        memory = ""
        if self.container.contains("journal_store"):
            memory = await asyncio.to_thread(
                memory_context, self.god_id, self.container.get("journal_store")
            )
        context = {
            "whoami": who,
            "new_events": [self._seen_events[seq] for seq in sorted(self._seen_events)],
            "journal": memory,
        }
        if self._dropped:
            context["event_note"] = f"{self._dropped} events were dropped from the buffer."
        return [
            {"role": "system", "content": "\n\n".join(instructions)},
            {
                "role": "user",
                "content": json.dumps(context, ensure_ascii=False),
            },
        ]

    async def _execute(
        self, identity: GodIdentity, call: LlmToolCall, usage: CallUsage | None
    ) -> dict[str, Any]:
        try:
            result = await self._call(identity, call.name, call.args, usage=usage)
        except HubError as exc:
            return {"error": {"code": exc.code, "message": exc.message, "detail": exc.detail}}
        if call.name == "wait_events":
            self._seen_events.update((event["seq"], event) for event in result.data["events"])
            self._dropped += result.data["dropped"]
        return result.data

    async def _call(
        self,
        identity: GodIdentity,
        name: str,
        args: dict[str, Any],
        *,
        usage: CallUsage | None = None,
    ) -> ToolResult:
        pipeline = self.container.get("tool_pipeline")
        return await pipeline.call(identity, name, args, via="runner", usage=usage)

    async def _publish_stop(self, reason: str, detail: str) -> None:
        logger.warning("Runner %s stopped (%s): %s", self.god_id, reason, detail)
        clock = self.container.get("clock")
        await self.container.get("event_bus").publish(
            Event(
                seq=1,
                type="runner_stopped",
                source=EventSource.hub,
                year=0,
                game_time=0,
                wall_time=clock.now_wall(),
                rec_time=clock.rec_time(),
                text=f"{self.god_id}: {detail}",
                params={"god_id": self.god_id, "reason": reason, "detail": detail},
                caused_by=self.god_id,
                attribution=Attribution.direct,
                importance=DEFAULT_IMPORTANCE,
            )
        )


def _assistant_message(content: str | None, calls: list[LlmToolCall]) -> Message:
    return {
        "role": "assistant",
        "content": content,
        "tool_calls": [
            {
                "id": call.id,
                "type": "function",
                "function": {"name": call.name, "arguments": json.dumps(call.args)},
            }
            for call in calls
        ],
    }
