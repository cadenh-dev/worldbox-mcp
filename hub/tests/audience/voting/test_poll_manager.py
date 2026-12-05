"""Tests for `PollManager`: validation, votes, coalesced overlay, close, races, and shutdown."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from aigod.audience.voting.manager import PollManager
from aigod.audience.voting.models import PollOpenArgs
from aigod.contracts.common import Role
from aigod.contracts.config import ManaPool, TierName
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Attribution, Event, EventSource
from aigod.contracts.overlay import OverlayMessage, PollMessage
from aigod.core.config import load_balance, load_importance
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode, JsonlWriter
from aigod.core.testing import FixedClock, make_test_config_dir
from aigod.decisions.log import DecisionLog
from aigod.events.bus import InMemoryEventBus
from aigod.gods.registry import GodRegistry
from aigod.mana.ledger import ManaLedger
from aigod.mcp_server.pipeline import ToolPipeline
from aigod.tools import load_all

BLESS = {"power_id": "bless", "x": 30, "y": 31}
BOMB = {"power_id": "bomb", "x": 30, "y": 31}


class _FakeClock:
    def __init__(self, initial: float = 0.0) -> None:
        self.now = initial

    def __call__(self) -> float:
        return self.now


class _FakeSleep:
    def __init__(self, clock: _FakeClock) -> None:
        self.clock = clock
        self.delays: list[float] = []
        self._waiters: list[tuple[float, asyncio.Future[None]]] = []

    async def __call__(self, delay: float) -> None:
        self.delays.append(delay)
        target = self.clock.now + max(0.0, delay)
        future: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._waiters.append((target, future))
        await future

    def advance(self, seconds: float) -> None:
        self.clock.now += seconds
        remaining: list[tuple[float, asyncio.Future[None]]] = []
        for target, future in self._waiters:
            if future.done():
                continue
            if self.clock.now >= target:
                future.set_result(None)
            else:
                remaining.append((target, future))
        self._waiters = remaining


class _ListOverlaySink:
    def __init__(self) -> None:
        self.messages: list[OverlayMessage] = []

    async def send(self, message: OverlayMessage) -> None:
        self.messages.append(message)

    def polls(self) -> list[PollMessage]:
        return [m.root for m in self.messages if isinstance(m.root, PollMessage)]


@dataclass
class _Harness:
    container: ServiceContainer
    manager: PollManager
    clock: _FakeClock
    sleep: _FakeSleep
    sink: _ListOverlaySink
    ledger: ManaLedger
    bus: InMemoryEventBus
    episode_dir: Path
    bridge: Any
    pipeline: ToolPipeline


def _build_harness(
    tmp_path: Path,
    bridge: Any,
    config_dir: Path,
    *,
    audience_pool: ManaPool | None = None,
) -> _Harness:
    cfg_dir = make_test_config_dir(tmp_path)
    balance = load_balance(config_dir / "balance.toml")
    balance.power_tiers["bomb"] = TierName.major
    importance = load_importance(cfg_dir / "importance.toml")
    registry = GodRegistry(None, environ={})

    fixed_clock = FixedClock(datetime(2026, 12, 5, tzinfo=UTC), rec=10.0)
    episode = Episode.create(tmp_path / "episodes", "poll-test", now=fixed_clock.now_wall())
    ep_dir = episode.path

    bus = InMemoryEventBus(episode, importance, clock_of=lambda: fixed_clock)
    pool = audience_pool if audience_pool is not None else balance.audience
    ledger_clock = _FakeClock(0.0)
    ledger = ManaLedger(
        balance,
        registry,
        audience_pool=pool,
        writer=JsonlWriter(ep_dir / "mana.jsonl"),
        bus=bus,
        clock=fixed_clock,
        monotonic=ledger_clock,
    )
    decision_log = DecisionLog(episode)
    sink = _ListOverlaySink()

    container = ServiceContainer()
    container.set("episode", episode)
    container.set("clock", fixed_clock)
    container.set("bridge_port", bridge)
    container.set("event_bus", bus)
    container.set("god_registry", registry)
    container.set("tool_registry", load_all())
    container.set("mana_ledger", ledger)
    container.set("decision_log", decision_log)
    container.set("overlay_sink", sink)

    pipeline = ToolPipeline(container)
    container.set("tool_pipeline", pipeline)

    clock = _FakeClock(0.0)
    sleep = _FakeSleep(clock)
    manager = PollManager(container, now=clock, sleep=sleep)
    container.set("poll_manager", manager)
    return _Harness(
        container=container,
        manager=manager,
        clock=clock,
        sleep=sleep,
        sink=sink,
        ledger=ledger,
        bus=bus,
        episode_dir=ep_dir,
        bridge=bridge,
        pipeline=pipeline,
    )


def _records(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def _vote_event(
    *,
    platform: str = "twitch",
    user: str = "Viewer1",
    user_id: str | None = "u1",
    command: str | None = "vote",
    args: list[str] | None = None,
    text: str = "!vote 1",
    seq: int = 1,
) -> Event:
    params: dict[str, Any] = {"platform": platform, "user": user, "text": text}
    if user_id is not None:
        params["user_id"] = user_id
    if command is not None:
        params["command"] = command
    if args is not None:
        params["args"] = args
    return Event(
        seq=seq,
        type="audience_message",
        source=EventSource.audience,
        year=1,
        game_time=10.0,
        wall_time=datetime(2026, 12, 5, tzinfo=UTC),
        text=f"[{platform}] {user}: {text}",
        params=params,
        caused_by=None,
        attribution=Attribution.none,
        importance=10,
    )


def _two_options() -> dict[str, Any]:
    return {
        "question": "Which power?",
        "options": [
            {"label": "Blessing", "tool": "cast", "args": BLESS},
            {"label": "Bomb", "tool": "cast", "args": BOMB},
        ],
    }


async def test_open_validation_rejects_bad_counts_durations_tools_args_and_over_budget(
    tmp_path: Path, bridge: Any, config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = _build_harness(tmp_path, bridge, config_dir)
    try:
        # 1 option and 5 options rejected by PollOpenArgs
        with pytest.raises(ValidationError):
            PollOpenArgs.model_validate(
                {"question": "Q", "options": [{"label": "A", "tool": "cast", "args": BLESS}]}
            )
        with pytest.raises(ValidationError):
            PollOpenArgs.model_validate(
                {
                    "question": "Q",
                    "options": [
                        {"label": f"O{i}", "tool": "cast", "args": BLESS} for i in range(5)
                    ],
                }
            )
        # duration_s 19 and 121 rejected
        with pytest.raises(ValidationError):
            PollOpenArgs.model_validate({**_two_options(), "duration_s": 19})
        with pytest.raises(ValidationError):
            PollOpenArgs.model_validate({**_two_options(), "duration_s": 121})

        # Non-acting tool, disallowed tools, unknown tool, bad args, quote > max
        bad_cases = [
            {"label": "Speak", "tool": "speak", "args": {"text": "hi"}},
            {"label": "Prophesy", "tool": "prophesy", "args": {}},
            {"label": "Pause", "tool": "pause", "args": {}},
            {"label": "Trigger", "tool": "trigger_create", "args": {}},
            {"label": "Missing", "tool": "no_such_tool", "args": {}},
            {"label": "BadArgs", "tool": "cast", "args": {"power_id": "bless"}},
            {
                "label": "TooExpensive",
                "tool": "cast",
                "args": {**BLESS, "power_id": "tsar_bomba", "radius": 50},
            },
        ]
        for bad_opt in bad_cases:
            args = PollOpenArgs.model_validate(
                {
                    "question": "Q",
                    "options": [{"label": "Bless", "tool": "cast", "args": BLESS}, bad_opt],
                }
            )
            with pytest.raises(HubError) as exc:
                await h.manager.open(args)
            assert exc.value.code is HubErrorCode.BAD_ARGS
            assert "option 2" in exc.value.message.lower()

        # Verify ledger.price is never called by PollManager.open; estimated_cost matches quote
        def forbid_price(*_args: Any, **_kwargs: Any) -> int:
            raise AssertionError("ledger.price must not be called during poll_open")

        monkeypatch.setattr(h.ledger, "price", forbid_price)
        opened = await h.manager.open(PollOpenArgs.model_validate(_two_options()))
        assert opened["poll_id"] == "poll-1"
        assert opened["options"][0]["estimated_cost"] == h.ledger.quote(
            "audience", "cast", BLESS, price_key="power", units=1
        )
        assert opened["options"][1]["estimated_cost"] == h.ledger.quote(
            "audience", "cast", BOMB, price_key="power", units=1
        )

        # Second open while open -> RATE_LIMITED
        with pytest.raises(HubError) as second:
            await h.manager.open(PollOpenArgs.model_validate(_two_options()))
        assert second.value.code is HubErrorCode.RATE_LIMITED
    finally:
        await h.manager.aclose()


async def test_votes_replacement_filtering_and_overlay_coalescing(
    tmp_path: Path, bridge: Any, config_dir: Path
) -> None:
    h = _build_harness(tmp_path, bridge, config_dir)
    try:
        await h.manager.open(PollOpenArgs.model_validate(_two_options()))
        assert len(h.sink.polls()) == 1

        # !vote 1 counts
        await h.manager.handle(_vote_event(user="Alice", user_id="u1", args=["1"]))
        # Same user_id replaces vote to option 2 even if display name changes
        await h.manager.handle(_vote_event(user="AliceRenamed", user_id="u1", args=["2"]))
        # Replacement by platform:user when user_id is absent (case-insensitive)
        await h.manager.handle(
            _vote_event(platform="youtube", user="Bob", user_id=None, args=["2"])
        )
        await h.manager.handle(
            _vote_event(platform="youtube", user="bob", user_id=None, args=["1"])
        )
        # Ignored messages: out-of-range, non-int, empty args, plain chat
        await h.manager.handle(_vote_event(user_id="u3", args=["9"]))
        await h.manager.handle(_vote_event(user_id="u4", args=["x"]))
        await h.manager.handle(_vote_event(user_id="u5", args=[]))
        await h.manager.handle(_vote_event(user_id="u6", command=None, args=None, text="hello"))

        status = h.manager.status()
        assert status["active"] is True
        assert [opt["votes"] for opt in status["poll"]["options"]] == [1, 1]
        assert status["poll"]["total_votes"] == 2

        # 15 votes inside 1 second send at most 2 poll messages total (open + coalesced flush)
        for i in range(15):
            h.clock.now += 0.05
            await h.manager.handle(_vote_event(user=f"V{i}", user_id=f"voter-{i}", args=["1"]))
        # Advance past 1.0s so the scheduled flush runs
        await asyncio.sleep(0)
        h.sleep.advance(1.0)
        await asyncio.sleep(0)
        polls_sent = h.sink.polls()
        assert len(polls_sent) <= 2
        assert polls_sent[-1].total_votes == 17

        await h.manager.close("tool")
        # Votes after close are ignored
        await h.manager.handle(_vote_event(user_id="late", args=["2"]))
        assert h.manager.status()["poll"]["total_votes"] == 17
    finally:
        await h.manager.aclose()


async def test_overlay_send_failure_is_logged_and_does_not_break_voting(
    tmp_path: Path, bridge: Any, config_dir: Path, caplog: pytest.LogCaptureFixture
) -> None:
    h = _build_harness(tmp_path, bridge, config_dir)

    async def broken_send(_msg: OverlayMessage) -> None:
        raise RuntimeError("ws down")

    h.sink.send = broken_send  # type: ignore[method-assign]
    try:
        with caplog.at_level("ERROR"):
            opened = await h.manager.open(PollOpenArgs.model_validate(_two_options()))
            assert opened["state"] == "open"
            await h.manager.handle(_vote_event(user_id="u1", args=["1"]))
            closed = await h.manager.close("tool")
            assert closed["executed"] is True
        assert "overlay poll update failed" in caplog.text
    finally:
        await h.manager.aclose()


async def test_close_no_votes_tie_and_winner_execution(
    tmp_path: Path, bridge: Any, config_dir: Path
) -> None:
    h = _build_harness(tmp_path, bridge, config_dir)
    try:
        # 1. No votes -> nothing runs, executed false, winner_index null
        await h.manager.open(PollOpenArgs.model_validate(_two_options()))
        no_votes = await h.manager.close("tool")
        assert no_votes["winner_index"] is None
        assert no_votes["executed"] is False
        assert no_votes["total_votes"] == 0
        assert _records(h.episode_dir / "decisions.jsonl") == []

        events = _records(h.episode_dir / "events.jsonl")
        assert len(events) == 1
        result_evt = events[0]
        assert result_evt["type"] == "audience_vote_result"
        assert result_evt["source"] == "audience"
        assert result_evt["caused_by"] is None
        assert result_evt["attribution"] == "direct"
        assert result_evt["importance"] == 45
        assert result_evt["params"]["winner_index"] is None
        assert result_evt["params"]["winner_label"] is None
        assert result_evt["params"]["tool"] is None
        assert result_evt["params"]["args"] is None
        assert result_evt["params"]["executed"] is False
        assert "error_code" not in result_evt["params"]

        # 2. Tie picks lowest index and executes winner as audience
        await h.manager.open(PollOpenArgs.model_validate(_two_options()))
        await h.manager.handle(_vote_event(user_id="u1", args=["1"]))
        await h.manager.handle(_vote_event(user_id="u2", args=["2"]))
        closed = await h.manager.close("tool")
        assert closed["poll_id"] == "poll-2"
        assert closed["winner_index"] == 1
        assert closed["executed"] is True
        assert await h.ledger.balance("audience") == 95  # 100 - 5 (bless minor cost)

        decisions = _records(h.episode_dir / "decisions.jsonl")
        assert len(decisions) == 1
        assert decisions[0]["god_id"] == "audience"
        assert decisions[0]["role"] == "audience"
        assert decisions[0]["tool"] == "cast"

        events = _records(h.episode_dir / "events.jsonl")
        god_actions = [e for e in events if e["type"] == "god_action"]
        vote_results = [e for e in events if e["type"] == "audience_vote_result"]
        assert len(god_actions) == 1
        assert god_actions[0]["caused_by"] == "audience"
        assert len(vote_results) == 2
        assert vote_results[1]["caused_by"] == "audience"
        assert vote_results[1]["importance"] == 45
        assert vote_results[1]["params"]["executed"] is True
        assert vote_results[1]["params"]["winner_index"] == 1
    finally:
        await h.manager.aclose()


async def test_close_cooldown_empty_pool_and_bridge_failure(
    tmp_path: Path, bridge: Any, config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Cooldown error on second major cast
    h = _build_harness(tmp_path / "cd", bridge, config_dir)
    try:
        opts = {
            "question": "Bomb?",
            "options": [
                {"label": "Bomb", "tool": "cast", "args": BOMB},
                {"label": "Bless", "tool": "cast", "args": BLESS},
            ],
        }
        await h.manager.open(PollOpenArgs.model_validate(opts))
        await h.manager.handle(_vote_event(user_id="u1", args=["1"]))
        first = await h.manager.close("tool")
        assert first["executed"] is True

        await h.manager.open(PollOpenArgs.model_validate(opts))
        await h.manager.handle(_vote_event(user_id="u1", args=["1"]))
        second = await h.manager.close("tool")
        assert second["executed"] is False
        assert second["error_code"] == "COOLDOWN"
    finally:
        await h.manager.aclose()

    # Empty pool -> INSUFFICIENT_MANA
    h_empty = _build_harness(
        tmp_path / "empty",
        bridge,
        config_dir,
        audience_pool=ManaPool(start=0, max=200, regen_per_year=0),
    )
    try:
        await h_empty.manager.open(PollOpenArgs.model_validate(_two_options()))
        await h_empty.manager.handle(_vote_event(user_id="u1", args=["1"]))
        res = await h_empty.manager.close("tool")
        assert res["executed"] is False
        assert res["error_code"] == "INSUFFICIENT_MANA"
    finally:
        await h_empty.manager.aclose()

    # Bridge failure -> executed False and pipeline refunds mana (balance unchanged)
    h_fail = _build_harness(tmp_path / "fail", bridge, config_dir)
    original_call = bridge.call

    async def fail_power(name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "invoke_power":
            raise HubError(HubErrorCode.GAME_REJECTED, "rejected by game")
        return await original_call(name, args)

    monkeypatch.setattr(bridge, "call", fail_power)
    try:
        await h_fail.manager.open(PollOpenArgs.model_validate(_two_options()))
        await h_fail.manager.handle(_vote_event(user_id="u1", args=["1"]))
        res = await h_fail.manager.close("tool")
        assert res["executed"] is False
        assert res["error_code"] == "GAME_REJECTED"
        assert await h_fail.ledger.balance("audience") == 100
        assert h_fail.ledger.open_reservations() == 0
    finally:
        await h_fail.manager.aclose()


async def test_concurrent_timer_and_poll_close_run_winner_once(
    tmp_path: Path, bridge: Any, config_dir: Path
) -> None:
    h = _build_harness(tmp_path, bridge, config_dir)
    try:
        with pytest.raises(HubError) as no_poll:
            await h.manager.close("tool")
        assert no_poll.value.code is HubErrorCode.BAD_ARGS

        await h.manager.open(PollOpenArgs.model_validate({**_two_options(), "duration_s": 20}))
        await h.manager.handle(_vote_event(user_id="u1", args=["1"]))

        # Race timer and poll_close at the exact same moment
        h.sleep.advance(20.0)
        timer_result, tool_result = await asyncio.gather(
            h.manager.close("timer"),
            h.manager.close("tool"),
            return_exceptions=True,
        )
        # Exactly one succeeds; the loser either gets {} (timer) or BAD_ARGS (tool)
        if isinstance(tool_result, HubError):
            assert tool_result.code is HubErrorCode.BAD_ARGS
            assert isinstance(timer_result, dict) and timer_result["executed"] is True
        else:
            assert isinstance(tool_result, dict) and tool_result["executed"] is True
            assert timer_result == {}

        assert len(_records(h.episode_dir / "decisions.jsonl")) == 1
        vote_results = [
            e
            for e in _records(h.episode_dir / "events.jsonl")
            if e["type"] == "audience_vote_result"
        ]
        assert len(vote_results) == 1
    finally:
        await h.manager.aclose()


async def test_timer_autoclose_aclose_and_cancellation_during_winner_call(
    tmp_path: Path, bridge: Any, config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Auto-close after duration_s
    h = _build_harness(tmp_path / "auto", bridge, config_dir)
    try:
        await h.manager.open(PollOpenArgs.model_validate({**_two_options(), "duration_s": 20}))
        await asyncio.sleep(0)
        await h.manager.handle(_vote_event(user_id="u1", args=["1"]))
        assert h.sleep.delays == [20]
        h.sleep.advance(20.0)
        timer_task = h.manager._active.timer_task
        assert timer_task is not None
        await asyncio.wait_for(timer_task, timeout=5)
        status = h.manager.status()
        assert status["active"] is False
        assert status["poll"]["state"] == "closed"
        assert status["poll"]["executed"] is True
        assert status["poll"]["seconds_left"] == 0.0
    finally:
        await h.manager.aclose()

    # 2. aclose cancels timer and pending overlay flush
    h_aclose = _build_harness(tmp_path / "aclose", bridge, config_dir)
    await h_aclose.manager.open(PollOpenArgs.model_validate({**_two_options(), "duration_s": 30}))
    await h_aclose.manager.handle(_vote_event(user_id="u1", args=["1"]))
    timer_task = h_aclose.manager._active.timer_task
    flush_task = h_aclose.manager._flush_task
    assert timer_task is not None and not timer_task.done()
    assert flush_task is not None and not flush_task.done()
    await h_aclose.manager.aclose()
    assert timer_task.cancelled() or timer_task.done()
    assert flush_task.cancelled() or flush_task.done()

    # 3. Cancellation during winner's call marks poll closed and leaves no open reservation
    h_cancel = _build_harness(tmp_path / "cancel", bridge, config_dir)
    entered = asyncio.Event()
    original_call = bridge.call

    async def block_power(name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "invoke_power":
            entered.set()
            await asyncio.Future()
        return await original_call(name, args)

    monkeypatch.setattr(bridge, "call", block_power)
    try:
        await h_cancel.manager.open(PollOpenArgs.model_validate(_two_options()))
        await h_cancel.manager.handle(_vote_event(user_id="u1", args=["1"]))
        close_task = asyncio.create_task(h_cancel.manager.close("tool"))
        await asyncio.wait_for(entered.wait(), timeout=5)
        assert h_cancel.ledger.open_reservations() == 1
        assert await h_cancel.ledger.balance("audience") == 95
        close_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await close_task
        assert h_cancel.manager.status()["active"] is False
        assert h_cancel.manager.status()["poll"]["state"] == "closed"
        assert h_cancel.ledger.open_reservations() == 0
        assert await h_cancel.ledger.balance("audience") == 100
    finally:
        await h_cancel.manager.aclose()


def test_audience_cannot_use_poll_tools() -> None:
    registry = load_all()
    for name in ("poll_open", "poll_close", "poll_status"):
        spec = registry.get(name)
        assert spec.group == "audience"
        assert spec.roles is not None
        assert Role.audience not in spec.roles


async def test_unexpected_winner_exception_returns_internal_without_raising(
    tmp_path: Path,
    bridge: Any,
    config_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    h = _build_harness(tmp_path, bridge, config_dir)

    async def explode(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("boom")

    monkeypatch.setattr(h.pipeline, "call", explode)
    try:
        assert h.manager.status() == {"active": False, "poll": None}
        await h.manager.open(PollOpenArgs.model_validate({**_two_options(), "duration_s": 30}))
        h.clock.now = 12.5
        mid_status = h.manager.status()
        assert mid_status["active"] is True
        assert mid_status["poll"]["seconds_left"] == 17.5

        await h.manager.handle(_vote_event(user_id="u1", args=["1"]))
        with caplog.at_level("ERROR"):
            res = await h.manager.close("tool")
        assert res["executed"] is False
        assert res["error_code"] == "INTERNAL"
        assert res["seconds_left"] == 0.0
        assert "failed unexpectedly" in caplog.text
    finally:
        await h.manager.aclose()
