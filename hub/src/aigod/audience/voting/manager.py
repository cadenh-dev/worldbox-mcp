"""In-memory viewer poll manager: open, count votes, overlay sync, close & execute."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import ValidationError

from aigod.audience.voting.models import PollOpenArgs, PollOptionInput
from aigod.contracts.common import Role
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Attribution, Event, EventSource, HubEventType
from aigod.contracts.overlay import OverlayMessage, PollMessage, PollOption
from aigod.contracts.ports import BridgePort
from aigod.core.container import ServiceContainer
from aigod.gods.permissions import can_use
from aigod.gods.registry import AUDIENCE_GOD_ID

logger = logging.getLogger(__name__)

OVERLAY_MIN_INTERVAL_S = 1.0
POLL_RESULT_IMPORTANCE = 45


@dataclass(frozen=True, slots=True)
class _PollOptionState:
    index: int
    label: str
    tool: str
    args: dict[str, Any]
    estimated_cost: int


@dataclass
class _PollState:
    poll_id: str
    question: str
    options: list[_PollOptionState]
    duration_s: int
    opened_at: float
    deadline: float
    state: Literal["open", "closing", "closed"] = "open"
    votes_by_voter: dict[str, int] = field(default_factory=dict)
    counts: list[int] = field(default_factory=list)
    winner_index: int | None = None
    executed: bool | None = None
    error_code: str | None = None
    timer_task: asyncio.Task[None] | None = None


class PollManager:
    """Manages one active viewer poll at a time and runs the winner via the tool pipeline."""

    def __init__(
        self,
        container: ServiceContainer,
        *,
        now: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._container = container
        self._now = now
        self._sleep = sleep
        self._lock = asyncio.Lock()
        self._overlay_lock = asyncio.Lock()
        self._next_id = 1
        self._active: _PollState | None = None
        self._last_overlay_at: float | None = None
        self._flush_task: asyncio.Task[None] | None = None

    def _optional(self, name: str) -> Any:
        return self._container.get(name) if self._container.contains(name) else None

    async def open(self, args: PollOpenArgs) -> dict[str, Any]:
        """Validate options, start a timed poll, send the open overlay card, and return snapshot."""
        stale_flush: asyncio.Task[None] | None = None
        async with self._lock:
            if self._active is not None and self._active.state != "closed":
                raise HubError(HubErrorCode.RATE_LIMITED, "a poll is already open")

            options = await self._validate_options(args.options)
            opened_at = self._now()
            poll = _PollState(
                poll_id=f"poll-{self._next_id}",
                question=args.question,
                options=options,
                duration_s=args.duration_s,
                opened_at=opened_at,
                deadline=opened_at + args.duration_s,
                counts=[0] * len(options),
            )
            self._next_id += 1
            self._active = poll
            if self._flush_task is not None and not self._flush_task.done():
                stale_flush = self._flush_task
            self._flush_task = None
            self._last_overlay_at = opened_at
            poll.timer_task = asyncio.create_task(self._run_timer(poll.poll_id, poll.duration_s))
            open_msg = self._poll_message(poll, now=opened_at)
            snapshot = self._snapshot(poll, now=opened_at)

        if stale_flush is not None:
            stale_flush.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await stale_flush

        await self._send_overlay_if_open(poll.poll_id, open_msg)
        return snapshot

    async def handle(self, event: object) -> None:
        """Process one event from the bus, counting `!vote <n>` when a poll is open."""
        parsed = _parse_vote_event(event)
        if parsed is None:
            return
        voter_key, choice = parsed

        msg_to_send: PollMessage | None = None
        poll_id: str | None = None
        async with self._lock:
            poll = self._active
            if poll is None or poll.state != "open":
                return
            if not (1 <= choice <= len(poll.options)):
                return
            previous = poll.votes_by_voter.get(voter_key)
            if previous == choice:
                return
            if previous is not None:
                poll.counts[previous - 1] -= 1
            poll.votes_by_voter[voter_key] = choice
            poll.counts[choice - 1] += 1

            poll_id = poll.poll_id
            now = self._now()
            if (
                self._last_overlay_at is None
                or (now - self._last_overlay_at) >= OVERLAY_MIN_INTERVAL_S
            ):
                if self._flush_task is not None and not self._flush_task.done():
                    self._flush_task.cancel()
                self._flush_task = None
                self._last_overlay_at = now
                msg_to_send = self._poll_message(poll, now=now)
            elif self._flush_task is None or self._flush_task.done():
                delay = max(0.0, OVERLAY_MIN_INTERVAL_S - (now - self._last_overlay_at))
                self._flush_task = asyncio.create_task(
                    self._flush_overlay_after(poll.poll_id, delay)
                )

        if msg_to_send is not None and poll_id is not None:
            await self._send_overlay_if_open(poll_id, msg_to_send)

    async def close(self, reason: Literal["timer", "tool"]) -> dict[str, Any]:
        """Close the open poll at most once, execute its winner via the pipeline, and publish."""
        flush_to_cancel: asyncio.Task[None] | None = None
        timer_to_cancel: asyncio.Task[None] | None = None
        current_task = asyncio.current_task()

        async with self._lock:
            poll = self._active
            if poll is None or poll.state != "open":
                if reason == "tool":
                    raise HubError(HubErrorCode.BAD_ARGS, "no open poll")
                return {}
            poll.state = "closing"
            if self._flush_task is not None and not self._flush_task.done():
                flush_to_cancel = self._flush_task
            self._flush_task = None
            if (
                poll.timer_task is not None
                and poll.timer_task is not current_task
                and not poll.timer_task.done()
            ):
                timer_to_cancel = poll.timer_task

        try:
            if flush_to_cancel is not None:
                flush_to_cancel.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await flush_to_cancel
            if timer_to_cancel is not None:
                timer_to_cancel.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await timer_to_cancel

            counts = list(poll.counts)
            total_votes = sum(counts)
            winner, winner_index = _pick_winner(poll.options, counts, total_votes)

            executed = False
            error_code: str | None = None
            if winner is not None:
                executed, error_code = await self._execute_winner(poll.poll_id, winner)

            poll.winner_index = winner_index
            poll.executed = executed
            poll.error_code = error_code
            poll.state = "closed"

            close_msg = self._poll_message(poll, now=self._now())
            snapshot = self._snapshot(poll, now=self._now())

            await self._publish_result(poll, winner, counts, total_votes, executed, error_code)
            await self._send_overlay(close_msg)
            return snapshot
        except asyncio.CancelledError:
            poll.executed = False
            poll.error_code = None
            poll.state = "closed"
            raise
        finally:
            if poll.state != "closed":
                poll.state = "closed"

    def status(self) -> dict[str, Any]:
        """Return `{active, poll}` for the current or last closed poll."""
        poll = self._active
        if poll is None:
            return {"active": False, "poll": None}
        now = self._now()
        return {
            "active": poll.state == "open",
            "poll": self._snapshot(poll, now=now),
        }

    async def aclose(self) -> None:
        """Cancel any active poll timer and pending overlay flush."""
        async with self._lock:
            flush_task = self._flush_task
            self._flush_task = None
            timer_task = self._active.timer_task if self._active is not None else None
        for task in (flush_task, timer_task):
            if task is not None and not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task

    async def _validate_options(self, options: list[PollOptionInput]) -> list[_PollOptionState]:
        registry = self._optional("tool_registry")
        if registry is None:
            raise HubError(HubErrorCode.INTERNAL, "tool registry is not available")
        ledger = self._optional("mana_ledger")
        audience_pool_max: int | None = None
        if ledger is not None:
            status_fn = getattr(ledger, "status", None)
            if callable(status_fn):
                status = await status_fn(AUDIENCE_GOD_ID)
                raw_max = status.get("max")
                if isinstance(raw_max, int) and not isinstance(raw_max, bool):
                    audience_pool_max = raw_max

        validated_options: list[_PollOptionState] = []
        for index, option in enumerate(options, start=1):
            try:
                spec = registry.get(option.tool)
            except HubError as exc:
                raise HubError(
                    HubErrorCode.BAD_ARGS,
                    f"option {index}: unknown tool {option.tool!r}",
                ) from exc

            if not spec.acting or not can_use(Role.audience, spec):
                raise HubError(
                    HubErrorCode.BAD_ARGS,
                    f"option {index}: audience cannot use tool {option.tool!r}",
                )

            clean_args = {key: value for key, value in option.args.items() if key != "intent"}
            try:
                parsed = spec.params.model_validate(clean_args)
            except ValidationError as exc:
                raise HubError(
                    HubErrorCode.BAD_ARGS,
                    f"option {index}: invalid arguments for {option.tool!r}",
                    {
                        "issues": exc.errors(
                            include_url=False, include_context=False, include_input=False
                        )
                    },
                ) from None

            arguments = parsed.model_dump(mode="json", exclude={"intent"})
            try:
                units = spec.cost_units(parsed) if spec.cost_units is not None else 1
            except HubError as exc:
                raise HubError(
                    HubErrorCode.BAD_ARGS,
                    f"option {index}: {exc.message}",
                ) from exc

            estimated_cost = 0
            if ledger is not None:
                quote_fn = getattr(ledger, "quote", None)
                if callable(quote_fn):
                    estimated_cost = quote_fn(
                        AUDIENCE_GOD_ID,
                        spec.name,
                        arguments,
                        price_key=spec.price_key,
                        units=units,
                    )
                    if audience_pool_max is not None and estimated_cost > audience_pool_max:
                        raise HubError(
                            HubErrorCode.BAD_ARGS,
                            (
                                f"option {index}: estimated cost {estimated_cost} exceeds "
                                f"audience max mana {audience_pool_max}"
                            ),
                            {
                                "option_index": index,
                                "estimated_cost": estimated_cost,
                                "max": audience_pool_max,
                            },
                        )

            validated_options.append(
                _PollOptionState(
                    index=index,
                    label=option.label,
                    tool=spec.name,
                    args=clean_args,
                    estimated_cost=estimated_cost,
                )
            )
        return validated_options

    async def _execute_winner(
        self, poll_id: str, winner: _PollOptionState
    ) -> tuple[bool, str | None]:
        pipeline = self._optional("tool_pipeline")
        registry = self._optional("god_registry")
        if pipeline is None or registry is None:
            logger.error(
                "poll %s winner %s skipped: missing tool_pipeline or god_registry",
                poll_id,
                winner.tool,
            )
            return False, HubErrorCode.INTERNAL.value

        try:
            await pipeline.call(
                registry.audience_identity(),
                winner.tool,
                {**winner.args, "intent": f"audience poll {poll_id}"},
                via="runner",
            )
            return True, None
        except asyncio.CancelledError:
            raise
        except HubError as exc:
            return False, exc.code.value
        except Exception:
            logger.exception("poll %s winner %s failed unexpectedly", poll_id, winner.tool)
            return False, HubErrorCode.INTERNAL.value

    async def _publish_result(
        self,
        poll: _PollState,
        winner: _PollOptionState | None,
        counts: list[int],
        total_votes: int,
        executed: bool,
        error_code: str | None,
    ) -> None:
        bus = self._optional("event_bus")
        if bus is None:
            return
        bridge = self._optional("bridge_port")
        year, game_time = await _read_world_time(bridge)
        params: dict[str, object] = {
            "poll_id": poll.poll_id,
            "question": poll.question,
            "winner_index": winner.index if winner is not None else None,
            "winner_label": winner.label if winner is not None else None,
            "tool": winner.tool if winner is not None else None,
            "args": dict(winner.args) if winner is not None else None,
            "counts": counts,
            "total_votes": total_votes,
            "executed": executed,
        }
        if error_code is not None:
            params["error_code"] = error_code

        if winner is None:
            text = f"Poll closed ({poll.question}): no votes"
        else:
            winner_votes = counts[winner.index - 1]
            text = (
                f"Poll closed ({poll.question}): {winner.label} won "
                f"({winner_votes}/{total_votes} votes)"
            )
        caused_by = AUDIENCE_GOD_ID if executed else None

        try:
            publish_hub = getattr(bus, "publish_hub", None)
            if callable(publish_hub):
                await publish_hub(
                    HubEventType.audience_vote_result.value,
                    source=EventSource.audience,
                    text=text,
                    params=params,
                    caused_by=caused_by,
                    attribution=Attribution.direct,
                    importance=None,
                    year=year,
                    game_time=game_time,
                )
            else:
                clock = self._optional("clock")
                if clock is None:
                    return
                await bus.publish(
                    Event(
                        seq=1,
                        type=HubEventType.audience_vote_result.value,
                        source=EventSource.audience,
                        year=year,
                        game_time=game_time,
                        wall_time=clock.now_wall(),
                        rec_time=clock.rec_time(),
                        text=text,
                        params=params,
                        caused_by=caused_by,
                        attribution=Attribution.direct,
                        importance=POLL_RESULT_IMPORTANCE,
                    )
                )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("failed to publish audience_vote_result for %s", poll.poll_id)

    async def _run_timer(self, poll_id: str, duration_s: int) -> None:
        try:
            await self._sleep(duration_s)
        except asyncio.CancelledError:
            return
        try:
            await self.close("timer")
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("poll %s timer close failed", poll_id)

    async def _flush_overlay_after(self, poll_id: str, delay: float) -> None:
        try:
            if delay > 0:
                await self._sleep(delay)
        except asyncio.CancelledError:
            return

        async with self._lock:
            poll = self._active
            if poll is None or poll.poll_id != poll_id or poll.state != "open":
                return
            now = self._now()
            self._last_overlay_at = now
            self._flush_task = None
            msg = self._poll_message(poll, now=now)

        await self._send_overlay_if_open(poll_id, msg)

    async def _send_overlay_if_open(self, poll_id: str, message: PollMessage) -> None:
        sink = self._optional("overlay_sink")
        if sink is None:
            return
        async with self._overlay_lock:
            poll = self._active
            if poll is None or poll.poll_id != poll_id or poll.state != "open":
                return
            await self._send_overlay_unlocked(sink, message)

    async def _send_overlay(self, message: PollMessage) -> None:
        sink = self._optional("overlay_sink")
        if sink is None:
            return
        async with self._overlay_lock:
            await self._send_overlay_unlocked(sink, message)

    async def _send_overlay_unlocked(self, sink: Any, message: PollMessage) -> None:
        try:
            await sink.send(OverlayMessage(message))
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("overlay poll update failed")

    def _poll_message(self, poll: _PollState, *, now: float) -> PollMessage:
        seconds_left = 0.0 if poll.state != "open" else max(0.0, poll.deadline - now)
        msg_state: Literal["open", "closed"] = "open" if poll.state == "open" else "closed"
        counts = list(poll.counts)
        return PollMessage(
            type="poll",
            poll_id=poll.poll_id,
            question=poll.question,
            state=msg_state,
            options=[
                PollOption(index=opt.index, label=opt.label, votes=counts[opt.index - 1])
                for opt in poll.options
            ],
            total_votes=sum(counts),
            seconds_left=seconds_left,
            winner_index=poll.winner_index if msg_state == "closed" else None,
            executed=poll.executed if msg_state == "closed" else None,
        )

    def _snapshot(self, poll: _PollState, *, now: float) -> dict[str, Any]:
        seconds_left = 0.0 if poll.state != "open" else max(0.0, poll.deadline - now)
        counts = list(poll.counts)
        snapshot: dict[str, Any] = {
            "poll_id": poll.poll_id,
            "question": poll.question,
            "state": poll.state,
            "duration_s": poll.duration_s,
            "seconds_left": seconds_left,
            "total_votes": sum(counts),
            "options": [
                {
                    "index": opt.index,
                    "label": opt.label,
                    "tool": opt.tool,
                    "args": dict(opt.args),
                    "estimated_cost": opt.estimated_cost,
                    "votes": counts[opt.index - 1],
                }
                for opt in poll.options
            ],
            "winner_index": poll.winner_index,
            "executed": poll.executed,
        }
        if poll.error_code is not None:
            snapshot["error_code"] = poll.error_code
        return snapshot


def _pick_winner(
    options: list[_PollOptionState], counts: list[int], total_votes: int
) -> tuple[_PollOptionState | None, int | None]:
    if total_votes <= 0:
        return None, None
    best_idx = 0
    for idx in range(1, len(counts)):
        if counts[idx] > counts[best_idx]:
            best_idx = idx
    winner = options[best_idx]
    return winner, winner.index


def _parse_vote_event(event: object) -> tuple[str, int] | None:
    if not isinstance(event, Event) or event.type != HubEventType.audience_message.value:
        return None
    params = event.params
    if not isinstance(params, dict) or params.get("command") != "vote":
        return None
    raw_args = params.get("args")
    if not isinstance(raw_args, list) or not raw_args:
        return None
    raw_choice = raw_args[0]
    if isinstance(raw_choice, bool):
        return None
    if isinstance(raw_choice, int):
        choice = raw_choice
    elif isinstance(raw_choice, str) and raw_choice.isascii() and raw_choice.isdigit():
        choice = int(raw_choice)
    else:
        return None

    user_id = params.get("user_id")
    if isinstance(user_id, str) and user_id != "":
        voter_key = f"id:{user_id}"
    else:
        platform = params.get("platform")
        user = params.get("user")
        if not isinstance(platform, str) or not platform or not isinstance(user, str) or not user:
            return None
        voter_key = f"{platform}:{user.casefold()}"
    return voter_key, choice


async def _read_world_time(bridge: BridgePort | None) -> tuple[int, float]:
    if bridge is None:
        return 0, 0.0
    try:
        result = await bridge.call("aigod_world_time", {})
    except Exception:
        return 0, 0.0
    if not isinstance(result, dict):
        return 0, 0.0
    raw_year = result.get("year")
    raw_time = result.get("game_time")
    year = raw_year if isinstance(raw_year, int) and not isinstance(raw_year, bool) else 0
    numeric = isinstance(raw_time, int | float) and not isinstance(raw_time, bool)
    game_time = float(raw_time) if numeric and math.isfinite(raw_time) else 0.0
    return year, game_time
