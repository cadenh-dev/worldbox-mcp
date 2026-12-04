"""Tests for `SpeechQueue`: order, cue times, rate limits, bubbles, events, and warmup."""

from __future__ import annotations

import asyncio
import contextlib
import logging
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
from aigod.contracts.studio import Audience, Cue, CueKind, Focus, SpeechRequest
from aigod.core.episode import Episode, JsonlReader
from aigod.core.testing import FixedClock
from aigod.studio.characters.store import CharacterStore
from aigod.studio.cues import CueLog
from aigod.studio.speech import PLAYBACK_TIMEOUT_GRACE_S, PLAYBACK_WAV_ENV, SpeechQueue
from aigod.studio.tts import NullTts, wav_duration
from aigod.studio.tts.audio import write_silence_wav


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
            engine="null",
            voice_id="null_deep",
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
        ("Flame speaks.", "null_deep", 1.25, -3.0),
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
    spy_bridge = SpyBridge(bridge, missing=frozenset({"aigod_marker_show"}))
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


async def test_warmup_at_startup_and_failure_propagates(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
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

    bad_engine = SpyTtsEngine(
        tmp_path / "tts_bad",
        warmup_error=HubError(HubErrorCode.INTERNAL, "simulated\nwarmup\tfailure"),
    )
    bad_queue = SpeechQueue(engine=bad_engine, clock=clock, episode=episode, sleep=_instant_sleep)
    await bad_queue.enqueue("ignis", SpeechRequest(text="Queued before run."))
    caplog.set_level(logging.ERROR)
    with pytest.raises(HubError, match="simulated"):
        await bad_queue.run()
    assert bad_engine.warmup_calls == 1
    assert bad_queue.warmed_up is False
    assert bad_queue.pending == 0

    with pytest.raises(HubError) as enq_exc:
        await bad_queue.enqueue("ignis", SpeechRequest(text="After warmup failure."))
    assert enq_exc.value.code == HubErrorCode.INTERNAL
    assert enq_exc.value.message == "TTS unavailable: simulated warmup failure"
    error_logs = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert len(error_logs) == 1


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
    played_envs: list[dict[str, str]] = []

    async def fake_runner(cmd: list[str], env: dict[str, str]) -> int:
        played_cmds.append(cmd)
        played_envs.append(env)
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
    assert f"$env:{PLAYBACK_WAV_ENV}" in played_cmds[0][-1]
    expected_wav = str(episode.path / "audio" / f"{cues[0].cue_id}.wav")
    assert played_envs == [{PLAYBACK_WAV_ENV: expected_wav}]
    assert [type(m.root) for m in overlay.messages] == [SpeakStartMessage, SpeakEndMessage]


async def test_piper_single_installed_voice_caches_voices_and_warns_on_fallback(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    class SingleVoicePiperFake:
        engine_name = "piper"

        def __init__(self) -> None:
            self.voices_calls = 0
            self.synth_calls: list[tuple[str, str]] = []

        async def voices(self) -> list[str]:
            self.voices_calls += 1
            return ["en_US-lessac-medium"]

        async def synthesize(self, text: str, voice: str) -> Path:
            self.synth_calls.append((text, voice))
            if voice != "en_US-lessac-medium":
                raise HubError(HubErrorCode.NOT_FOUND, f"piper voice not found: {voice}")
            return write_silence_wav(tmp_path / "piper" / f"{len(self.synth_calls)}.wav", 0.4)

    episode = Episode.create(tmp_path / "episodes", "piper-one-voice")
    clock = _make_clock(rec=0.0)
    store = CharacterStore(tmp_path / "data")
    store.save(make_character_sheet("ignis", engine="piper", voice_id="en_US-ryan-high"))
    store.save(make_character_sheet("aqua", engine="piper", voice_id="en_GB-alan-medium"))
    engine = SingleVoicePiperFake()
    queue = SpeechQueue(
        engine=engine,
        clock=clock,
        episode=episode,
        engine_name="piper",
        character_store=store,
        sleep=_instant_sleep,
    )

    caplog.set_level(logging.WARNING)
    worker = asyncio.create_task(queue.run())
    try:
        await queue.enqueue("ignis", SpeechRequest(text="First piper line."))
        await queue.enqueue("aqua", SpeechRequest(text="Second piper line."))
        await queue.drain()
    finally:
        worker.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await worker

    # voices() was queried once and cached per engine.
    assert engine.voices_calls == 1
    assert engine.synth_calls == [
        ("First piper line.", "en_US-lessac-medium"),
        ("Second piper line.", "en_US-lessac-medium"),
    ]
    assert "not installed on piper" in caplog.text


async def test_piper_custom_single_voice_and_engine_mismatch_fallback(tmp_path: Path) -> None:
    class CustomOnlyPiperFake:
        engine_name = "piper"

        def __init__(self) -> None:
            self.synth_calls: list[str] = []

        async def voices(self) -> list[str]:
            return ["custom-only-voice"]

        async def synthesize(self, _text: str, voice: str) -> Path:
            self.synth_calls.append(voice)
            wav_dest = tmp_path / "piper_custom" / f"{len(self.synth_calls)}.wav"
            return write_silence_wav(wav_dest, 0.2)

    episode = Episode.create(tmp_path / "episodes", "piper-custom")
    clock = _make_clock(rec=0.0)
    store = CharacterStore(tmp_path / "data")
    # Missing from installed piper voices.
    store.save(make_character_sheet("ignis", engine="piper", voice_id="en_US-ryan-high"))
    # Engine mismatch (sheet says kokoro while active engine is piper).
    store.save(make_character_sheet("aqua", engine="kokoro", voice_id="am_adam"))
    engine = CustomOnlyPiperFake()
    queue = SpeechQueue(
        engine=engine,
        clock=clock,
        episode=episode,
        engine_name="piper",
        character_store=store,
        sleep=_instant_sleep,
    )

    worker = asyncio.create_task(queue.run())
    try:
        await queue.enqueue("ignis", SpeechRequest(text="One."))
        await queue.enqueue("aqua", SpeechRequest(text="Two."))
        await queue.drain()
    finally:
        worker.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await worker

    assert engine.synth_calls == ["custom-only-voice", "custom-only-voice"]


@pytest.mark.parametrize("error_code", [HubErrorCode.NOT_FOUND, HubErrorCode.BAD_ARGS])
async def test_synthesize_retries_once_with_default_on_not_found_or_bad_args(
    tmp_path: Path, error_code: HubErrorCode
) -> None:
    class FlakyVoiceEngine:
        engine_name = "piper"

        def __init__(self) -> None:
            self.calls: list[str] = []

        async def voices(self) -> list[str]:
            return ["en_US-lessac-medium", "flaky-voice"]

        async def synthesize(self, _text: str, voice: str) -> Path:
            self.calls.append(voice)
            if voice == "flaky-voice":
                raise HubError(error_code, f"bad voice: {voice}")
            return write_silence_wav(tmp_path / "retry" / f"{len(self.calls)}.wav", 0.25)

    slug = f"retry-{error_code.value.lower().replace('_', '-')}"
    episode = Episode.create(tmp_path / "episodes", slug)
    clock = _make_clock(rec=0.0)
    store = CharacterStore(tmp_path / "data")
    store.save(make_character_sheet("ignis", engine="piper", voice_id="flaky-voice"))
    engine = FlakyVoiceEngine()
    overlay = FakeOverlaySink()
    queue = SpeechQueue(
        engine=engine,
        clock=clock,
        episode=episode,
        engine_name="piper",
        character_store=store,
        overlay_sink=overlay,
        sleep=_instant_sleep,
    )

    worker = asyncio.create_task(queue.run())
    try:
        await queue.enqueue("ignis", SpeechRequest(text="Recover with default."))
        await queue.drain()
    finally:
        worker.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await worker

    assert engine.calls == ["flaky-voice", "en_US-lessac-medium"]
    assert [type(m.root) for m in overlay.messages] == [SpeakStartMessage, SpeakEndMessage]


async def test_queue_end_rec_resets_when_not_recording_then_starts_at_zero(
    tmp_path: Path,
) -> None:
    episode = Episode.create(tmp_path / "episodes", "rec-reset")
    clock = _make_clock(rec=None)
    cue_log = CueLog(clock, episode)
    bus = FakeSpeechEventBus()
    engine = SpyTtsEngine(tmp_path / "tts", duration_s=2.5)
    queue = SpeechQueue(
        engine=engine,
        clock=clock,
        episode=episode,
        cue_log=cue_log,
        event_bus=bus,
        sleep=_instant_sleep,
    )

    worker = asyncio.create_task(queue.run())
    try:
        # Pre-recording speech must not advance _queue_end_rec for future recording.
        await queue.enqueue("ignis", SpeechRequest(text="Before recording."))
        await queue.drain()

        # Transition from rec None -> rec 0.0.
        clock.start_recording(clock.now_wall())
        assert clock.rec_time() == 0.0

        await queue.enqueue("aqua", SpeechRequest(text="First recorded."))
        await queue.enqueue("terra", SpeechRequest(text="Second recorded."))
        await queue.drain()
    finally:
        worker.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await worker

    cues = _read_cues(episode)
    assert len(cues) == 3
    assert cues[0].start_rec == pytest.approx(0.0)
    assert cues[0].end_rec == pytest.approx(2.5)
    assert bus.events[0].rec_time is None

    # First recorded cue starts at 0.0 (not 2.5); second is back-to-back at 2.5.
    assert cues[1].start_rec == pytest.approx(0.0)
    assert cues[1].end_rec == pytest.approx(2.5)
    assert cues[2].start_rec == pytest.approx(2.5)
    assert cues[2].end_rec == pytest.approx(5.0)
    assert bus.events[1].rec_time == pytest.approx(0.0)
    assert bus.events[2].rec_time == pytest.approx(2.5)


async def test_clear_and_aclose_drop_waiting_lines_and_stop_worker(tmp_path: Path) -> None:
    episode = Episode.create(tmp_path / "episodes", "clear-close")
    clock = _make_clock(rec=0.0)
    engine = SpyTtsEngine(tmp_path / "tts", duration_s=0.3)
    queue = SpeechQueue(engine=engine, clock=clock, episode=episode, sleep=_instant_sleep)

    await queue.enqueue("ignis", SpeechRequest(text="Line 1."))
    await queue.enqueue("aqua", SpeechRequest(text="Line 2."))
    await queue.enqueue("terra", SpeechRequest(text="Line 3."))
    assert queue.pending == 3
    assert queue.clear() == 3
    assert queue.pending == 0
    assert queue.clear() == 0
    await queue.drain()

    started = asyncio.Event()
    release = asyncio.Event()

    async def blocking_sleep(_s: float) -> None:
        started.set()
        await release.wait()

    overlay = FakeOverlaySink()
    active_queue = SpeechQueue(
        engine=engine,
        clock=clock,
        episode=episode,
        overlay_sink=overlay,
        sleep=blocking_sleep,
    )
    worker = asyncio.create_task(active_queue.run())
    await active_queue.enqueue("ignis", SpeechRequest(text="Active line."))
    await started.wait()
    clock.advance(8.0)
    await active_queue.enqueue("ignis", SpeechRequest(text="Waiting line."))
    assert active_queue.pending == 1
    assert active_queue.in_flight == 2

    await active_queue.aclose()
    await active_queue.aclose()  # idempotent
    assert active_queue.pending == 0
    assert worker.done()
    assert [type(m.root) for m in overlay.messages] == [SpeakStartMessage, SpeakEndMessage]

    with pytest.raises(HubError) as closed_exc:
        await active_queue.enqueue("aqua", SpeechRequest(text="Too late."))
    assert closed_exc.value.code == HubErrorCode.INTERNAL


async def test_queue_cap_six_counts_in_flight_line(tmp_path: Path) -> None:
    episode = Episode.create(tmp_path / "episodes", "cap-in-flight")
    clock = _make_clock(rec=0.0)
    engine = SpyTtsEngine(tmp_path / "tts", duration_s=0.2)
    started = asyncio.Event()
    release = asyncio.Event()
    first_done = asyncio.Event()

    async def gated_sleep(_s: float) -> None:
        if not started.is_set():
            started.set()
            await release.wait()
            first_done.set()
        else:
            await asyncio.sleep(0)

    queue = SpeechQueue(engine=engine, clock=clock, episode=episode, sleep=gated_sleep)
    worker = asyncio.create_task(queue.run())
    try:
        await queue.enqueue("g1", SpeechRequest(text="Line 1."))
        await started.wait()
        assert queue.pending == 0
        assert queue.in_flight == 1

        for idx in range(2, 7):
            await queue.enqueue(f"g{idx}", SpeechRequest(text=f"Line {idx}."))
        assert queue.pending == 5
        assert queue.in_flight == 6

        # 7th in-flight line is rejected even though queue.pending is 5.
        with pytest.raises(HubError) as exc:
            await queue.enqueue("g7", SpeechRequest(text="Line 7."))
        assert exc.value.code == HubErrorCode.RATE_LIMITED

        release.set()
        await first_done.wait()
        await queue.drain()
        assert queue.in_flight == 0

        await queue.enqueue("g7", SpeechRequest(text="Line 7 accepted."))
        await queue.drain()
    finally:
        release.set()
        worker.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await worker


async def test_synth_failure_refunds_rate_limit_and_does_not_stall_next_line(
    tmp_path: Path,
) -> None:
    class FailingOnceEngine:
        engine_name = "null"

        def __init__(self) -> None:
            self.attempts = 0

        async def voices(self) -> list[str]:
            return ["null_default"]

        async def synthesize(self, text: str, _voice: str) -> Path:
            self.attempts += 1
            if "boom" in text:
                raise RuntimeError("transient synthesis failure")
            return write_silence_wav(tmp_path / "tts_err" / f"{self.attempts}.wav", 0.2)

    episode = Episode.create(tmp_path / "episodes", "synth-fail")
    clock = _make_clock(rec=0.0)
    overlay = FakeOverlaySink()
    engine = FailingOnceEngine()
    queue = SpeechQueue(
        engine=engine,
        clock=clock,
        episode=episode,
        engine_name="null",
        overlay_sink=overlay,
        sleep=_instant_sleep,
    )

    worker = asyncio.create_task(queue.run())
    try:
        await queue.enqueue("ignis", SpeechRequest(text="boom"))
        await queue.enqueue("aqua", SpeechRequest(text="Second god continues."))
        await queue.drain()

        # Ignis's rate-limit slot was refunded, so ignis can retry immediately.
        await queue.enqueue("ignis", SpeechRequest(text="Recovered without waiting."))
        await queue.drain()
    finally:
        worker.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await worker

    spoken_texts = [m.root.text for m in overlay.messages if isinstance(m.root, SpeakStartMessage)]
    assert spoken_texts == ["Second god continues.", "Recovered without waiting."]
    assert [type(m.root) for m in overlay.messages] == [
        SpeakStartMessage,
        SpeakEndMessage,
        SpeakStartMessage,
        SpeakEndMessage,
    ]


async def test_temp_wavs_deleted_after_copy_while_cache_preserved(tmp_path: Path) -> None:
    episode = Episode.create(tmp_path / "episodes", "tmp-cleanup")
    clock = _make_clock(rec=0.0)
    tmp_engine = NullTts(output_dir=episode.path / "audio" / "tmp")
    queue = SpeechQueue(
        engine=tmp_engine,
        clock=clock,
        episode=episode,
        engine_name="null",
        cue_log=CueLog(clock, episode),
        sleep=_instant_sleep,
    )

    worker = asyncio.create_task(queue.run())
    try:
        await queue.enqueue("ignis", SpeechRequest(text="Clean up temp wav."))
        await queue.drain()
    finally:
        worker.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await worker

    assert list((episode.path / "audio" / "tmp").glob("*.wav")) == []
    cues = _read_cues(episode)
    assert len(cues) == 1
    assert (episode.path / "audio" / f"{cues[0].cue_id}.wav").is_file()

    # Cached WAVs under audio/cache must stay intact.
    cache_episode = Episode.create(tmp_path / "episodes", "cache-kept")
    cached_engine = NullTts(
        output_dir=cache_episode.path / "audio" / "tmp",
        cache_dir=cache_episode.path / "audio" / "cache",
    )
    cached_queue = SpeechQueue(
        engine=cached_engine,
        clock=clock,
        episode=cache_episode,
        engine_name="null",
        cue_log=CueLog(clock, cache_episode),
        sleep=_instant_sleep,
    )
    cached_worker = asyncio.create_task(cached_queue.run())
    try:
        await cached_queue.enqueue("aqua", SpeechRequest(text="Keep cached wav."))
        await cached_queue.drain()
    finally:
        cached_worker.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await cached_worker

    assert len(list((cache_episode.path / "audio" / "cache").glob("*.wav"))) == 1


async def test_playback_failure_and_hung_playback_timeout_do_not_stall_fifo(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    assert PLAYBACK_TIMEOUT_GRACE_S == 5.0

    episode = Episode.create(tmp_path / "episodes", "playback-resilience")
    clock = _make_clock(rec=0.0)
    overlay = FakeOverlaySink()
    engine = SpyTtsEngine(tmp_path / "tts", duration_s=0.02)
    call_index = 0

    async def flaky_or_hung_runner(_cmd: list[str]) -> int:
        nonlocal call_index
        call_index += 1
        if call_index == 1:
            raise OSError("broken audio output")
        if call_index == 2:
            await asyncio.Event().wait()  # hangs until wait_for times out
        return 0

    queue = SpeechQueue(
        engine=engine,
        clock=clock,
        episode=episode,
        overlay_sink=overlay,
        live_playback=True,
        playback_runner=flaky_or_hung_runner,
        playback_timeout_grace_s=0.03,
        platform="win32",
        sleep=_instant_sleep,
    )

    caplog.set_level(logging.WARNING)
    worker = asyncio.create_task(queue.run())
    try:
        await queue.enqueue("ignis", SpeechRequest(text="Line 1 fails playback."))
        await queue.enqueue("aqua", SpeechRequest(text="Line 2 hangs playback."))
        await queue.enqueue("terra", SpeechRequest(text="Line 3 succeeds."))
        await queue.drain()
    finally:
        worker.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await worker

    assert call_index == 3
    assert "timed out" in caplog.text
    assert [type(m.root) for m in overlay.messages] == [
        SpeakStartMessage,
        SpeakEndMessage,
        SpeakStartMessage,
        SpeakEndMessage,
        SpeakStartMessage,
        SpeakEndMessage,
    ]


async def test_cancel_mid_line_still_sends_speak_end(tmp_path: Path) -> None:
    episode = Episode.create(tmp_path / "episodes", "cancel-mid-line")
    clock = _make_clock(rec=0.0)
    engine = SpyTtsEngine(tmp_path / "tts", duration_s=1.0)
    speak_started = asyncio.Event()
    never_finishes = asyncio.Event()

    class AsyncOverlaySink(FakeOverlaySink):
        async def send(self, message: Any) -> None:
            await asyncio.sleep(0)
            await super().send(message)
            if isinstance(message.root, SpeakStartMessage):
                speak_started.set()

    async def blocking_sleep(_s: float) -> None:
        await never_finishes.wait()

    overlay = AsyncOverlaySink()
    queue = SpeechQueue(
        engine=engine,
        clock=clock,
        episode=episode,
        overlay_sink=overlay,
        sleep=blocking_sleep,
    )

    worker = asyncio.create_task(queue.run())
    await queue.enqueue("ignis", SpeechRequest(text="Interrupted mid-sentence."))
    await speak_started.wait()
    worker.cancel()
    with pytest.raises(asyncio.CancelledError):
        await worker

    assert [type(m.root) for m in overlay.messages] == [SpeakStartMessage, SpeakEndMessage]
    start_msg = overlay.messages[0].root
    end_msg = overlay.messages[1].root
    assert isinstance(start_msg, SpeakStartMessage)
    assert isinstance(end_msg, SpeakEndMessage)
    assert (start_msg.cue_id, start_msg.god_id) == (end_msg.cue_id, end_msg.god_id)


async def test_sheet_changed_between_lines_is_read_fresh_and_audience_gods_deferred(
    tmp_path: Path,
) -> None:
    episode = Episode.create(tmp_path / "episodes", "sheet-refresh")
    clock = _make_clock(rec=0.0)
    store = CharacterStore(tmp_path / "data")
    store.save(
        make_character_sheet(
            "ignis",
            name="Young Ignis",
            color_hex="#FF5500",
            engine="null",
            voice_id="null_default",
            speed=1.0,
            pitch=0.0,
        )
    )
    engine = SpyTtsEngine(tmp_path / "tts", duration_s=0.2)
    bus = FakeSpeechEventBus()
    overlay = FakeOverlaySink()
    queue = SpeechQueue(
        engine=engine,
        clock=clock,
        episode=episode,
        engine_name="null",
        character_store=store,
        event_bus=bus,
        overlay_sink=overlay,
        sleep=_instant_sleep,
    )

    worker = asyncio.create_task(queue.run())
    try:
        await queue.enqueue("ignis", SpeechRequest(text="First form."))
        await queue.drain()

        # Update the sheet on disk before the second line.
        store.save(
            make_character_sheet(
                "ignis",
                name="Elder Ignis",
                color_hex="#AA1100",
                engine="null",
                voice_id="null_deep",
                speed=0.8,
                pitch=-2.0,
            )
        )
        clock.advance(8.0)
        await queue.enqueue(
            "ignis",
            SpeechRequest(text="Second form.", audience=Audience.gods),
        )
        await queue.drain()
    finally:
        worker.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await worker

    assert engine.synth_calls == [
        ("First form.", "null_default", 1.0, 0.0),
        ("Second form.", "null_deep", 0.8, -2.0),
    ]
    assert bus.events[0].text == "Young Ignis: First form."
    assert bus.events[1].text == "Elder Ignis: Second form."
    assert len(overlay.messages) == 4
