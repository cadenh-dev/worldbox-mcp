"""Tests for `aigod.studio.interviews.service` and `aigod.tools.interviews`."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fakes.client import FakeBridgeClient
from fakes.fake_world import FakeWorld

from aigod.contracts.common import Role
from aigod.contracts.config import GodConfig, ImportanceConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Event
from aigod.contracts.overlay import OverlayMessage, SubtitleMessage
from aigod.contracts.studio import Cue, CueKind
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode, JsonlReader
from aigod.core.testing import make_test_config_dir
from aigod.events.bus import InMemoryEventBus
from aigod.gods.registry import GodIdentity
from aigod.studio.cues.log import CueLog
from aigod.studio.interviews.service import PRIORITY, InterviewService, provide
from aigod.studio.tts import create_tts_engine
from aigod.tools._registry import ToolContext, load_all


class FakeClock:
    def __init__(self, start: datetime | None = None, rec: float | None = 12.5) -> None:
        self.now = start or datetime(2026, 12, 4, 12, 0, 0, tzinfo=UTC)
        self._rec = rec

    def now_wall(self) -> datetime:
        return self.now

    def rec_time(self) -> float | None:
        return self._rec

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


class FakeOverlaySink:
    def __init__(self) -> None:
        self.messages: list[OverlayMessage] = []

    async def send(self, message: OverlayMessage) -> None:
        self.messages.append(message)


def _event(**overrides: object) -> Event:
    data: dict[str, object] = {
        "seq": 1,
        "type": "king_killed",
        "source": "game",
        "year": 14,
        "game_time": 140.0,
        "wall_time": "2026-12-03T19:40:00Z",
        "x": 20,
        "y": 20,
        "actor_ids": [],
        "text": "King Bob was killed",
        "params": {},
        "caused_by": None,
        "attribution": "none",
        "importance": 75,
    }
    data.update(overrides)
    return Event.model_validate(data)


def _setup_episode(tmp_path: Path, clock: FakeClock) -> tuple[Episode, CueLog, Any]:
    episode = Episode.create(tmp_path / "episodes", "ep001", now=clock.now_wall())
    cue_log = CueLog(clock=clock, episode=episode)
    tts_engine = create_tts_engine(
        "null",
        output_dir=episode.path / "audio" / "tmp",
        cache_dir=episode.path / "audio" / "cache",
    )
    return episode, cue_log, tts_engine


@pytest.mark.asyncio
async def test_interview_output_actor_path_and_no_god_spoke(
    bridge: FakeBridgeClient, fake_world: FakeWorld, tmp_path: Path
) -> None:
    clock = FakeClock(rec=42.0)
    episode, cue_log, tts_engine = _setup_episode(tmp_path, clock)
    sink = FakeOverlaySink()
    bus = InMemoryEventBus(
        episode, ImportanceConfig(importance={}, attribution={}), clock_of=lambda: clock
    )

    published: list[Event] = []

    async def collect() -> None:
        async with bus.subscribe() as sub:
            async for ev in sub:
                published.append(ev)

    collector = asyncio.create_task(collect())
    await asyncio.sleep(0)

    actor = next(a for a in fake_world.actors if a.alive)
    event = _event(seq=10, actor_ids=[actor.id], x=actor.x, y=actor.y)

    service = InterviewService(
        clock=clock,
        episode=episode,
        engine_name="null",
        tts_engine=tts_engine,
        cue_log=cue_log,
        bridge=bridge,
        event_bus=bus,
        overlay_sink=sink,
    )
    service.record_event(event)

    result = await service.interview_unit()
    await asyncio.sleep(0)
    collector.cancel()
    with pytest.raises(asyncio.CancelledError):
        await collector

    assert result.actor_id == actor.id
    assert result.name == actor.name
    assert result.event_seq == 10
    assert 1 <= len(result.lines) <= 2

    wav_file = episode.path / "audio" / f"{result.cue_id}.wav"
    assert wav_file.is_file()

    cues = list(JsonlReader(episode.path / "cues.jsonl", Cue))
    assert len(cues) == 1
    cue = cues[0]
    assert cue.kind == CueKind.speech
    assert cue.god_id is None
    assert cue.text == " ".join(result.lines)
    assert cue.x == actor.x
    assert cue.y == actor.y
    assert cue.params["speaker"] == actor.name
    assert cue.params["actor_id"] == actor.id
    assert cue.params["event_seq"] == 10
    assert cue.params["duration_s"] == pytest.approx(result.duration_s)

    assert len(sink.messages) == 1
    sub_msg = sink.messages[0].root
    assert isinstance(sub_msg, SubtitleMessage)
    assert sub_msg.text == " ".join(result.lines)
    assert sub_msg.speaker == actor.name
    assert sub_msg.duration_s == pytest.approx(result.duration_s)

    markers = fake_world.ext["markers"]["items"]
    assert len(markers) == 1
    assert markers[0]["kind"] == "bubble"
    assert markers[0]["actor_id"] == actor.id
    assert markers[0]["text"] == result.lines[0][:120]
    assert markers[0]["color_hex"] == "#FFFFFF"

    assert all(ev.type != "god_spoke" for ev in published)


@pytest.mark.asyncio
async def test_interview_idless_unit_bubble_at_xy_and_marker_error_ignored(
    tmp_path: Path,
) -> None:
    clock = FakeClock(rec=5.0)
    episode, cue_log, tts_engine = _setup_episode(tmp_path, clock)
    marker_calls: list[dict[str, Any]] = []

    class FakeBridge:
        async def call(self, command: str, args: dict[str, Any]) -> dict[str, Any]:
            if command == "query_actors":
                return {
                    "items": [
                        {"name": "Tarin", "asset_id": "human", "kingdom_id": 3, "x": 14, "y": 18}
                    ]
                }
            if command == "list_kingdoms":
                return {"items": [{"id": 3, "name": "Solis"}]}
            if command == "aigod_marker_show":
                marker_calls.append(args)
                raise HubError(HubErrorCode.GAME_REJECTED, "markers full")
            raise AssertionError(f"unexpected command: {command}")

    service = InterviewService(
        clock=clock,
        episode=episode,
        engine_name="null",
        tts_engine=tts_engine,
        cue_log=cue_log,
        bridge=FakeBridge(),
    )
    service.record_event(_event(seq=22, actor_ids=[], x=12, y=15))

    result = await service.interview_unit()
    assert result.actor_id is None
    assert result.name == "Tarin"
    assert result.kingdom_id == 3

    cues = list(JsonlReader(episode.path / "cues.jsonl", Cue))
    assert cues[0].params["actor_id"] is None

    assert len(marker_calls) == 1
    assert "actor_id" not in marker_calls[0]
    assert marker_calls[0]["x"] == 14
    assert marker_calls[0]["y"] == 18


@pytest.mark.asyncio
async def test_interview_missing_dependencies_and_rate_limits(
    bridge: FakeBridgeClient, fake_world: FakeWorld, tmp_path: Path
) -> None:
    clock = FakeClock()
    episode, cue_log, tts_engine = _setup_episode(tmp_path, clock)

    for missing, kwargs in [
        ("tts_engine", {"cue_log": cue_log, "bridge": bridge}),
        ("cue_log", {"tts_engine": tts_engine, "bridge": bridge}),
        ("bridge", {"tts_engine": tts_engine, "cue_log": cue_log}),
    ]:
        svc = InterviewService(clock=clock, episode=episode, engine_name="null", **kwargs)
        with pytest.raises(HubError) as exc_info:
            await svc.interview_unit()
        assert exc_info.value.code == HubErrorCode.NOT_FOUND
        assert missing in exc_info.value.message

    actor = next(a for a in fake_world.actors if a.alive)
    event = _event(seq=30, actor_ids=[actor.id], x=actor.x, y=actor.y)

    gate = asyncio.Event()
    entered = asyncio.Event()

    class SlowTts:
        async def synthesize(self, text: str, voice_id: str) -> Path:
            entered.set()
            await gate.wait()
            return await tts_engine.synthesize(text, voice_id)

    slow_svc = InterviewService(
        clock=clock,
        episode=episode,
        engine_name="null",
        tts_engine=SlowTts(),
        cue_log=cue_log,
        bridge=bridge,
    )
    slow_svc.record_event(event)

    first_task = asyncio.create_task(slow_svc.interview_unit())
    await entered.wait()
    with pytest.raises(HubError) as concurrent_exc:
        await slow_svc.interview_unit()
    assert concurrent_exc.value.code == HubErrorCode.RATE_LIMITED

    gate.set()
    await first_task

    clock.advance(19.0)
    with pytest.raises(HubError) as cooldown_exc:
        await slow_svc.interview_unit()
    assert cooldown_exc.value.code == HubErrorCode.RATE_LIMITED

    clock.advance(1.0)
    second = await slow_svc.interview_unit()
    assert second.actor_id == actor.id


@pytest.mark.asyncio
async def test_tool_registration_roles_and_provide(
    bridge: FakeBridgeClient, fake_world: FakeWorld, tmp_path: Path
) -> None:
    cfg_dir = make_test_config_dir(tmp_path / "cfg")
    assert cfg_dir.is_dir()

    registry = load_all()
    spec = registry.get("interview_unit")
    assert spec.group == "speech"
    assert spec.acting is False
    assert spec.price_key is None

    for role in (Role.director, Role.narrator, Role.human):
        ident = GodIdentity(
            god_id=role.value,
            role=role,
            patron_kingdom_id=None,
            config=GodConfig(id=role.value, role=role, token_env="TEST_TOKEN", persona="test"),
        )
        assert any(tool.name == "interview_unit" for tool in registry.list_for(ident))

    for role in (Role.god, Role.observer):
        ident = GodIdentity(
            god_id=role.value,
            role=role,
            patron_kingdom_id=None,
            config=GodConfig(id=role.value, role=role, token_env="TEST_TOKEN", persona="test"),
        )
        assert all(tool.name != "interview_unit" for tool in registry.list_for(ident))

    clock = FakeClock()
    episode, cue_log, tts_engine = _setup_episode(tmp_path, clock)
    container = ServiceContainer()
    container.set("clock", clock)
    container.set("episode", episode)
    container.set("cue_log", cue_log)
    container.set("tts_engine", tts_engine)
    container.set("bridge_port", bridge)

    assert PRIORITY == 41
    provide(container, SimpleNamespace(tts=SimpleNamespace(engine="null")))  # type: ignore[arg-type]
    svc: InterviewService = container.get("interviews")
    actor = next(a for a in fake_world.actors if a.alive)
    svc.record_event(_event(seq=99, actor_ids=[actor.id], x=actor.x, y=actor.y))

    ctx = ToolContext(
        god=GodIdentity(
            god_id="director",
            role=Role.director,
            patron_kingdom_id=None,
            config=GodConfig(
                id="director", role=Role.director, token_env="TEST_TOKEN", persona="test"
            ),
        ),
        container=container,
        episode=episode,
        clock=clock,
        bridge=bridge,
    )
    params = spec.params.model_validate({})
    tool_res = await spec.handler(ctx, params)
    assert tool_res.data["actor_id"] == actor.id
    assert tool_res.data["event_seq"] == 99
