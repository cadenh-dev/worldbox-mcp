"""The shared tool call path for MCP, runner, and dashboard callers."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Coroutine
from itertools import count
from time import perf_counter
from traceback import format_tb
from typing import Any

from anyio import CancelScope, move_on_after
from pydantic import BaseModel, ValidationError

from aigod.contracts.common import Role
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Attribution, Event, EventSource, HubEventType
from aigod.contracts.logs import ActionRecord, Via
from aigod.contracts.ports import ManaLedger
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode, JsonlReader
from aigod.gods.permissions import can_use
from aigod.gods.registry import DASHBOARD_TOKEN_ENV, HUMAN_GOD_ID, GodIdentity
from aigod.tools._registry import ActionIntent, ToolContext, ToolResult, ToolSpec

logger = logging.getLogger(__name__)


class ToolPipeline:
    """One pipeline per hub, available to the runner as the tool_pipeline port."""

    def __init__(self, container: ServiceContainer) -> None:
        self._container = container
        self._sequences: dict[str, count] = {}

    async def call(
        self,
        identity: GodIdentity,
        tool_name: str,
        raw_args: dict[str, Any],
        via: Via | str,
    ) -> ToolResult:
        """Authorize an authenticated identity and execute its tool call."""
        start = perf_counter()
        try:
            identity = self._authenticate(identity)
            try:
                via = Via(via)
            except ValueError:
                raise HubError(HubErrorCode.BAD_ARGS, "unknown tool call entry point") from None
            registry = self._container.get("tool_registry")
            spec = registry.get(tool_name)
            if not can_use(identity.role, spec):
                raise HubError(HubErrorCode.FORBIDDEN_ROLE, "your role cannot use this tool")
            ctx = ToolContext(
                god=identity,
                container=self._container,
                episode=self._container.get("episode"),
                clock=self._container.get("clock"),
                bridge=self._container.get("bridge_port"),
            )
            return await self._execute(ctx, spec, raw_args, via, start)
        except HubError:
            raise
        except Exception as exc:
            raise _internal(tool_name, exc) from exc

    def _authenticate(self, identity: GodIdentity) -> GodIdentity:
        if isinstance(identity, GodIdentity):
            if (
                identity.god_id == HUMAN_GOD_ID
                and identity.role == Role.human
                and identity.config.token_env == DASHBOARD_TOKEN_ENV
            ):
                # The registry only issues the synthetic human through bearer auth.
                return identity
            registry = self._container.get("god_registry")
            try:
                if registry.is_enabled(identity.god_id):
                    return registry.get(identity.god_id)
            except HubError as exc:
                if exc.code != HubErrorCode.NOT_FOUND:
                    raise
        raise HubError(HubErrorCode.UNAUTHORIZED, "god is not authenticated or enabled")

    def _next_seq(self, episode: Episode) -> int:
        key = episode.record.episode_id
        if key not in self._sequences:
            records = JsonlReader(episode.path / "decisions.jsonl", ActionRecord)
            self._sequences[key] = count(max((row.seq for row in records), default=0) + 1)
        return next(self._sequences[key])

    async def _execute(
        self, ctx: ToolContext, spec: ToolSpec, raw_args: dict[str, Any], via: Via, start: float
    ) -> ToolResult:
        container = self._container
        if not spec.acting:
            args, _ = _parse_args(spec, raw_args)
            return await spec.handler(ctx, args)

        god_id = ctx.god.god_id
        gate = _optional(container, "turn_gate")
        ledger: ManaLedger | None = _optional(container, "mana_ledger")
        hooks = _optional(container, "pre_action_hooks") or ()
        log = _optional(container, "decision_log")
        # h10 publishes god_action as part of record(). The event bus also works on its own.
        bus = _optional(container, "event_bus") if log is None else None
        seq = self._next_seq(ctx.episode) if log is not None else None
        reservation_id = None
        intent = None
        arguments = {}
        cost = 0
        committed = False

        async def balance() -> int | None:
            if ledger is not None:
                try:
                    return await ledger.balance(god_id)
                except Exception as exc:
                    _internal("mana balance", exc)
            return None

        async def record(mana_left: int | None, error: HubError | None = None) -> None:
            if log is not None:
                try:
                    await log.record(
                        await _action_record(
                            ctx,
                            spec,
                            arguments,
                            intent,
                            via,
                            start,
                            seq,
                            cost if error is None else 0,
                            mana_left,
                            error,
                        )
                    )
                except Exception as exc:
                    _internal("decision record", exc)

        async def finalize() -> int | None:
            nonlocal committed
            if ledger is not None:
                await ledger.commit(reservation_id)
            committed = True
            mana_left = await balance()
            await record(mana_left)
            if bus is not None:
                try:
                    await _publish_action(bus, ctx, spec, arguments, cost)
                except Exception as exc:
                    _internal("action publish", exc)
            return mana_left

        async def cleanup(error: HubError | None) -> None:
            with move_on_after(5, shield=True) as deadline:
                if ledger is not None and reservation_id is not None:
                    try:
                        await ledger.refund(reservation_id)
                    except Exception as exc:
                        _internal("mana refund", exc)
                if log is not None and error is not None:
                    await record(await balance(), error)
            if deadline.cancelled_caught:
                logger.error("tool failure cleanup timed out")

        try:
            args, intent = _parse_args(spec, raw_args)
            arguments = args.model_dump(mode="json", exclude={"intent"})
            if gate is not None:
                await gate.check(ctx.god, spec)
            if ledger is not None:
                cost = ledger.price(god_id, spec.name, arguments)
                reservation_id, cancelled = await _finish_shielded(
                    ledger.reserve(god_id, cost, spec.name, ref_seq=seq)
                )
                if cancelled is not None:
                    raise cancelled
            for hook in hooks:
                await hook(ctx, spec, args)
            result = await spec.handler(ctx, args)
            mana_left, cancelled = await _finish_shielded(finalize())
            if cancelled is not None:
                raise cancelled
            if mana_left is not None:
                return ToolResult({**result.data, "mana_left": mana_left}, result.images)
            return result
        except (Exception, asyncio.CancelledError) as exc:
            error = None
            if not isinstance(exc, asyncio.CancelledError):
                error = exc if isinstance(exc, HubError) else _internal(spec.name, exc)
            if not committed and (reservation_id is not None or (log is not None and error)):
                _, cancelled = await _finish_shielded(cleanup(error))
                if cancelled is not None:
                    raise cancelled
            if error is None:
                raise
            if error is exc:
                raise
            raise error from exc


async def _finish_shielded[T](
    operation: Coroutine[Any, Any, T],
) -> tuple[T, asyncio.CancelledError | None]:
    """Finish a critical operation before delivering cancellation to its caller."""
    cancelled = None
    # AnyIO scopes and direct Task.cancel() need separate shields.
    with CancelScope(shield=True):
        task = asyncio.create_task(operation)
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError as exc:
                cancelled = exc
    return task.result(), cancelled


def _optional(container: ServiceContainer, name: str) -> Any:
    return container.get(name) if container.contains(name) else None


def _parse_args(spec: ToolSpec, raw_args: dict[str, Any]) -> tuple[BaseModel, str | None]:
    try:
        intent = None
        if spec.acting and isinstance(raw_args, dict):
            intent = ActionIntent(intent=raw_args.get("intent")).intent
            if "intent" not in spec.params.model_fields and "intent" in raw_args:
                raw_args = {key: value for key, value in raw_args.items() if key != "intent"}
        return spec.params.model_validate(raw_args), intent
    except ValidationError as exc:
        raise HubError(
            HubErrorCode.BAD_ARGS,
            "invalid tool arguments",
            {"issues": exc.errors(include_url=False, include_context=False, include_input=False)},
        ) from None


async def _world_time(ctx: ToolContext) -> dict[str, Any]:
    try:
        return await ctx.bridge.call("aigod_world_time", {})
    except HubError:
        return {}


async def _action_record(
    ctx: ToolContext,
    spec: ToolSpec,
    args: dict[str, Any],
    intent: str | None,
    via: Via,
    start: float,
    seq: int,
    cost: int,
    mana_left: int | None,
    error: HubError | None = None,
) -> ActionRecord:
    world_time = await _world_time(ctx)
    return ActionRecord(
        seq=seq,
        god_id=ctx.god.god_id,
        role=ctx.god.role,
        tool=spec.name,
        args=args,
        intent=intent,
        ok=error is None,
        error_code=error.code if error else None,
        cost=cost,
        mana_after=mana_left if mana_left is not None else 0,
        year=world_time.get("year"),
        wall_time=ctx.clock.now_wall(),
        rec_time=ctx.clock.rec_time(),
        latency_ms=int((perf_counter() - start) * 1000),
        via=via,
    )


async def _publish_action(
    bus: Any, ctx: ToolContext, spec: ToolSpec, args: dict, cost: int
) -> None:
    world_time = await _world_time(ctx)
    await bus.publish(
        Event(
            seq=1,  # The bus assigns the episode-wide sequence.
            type=HubEventType.god_action,
            source=EventSource.hub,
            year=world_time.get("year", 0),
            game_time=world_time.get("game_time", 0),
            wall_time=ctx.clock.now_wall(),
            rec_time=ctx.clock.rec_time(),
            x=args.get("x"),
            y=args.get("y"),
            text=f"{ctx.god.god_id} used {spec.name}",
            params={"tool": spec.name, "args": args, "cost": cost},
            caused_by=ctx.god.god_id,
            attribution=Attribution.direct,
            importance=30,
        )
    )


def _internal(operation: str, exc: Exception) -> HubError:
    logger.error("%s failed (%s)", operation, type(exc).__name__)
    # Exception messages can contain request data. Log only the traceback frames.
    logger.debug("Traceback for %s:\n%s", operation, "".join(format_tb(exc.__traceback__)))
    return HubError(HubErrorCode.INTERNAL, "tool call failed internally")
