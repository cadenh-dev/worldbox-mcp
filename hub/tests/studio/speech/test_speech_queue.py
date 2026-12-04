"""Tests for `SpeechQueue`: order, cue times, rate limits, bubbles, events, and warmup."""

from __future__ import annotations

import asyncio
import contextlib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fakes.client import FakeBridgeClient
from fakes.fake_bridge import make_app
from fakes.fake_world import FakeWorld
from speech_support import (
    FakeOverlaySink,
    FakeSpeechEventBus,
    SpyBridge,
    SpyTtsEngine,
    make_character_sheet,
)

from aigod.contracts.common import Emotion
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Attribution, HubEventType
from aigod.contracts.overlay import SpeakEndMessage, SpeakStartMessage
from aigod.contracts.studio import Cue, CueKind, Focus, SpeechRequest
from aigod.core.episode import Episode, JsonlReader
from aigod.core.testing import FixedClock
from aigod.studio.characters.store import CharacterStore
from aigod.studio.cues import CueLog
from aigod.studio.speech import SpeechQueue
from aigod.studio.tts import NullTts, wav_duration


async def _instant_sleep(_seconds: float) -> None:
    await asyncio.sleep(0)


def _make_clock(rec: float | None = 10.0) -> FixedClock:
    return FixedClock(datetime(2026, 12, 4, 10, 0, 0, tzinfo=UTC), rec=rec)


def _read_cues(episode: Episode) -> list[Cue]:
    return list(JsonlReader(episode.path / "cues.jsonl", Cue))


async def test_overlay_order_back_to_back_cues_wav_copy_and_events(
    tmp_path: Path,
    bridge: FakeBridgeClient,
) -> None:
    episode = Episode.create(tmp_path / "episodes", "speech-order")
    clock = _make_clock(rec=10.0)
    cue_log = CueLog(clock, episode)
    overlay = FakeOverlaySink()
    bus = FakeSpeechEventBus()
    engine = NullTts(
        output_dir=episode.path / "audio" / "tmp",
        cache_dir=episode.path / "audio" / "cache",
    )
    sleep_calls: list[float] = []

    async def record_sleep(seconds: float) -> None:
        sleep_calls.append(seconds)
        await asyncio.sleep(0)

    queue = SpeechQueue(
        engine=engine,
        clock=clock,
        episode=episode,
        engine_name="null",
        cue_log=cue_log,
        overlay_sink=overlay,
        event_bus=bus,
        bridge=bridge,
        sleep=record_sleep,
    )

    worker = asyncio.create_task(queue.run())
    try:
        await queue.enqueue(
            "ignis",
            SpeechRequest(
                text="**Burn** the valley -> ash!",
                emotion=Emotion.angry,
                focus=Focus(x=12, y=34),
            ),
        )
        await queue.enqueue(
            "aqua",
            SpeechRequest(text="Cool the embers & wait.", emotion=Emotion.pleased),
        )
        await queue.drain()

        clock.advance(20.0)
        await queue.enqueue("ignis", SpeechRequest(text="Rise again."))
        await queue.drain()
    finally:
        worker.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await worker

    # Overlay order: start1, end1, start2, end2, start3, end3
    assert [type(msg.root) for msg in overlay.messages] == [
        SpeakStartMessage,
        SpeakEndMessage,
        SpeakStartMessage,
        SpeakEndMessage,
        SpeakStartMessage,
        SpeakEndMessage,
    ]
    starts = [msg.root for msg in overlay.messages if isinstance(msg.root, SpeakStartMessage)]
    ends = [msg.root for msg in overlay.messages if isinstance(msg.root, SpeakEndMessage)]
    assert [(s.cue_id, s.god_id) for s in starts] == [(e.cue_id, e.god_id) for e in ends]

    cues = _read_cues(episode)
    assert len(cues) == 3
    assert all(cue.kind == CueKind.speech for cue in cues)
    assert cues[0].start_rec == pytest.approx(10.0)
    assert cues[1].start_rec == pytest.approx(cues[0].end_rec)
    assert cues[2].start_rec == pytest.approx(30.0)
    assert cues[0].x == 12 and cues[0].y == 34

    # Cleaned text stored everywhere, and WAV copied to episodes/<id>/audio/<cue_id>.wav
    assert cues[0].text == "Burn the valley to ash!"
    assert cues[1].text == "Cool the embers and wait."
    for cue, start_msg, ev, slept in zip(cues, starts, bus.events, sleep_calls, strict=True):
        wav_path = episode.path / "audio" / f"{cue.cue_id}.wav"
        assert wav_path.is_file()
        expected_dur = wav_duration(wav_path)
        assert start_msg.duration_s == pytest.approx(expected_dur)
        assert slept == pytest.approx(expected_dur)
        assert start_msg.audio_url == f"/media/{episode.record.episode_id}/audio/{cue.cue_id}.wav"
        assert ev.type == HubEventType.god_spoke
        assert ev.attribution == Attribution.direct
        assert ev.importance == 35
        assert ev.params == {
            "text": cue.text,
            "emotion": cue.emotion.value if cue.emotion else "neutral",
            "cue_id": cue.cue_id,
            "duration_s": expected_dur,
        }
    assert bus.events[0].x == 12 and bus.events[0].y == 34
    assert bus.events[0].text == "ignis: Burn the valley to ash!"


async def test_per_god_rate_limit_and_global_queue_limit(tmp_path: Path) -> None:
    episode = Episode.create(tmp_path / "episodes", "limits")
    clock = _make_clock(rec=0.0)
    engine = SpyTtsEngine(tmp_path / "tts")
    queue = SpeechQueue(
        engine=engine,
        clock=clock,
        episode=episode,
        sleep=_instant_sleep,
    )

    # Per-god 8s rate limit.
    await queue.enqueue("ignis", SpeechRequest(text="First line."))
    clock.advance(7.9)
    with pytest.raises(HubError) as exc:
        await queue.enqueue("ignis", SpeechRequest(text="Too early."))
    assert exc.value.code == HubErrorCode.RATE_LIMITED

    # Different god is unaffected.
    await queue.enqueue("aqua", SpeechRequest(text="My turn."))

    # At 8.0s, ignis may speak again.
    clock.advance(0.1)
    await queue.enqueue("ignis", SpeechRequest(text="Right on time."))

    # Fill remaining 3 of 6 global queue slots (currently 3 items queued).
    await queue.enqueue("terra", SpeechRequest(text="Four."))
    await queue.enqueue("ventus", SpeechRequest(text="Five."))
    await queue.enqueue("sol", SpeechRequest(text="Six."))
    assert queue.pending == 6

    # 7th item hits the 6-line queue limit without updating luna's rate-limit timestamp.
    with pytest.raises(HubError) as full_exc:
        await queue.enqueue("luna", SpeechRequest(text="Seven."))
    assert full_exc.value.code == HubErrorCode.RATE_LIMITED

    # Drain queue, then luna can immediately enqueue.
    worker = asyncio.create_task(queue.run())
    try:
        await queue.drain()
        assert queue.pending == 0
        await queue.enqueue("luna", SpeechRequest(text="Now there is room."))
        await queue.drain()
    finally:
        worker.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await worker


async def test_rejects_over_280_and_empty_cleanup_before_synthesis(tmp_path: Path) -> None:
    episode = Episode.create(tmp_path / "episodes", "bad-text")
    clock = _make_clock(rec=0.0)
    engine = SpyTtsEngine(tmp_path / "tts")
    queue = SpeechQueue(engine=engine, clock=clock, episode=episode, sleep=_instant_sleep)

    too_long = SpeechRequest.model_construct(text="x" * 281, emotion=Emotion.neutral)
    with pytest.raises(HubError) as exc:
        await queue.enqueue("ignis", too_long)
    assert exc.value.code == HubErrorCode.BAD_ARGS

    with pytest.raises(HubError) as empty_exc:
        await queue.enqueue("ignis", SpeechRequest(text="   ***   "))
    assert empty_exc.value.code == HubErrorCode.BAD_ARGS

    # Neither failure consumed ignis's rate limit or triggered synthesis.
    assert engine.synth_calls == []
    await queue.enqueue("ignis", SpeechRequest(text="Valid line."))
    assert queue.pending == 1


async def test_character_sheet_and_missing_sheet_voice_selection(tmp_path: Path) -> None:
    episode = Episode.create(tmp_path / "episodes", "voices")
    clock = _make_clock(rec=1.0)
    store = CharacterStore(tmp_path / "data")
    store.save(
        make_character_sheet(
            "ignis",
            name="Lord Ignis",
            color_hex="#FF3300",
            engine="kokoro",
            voice_id="bm_george",
            speed=1.25,
            pitch=-3.0,
        )
    )
    engine = SpyTtsEngine(tmp_path / "tts")
    bus = FakeSpeechEventBus()
    cue_log = CueLog(clock, episode)
    queue = SpeechQueue(
        engine=engine,
        clock=clock,
        episode=episode,
        engine_name="null",
        character_store=store,
        cue_log=cue_log,
        event_bus=bus,
        sleep=_instant_sleep,
    )

    worker = asyncio.create_task(queue.run())
    try:
        await queue.enqueue("ignis", SpeechRequest(text="Flame speaks."))
        await queue.enqueue("nameless", SpeechRequest(text="Default speaks."))
        await queue.drain()
    finally:
        worker.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await worker

    assert engine.synth_calls == [
        ("Flame speaks.", "bm_george", 1.25, -3.0),
        ("Default speaks.", "null_default", 1.0, 0.0),
    ]
    assert bus.events[0].text == "Lord Ignis: Flame speaks."
    assert bus.events[1].text == "nameless: Default speaks."

    # Minimal TtsEngine protocol implementation without speed/pitch kwargs also works.
    basic_engine = SpyTtsEngine(tmp_path / "tts_basic", accept_speed_pitch=False)
    basic_queue = SpeechQueue(
        engine=basic_engine,
        clock=clock,
        episode=episode,
        engine_name="null",
        sleep=_instant_sleep,
    )
    basic_worker = asyncio.create_task(basic_queue.run())
    try:
        await basic_queue.enqueue("ignis", SpeechRequest(text="Minimal engine."))
        await basic_queue.drain()
    finally:
        basic_worker.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await basic_worker
    assert basic_engine.synth_calls == [("Minimal engine.", "null_default", None, None)]


async def test_bubble_skipped_without_target_and_cached_when_unknown_command(
    tmp_path: Path,
    bridge: FakeBridgeClient,
) -> None:
    episode = Episode.create(tmp_path / "episodes", "bubble-absent")
    clock = _make_clock(rec=0.0)
    spy_bridge = SpyBridge(bridge)
    overlay = FakeOverlaySink()
    engine = SpyTtsEngine(tmp_path / "tts", duration_s=0.2)
    queue = SpeechQueue(
        engine=engine,
        clock=clock,
        episode=episode,
        overlay_sink=overlay,
        bridge=spy_bridge,
        sleep=_instant_sleep,
    )

    worker = asyncio.create_task(queue.run())
    try:
        # 1) No target_actor_id -> never calls aigod_marker_show.
        await queue.enqueue("ignis", SpeechRequest(text="No target actor."))
        # 2) First target_actor_id -> probes aigod_marker_show once, gets UNKNOWN_COMMAND.
        await queue.enqueue("aqua", SpeechRequest(text="First target.", target_actor_id=42))
        # 3) Second target_actor_id -> cached False, does not call aigod_marker_show again.
        await queue.enqueue("terra", SpeechRequest(text="Second target.", target_actor_id=99))
        await queue.drain()
    finally:
        worker.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await worker

    marker_calls = [name for name, _args in spy_bridge.calls if name == "aigod_marker_show"]
    assert marker_calls == ["aigod_marker_show"]
    assert len(overlay.messages) == 6


async def test_bubble_sent_when_aigod_marker_show_exists(
    tmp_path: Path,
    fake_world: FakeWorld,
) -> None:
    recorded_markers: list[dict[str, Any]] = []
    handlers_dir = tmp_path / "fake_handlers"
    handlers_dir.mkdir()
    (handlers_dir / "markers.py").write_text(
        "HANDLERS = {}\n",
        encoding="utf-8",
    )

    def marker_show(_world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
        recorded_markers.append(dict(args))
        return {"marker_id": f"m{len(recorded_markers)}"}

    # Build a fake bridge app that includes standard handlers + aigod_marker_show.
    app = make_app(fake_world)
    marker_pkg = tmp_path / "marker_pkg"
    marker_pkg.mkdir()
    from fakes import fake_bridge as fb_module

    base_set = fb_module.discover_handlers()
    del base_set
    # Write a handler module that exposes aigod_marker_show and aigod_world_time.
    (marker_pkg / "custom.py").write_text(
        "\n".join(
            [
                "from fakes.handlers.aigod_meta import aigod_world_time",
                "CALLS = []",
                "def aigod_marker_show(_world, args):",
                "    CALLS.append(dict(args))",
                "    return {'marker_id': f'm{len(CALLS)}'}",
                "HANDLERS = {",
                "    'aigod_world_time': aigod_world_time,",
                "    'aigod_marker_show': aigod_marker_show,",
                "}",
            ]
        ),
        encoding="utf-8",
    )
    del app
    marker_app = make_app(fake_world, package=marker_pkg)
    client = FakeBridgeClient(marker_app)
    spy_bridge = SpyBridge(client)

    episode = Episode.create(tmp_path / "episodes", "bubble-present")
    clock = _make_clock(rec=0.0)
    store = CharacterStore(tmp_path / "data")
    store.save(make_character_sheet("ignis", color_hex="#E8572A"))
    # Short audio (0.2s) verifies duration_s is clamped up to 0.5s for aigod_marker_show.
    engine = SpyTtsEngine(tmp_path / "tts", duration_s=0.2)
    queue = SpeechQueue(
        engine=engine,
        clock=clock,
        episode=episode,
        character_store=store,
        bridge=spy_bridge,
        sleep=_instant_sleep,
    )

    long_text = "A" * 150
    worker = asyncio.create_task(queue.run())
    try:
        await queue.enqueue(
            "ignis",
            SpeechRequest(text=long_text, target_actor_id=7),
        )
        await queue.drain()
    finally:
        worker.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await worker
        await client.aclose()

    marker_calls = [args for name, args in spy_bridge.calls if name == "aigod_marker_show"]
    assert marker_calls == [
        {
            "kind": "bubble",
            "actor_id": 7,
            "text": "A" * 120,
            "color_hex": "#E8572A",
            "duration_s": 0.5,
            "god_id": "ignis",
        }
    ]


async def test_warmup_at_startup_and_failure_propagates(tmp_path: Path) -> None:
    episode = Episode.create(tmp_path / "episodes", "warmup")
    clock = _make_clock(rec=0.0)
    ok_engine = SpyTtsEngine(tmp_path / "tts_ok")
    ok_queue = SpeechQueue(engine=ok_engine, clock=clock, episode=episode, sleep=_instant_sleep)
    worker = asyncio.create_task(ok_queue.run())
    try:
        await ok_queue.enqueue("ignis", SpeechRequest(text="Ready."))
        await ok_queue.drain()
        assert ok_engine.warmup_calls == 1
        assert ok_queue.warmed_up is True
    finally:
        worker.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await worker

    bad_engine = SpyTtsEngine(tmp_path / "tts_bad", fail_warmup=True)
    bad_queue = SpeechQueue(engine=bad_engine, clock=clock, episode=episode, sleep=_instant_sleep)
    with pytest.raises(HubError, match="simulated warmup failure"):
        await bad_queue.run()
    assert bad_engine.warmup_calls == 1
    assert bad_queue.warmed_up is False


async def test_live_playback_flag_controls_runner_and_rec_time_none_fallback(
    tmp_path: Path,
) -> None:
    episode = Episode.create(tmp_path / "episodes", "live-play")
    clock = _make_clock(rec=None)
    cue_log = CueLog(clock, episode)
    overlay = FakeOverlaySink()
    bus = FakeSpeechEventBus()
    engine = SpyTtsEngine(tmp_path / "tts", duration_s=0.5)
    played_cmds: list[list[str]] = []

    async def fake_runner(cmd: list[str]) -> int:
        played_cmds.append(cmd)
        return 0

    queue = SpeechQueue(
        engine=engine,
        clock=clock,
        episode=episode,
        cue_log=cue_log,
        overlay_sink=overlay,
        event_bus=bus,
        live_playback=True,
        playback_runner=fake_runner,
        platform="win32",
        sleep=_instant_sleep,
    )
    worker = asyncio.create_task(queue.run())
    try:
        await queue.enqueue("ignis", SpeechRequest(text="Live audio test."))
        await queue.drain()
    finally:
        worker.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await worker

    cues = _read_cues(episode)
    assert len(cues) == 1
    assert cues[0].start_rec == 0.0
    assert cues[0].end_rec == pytest.approx(0.5)
    assert bus.events[0].rec_time is None
    assert len(played_cmds) == 1
    assert str(episode.path / "audio" / f"{cues[0].cue_id}.wav") in played_cmds[0][-1]
    assert [type(m.root) for m in overlay.messages] == [SpeakStartMessage, SpeakEndMessage]
