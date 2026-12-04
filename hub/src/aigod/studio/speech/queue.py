"""FIFO speech queue: synthesis, cues, audio copy, overlay, playback, and events."""

from __future__ import annotations

import asyncio
import inspect
import logging
import shutil
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from math import isfinite
from pathlib import Path
from typing import Any

from aigod.contracts.common import Emotion
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Attribution, Event, EventSource, HubEventType
from aigod.contracts.overlay import (
    OverlayMessage,
    SpeakEndMessage,
    SpeakStartMessage,
)
from aigod.contracts.ports import BridgePort, Clock, EventBus, OverlaySink, TtsEngine
from aigod.contracts.studio import Audience, CharacterSheet, CueKind, Focus, SpeechRequest
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode
from aigod.studio.cues.log import CueLog
from aigod.studio.speech.playback import PlaybackRunner, play_wav
from aigod.studio.tts import MAX_SPEECH_CHARS, clean_text, default_voice, wav_duration

logger = logging.getLogger(__name__)

DEFAULT_RATE_LIMIT_S = 8.0
DEFAULT_MAX_QUEUE_SIZE = 6
DEFAULT_SPEAKER_COLOR = "#FFFFFF"
GOD_SPOKE_IMPORTANCE = 35
MARKER_MAX_TEXT = 120
MARKER_MIN_DURATION_S = 0.5
MARKER_MAX_DURATION_S = 60.0
MIN_AUDIO_DURATION_S = 1.0 / 24000.0


@dataclass(frozen=True)
class EnqueueResult:
    """Compact acknowledgment returned when a line enters the speech queue."""

    text: str
    emotion: Emotion
    queue_position: int


@dataclass(frozen=True)
class _QueuedSpeech:
    god_id: str
    text: str
    emotion: Emotion
    focus: Focus | None
    target_actor_id: int | None
    audience: Audience


class SpeechQueue:
    """Serialize god speech lines one at a time through TTS, cues, overlay, and events."""

    def __init__(
        self,
        *,
        engine: TtsEngine,
        clock: Clock,
        episode: Episode,
        engine_name: str | None = None,
        live_playback: bool = False,
        rate_limit_s: float = DEFAULT_RATE_LIMIT_S,
        max_queue_size: int = DEFAULT_MAX_QUEUE_SIZE,
        container: ServiceContainer | None = None,
        character_store: Any | None = None,
        cue_log: CueLog | None = None,
        overlay_sink: OverlaySink | None = None,
        event_bus: EventBus | None = None,
        bridge: BridgePort | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        playback_runner: PlaybackRunner | None = None,
        platform: str | None = None,
    ) -> None:
        if rate_limit_s < 0 or not isfinite(rate_limit_s):
            raise ValueError("rate_limit_s must be finite and non-negative")
        if max_queue_size < 1:
            raise ValueError("max_queue_size must be at least 1")

        self._engine = engine
        self._engine_name = (
            engine_name or getattr(engine, "engine_name", None) or "kokoro"
        ).lower()
        self._clock = clock
        self._episode = episode
        self._live_playback = live_playback
        self._rate_limit_s = float(rate_limit_s)
        self._container = container
        self._character_store = character_store
        self._cue_log = cue_log
        self._overlay_sink = overlay_sink
        self._event_bus = event_bus
        self._bridge = bridge
        self._sleep = sleep
        self._playback_runner = playback_runner
        self._platform = platform

        self._queue: asyncio.Queue[_QueuedSpeech] = asyncio.Queue(maxsize=max_queue_size)
        self._last_spoken_at: dict[str, datetime] = {}
        self._queue_end_rec = 0.0
        self._fallback_seq = 0
        self._marker_supported: bool | None = None
        self._warmed_up = False
        self._supports_speed_pitch = _accepts_speed_pitch(engine.synthesize)

    @property
    def pending(self) -> int:
        """Number of lines currently waiting in the queue."""
        return self._queue.qsize()

    @property
    def warmed_up(self) -> bool:
        """True after `warmup()` has succeeded."""
        return self._warmed_up

    async def warmup(self) -> None:
        """Warm up the configured TTS engine once at startup."""
        if self._warmed_up:
            return
        warmup_fn = getattr(self._engine, "warmup", None)
        if callable(warmup_fn):
            await warmup_fn()
        self._warmed_up = True

    async def enqueue(self, god_id: str, request: SpeechRequest) -> EnqueueResult:
        """Validate, enforce rate/queue limits, and push one line onto the FIFO queue."""
        if len(request.text) > MAX_SPEECH_CHARS:
            raise HubError(
                HubErrorCode.BAD_ARGS,
                f"speech text exceeds {MAX_SPEECH_CHARS} characters",
            )
        spoken_text = clean_text(request.text)
        if not spoken_text:
            raise HubError(HubErrorCode.BAD_ARGS, "speech text is empty after cleanup")

        now = self._clock.now_wall()
        last = self._last_spoken_at.get(god_id)
        if last is not None and (now - last).total_seconds() < self._rate_limit_s:
            raise HubError(
                HubErrorCode.RATE_LIMITED,
                f"{god_id} may speak at most once every {self._rate_limit_s:g} seconds",
            )
        if self._queue.full():
            raise HubError(HubErrorCode.RATE_LIMITED, "speech queue is full")

        self._last_spoken_at[god_id] = now
        self._queue.put_nowait(
            _QueuedSpeech(
                god_id=god_id,
                text=spoken_text,
                emotion=request.emotion,
                focus=request.focus,
                target_actor_id=request.target_actor_id,
                audience=request.audience,
            )
        )
        return EnqueueResult(
            text=spoken_text,
            emotion=request.emotion,
            queue_position=self._queue.qsize(),
        )

    async def drain(self) -> None:
        """Wait until every currently queued line has finished processing."""
        await self._queue.join()

    async def run(self) -> None:
        """Warm up TTS, then process queued speech lines in FIFO order until cancelled."""
        await self.warmup()
        while True:
            item = await self._queue.get()
            try:
                await self._process_item(item)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("speech queue item failed for god %s", item.god_id)
            finally:
                self._queue.task_done()

    async def _process_item(self, item: _QueuedSpeech) -> None:
        sheet = self._get_character_sheet(item.god_id)
        speaker_name = sheet.name if sheet is not None else item.god_id
        voice_id = _select_voice(sheet, self._engine_name)
        speed = sheet.voice.speed if sheet is not None else 1.0
        pitch = sheet.voice.pitch if sheet is not None else 0.0
        color_hex = sheet.color_hex if sheet is not None else DEFAULT_SPEAKER_COLOR

        wav_path = await self._synthesize(item.text, voice_id, speed=speed, pitch=pitch)
        duration_s = max(MIN_AUDIO_DURATION_S, await asyncio.to_thread(wav_duration, wav_path))

        raw_rec = self._clock.rec_time()
        is_recording = raw_rec is not None
        base_rec = raw_rec if raw_rec is not None else 0.0
        start_rec = max(base_rec, self._queue_end_rec)
        end_rec = start_rec + duration_s
        self._queue_end_rec = end_rec

        cue_id = await self._record_cue(
            item,
            speaker_name=speaker_name,
            duration_s=duration_s,
            start_rec=start_rec,
            end_rec=end_rec,
        )
        dest_wav = self._episode.path / "audio" / f"{cue_id}.wav"
        await asyncio.to_thread(_copy_wav, wav_path, dest_wav)
        audio_url = f"/media/{self._episode.record.episode_id}/audio/{cue_id}.wav"

        bridge = self._resolve("bridge_port", self._bridge)
        event_bus = self._resolve("event_bus", self._event_bus)
        overlay_sink = self._resolve("overlay_sink", self._overlay_sink)

        await self._maybe_show_bubble(
            bridge,
            item,
            color_hex=color_hex,
            duration_s=duration_s,
        )
        await self._publish_god_spoke(
            event_bus,
            bridge,
            item,
            speaker_name=speaker_name,
            cue_id=cue_id,
            duration_s=duration_s,
            start_rec=start_rec,
            is_recording=is_recording,
        )

        if overlay_sink is not None:
            await overlay_sink.send(
                OverlayMessage(
                    SpeakStartMessage(
                        type="speak_start",
                        cue_id=cue_id,
                        god_id=item.god_id,
                        text=item.text,
                        emotion=item.emotion,
                        audio_url=audio_url,
                        duration_s=duration_s,
                    )
                )
            )
        try:
            await self._play_and_wait(dest_wav, duration_s)
        finally:
            if overlay_sink is not None:
                try:
                    await overlay_sink.send(
                        OverlayMessage(
                            SpeakEndMessage(
                                type="speak_end",
                                cue_id=cue_id,
                                god_id=item.god_id,
                            )
                        )
                    )
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.exception("failed to send speak_end for cue %s", cue_id)

    async def _synthesize(
        self,
        text: str,
        voice_id: str,
        *,
        speed: float,
        pitch: float,
    ) -> Path:
        if self._supports_speed_pitch:
            return await self._engine.synthesize(text, voice_id, speed=speed, pitch=pitch)
        return await self._engine.synthesize(text, voice_id)

    async def _record_cue(
        self,
        item: _QueuedSpeech,
        *,
        speaker_name: str,
        duration_s: float,
        start_rec: float,
        end_rec: float,
    ) -> str:
        cue_log = self._resolve("cue_log", self._cue_log)
        if cue_log is not None and not cue_log.finished:
            params: dict[str, Any] = {
                "speaker": speaker_name,
                "duration_s": duration_s,
                "audience": item.audience.value,
            }
            if item.target_actor_id is not None:
                params["target_actor_id"] = item.target_actor_id
            cue = await cue_log.add(
                CueKind.speech,
                start_rec=start_rec,
                end_rec=end_rec,
                god_id=item.god_id,
                text=item.text,
                emotion=item.emotion,
                x=item.focus.x if item.focus is not None else None,
                y=item.focus.y if item.focus is not None else None,
                params=params,
            )
            return cue.cue_id
        self._fallback_seq += 1
        return f"s{self._fallback_seq:06d}"

    async def _maybe_show_bubble(
        self,
        bridge: BridgePort | None,
        item: _QueuedSpeech,
        *,
        color_hex: str,
        duration_s: float,
    ) -> None:
        if item.target_actor_id is None or bridge is None:
            return
        if self._marker_supported is False:
            return
        bubble_duration = max(MARKER_MIN_DURATION_S, min(MARKER_MAX_DURATION_S, duration_s))
        args = {
            "kind": "bubble",
            "actor_id": item.target_actor_id,
            "text": item.text[:MARKER_MAX_TEXT],
            "color_hex": color_hex,
            "duration_s": bubble_duration,
            "god_id": item.god_id,
        }
        try:
            await bridge.call("aigod_marker_show", args)
        except HubError as exc:
            if exc.detail.get("bridge_code") == "UNKNOWN_COMMAND":
                self._marker_supported = False
                logger.debug("aigod_marker_show not supported by bridge; skipping bubbles")
                return
            logger.warning(
                "aigod_marker_show failed for actor %s: %s",
                item.target_actor_id,
                exc,
            )
            return
        self._marker_supported = True

    async def _publish_god_spoke(
        self,
        event_bus: EventBus | None,
        bridge: BridgePort | None,
        item: _QueuedSpeech,
        *,
        speaker_name: str,
        cue_id: str,
        duration_s: float,
        start_rec: float,
        is_recording: bool,
    ) -> None:
        if event_bus is None:
            return
        year, game_time = await _read_world_time(bridge)
        event = Event(
            seq=1,
            type=HubEventType.god_spoke,
            source=EventSource.hub,
            year=year,
            game_time=game_time,
            wall_time=self._clock.now_wall(),
            rec_time=start_rec if is_recording else None,
            x=item.focus.x if item.focus is not None else None,
            y=item.focus.y if item.focus is not None else None,
            actor_ids=[item.target_actor_id] if item.target_actor_id is not None else [],
            text=f"{speaker_name}: {item.text}",
            params={
                "text": item.text,
                "emotion": item.emotion.value,
                "cue_id": cue_id,
                "duration_s": duration_s,
            },
            caused_by=item.god_id,
            attribution=Attribution.direct,
            importance=GOD_SPOKE_IMPORTANCE,
        )
        try:
            await event_bus.publish(event)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("failed to publish god_spoke event for cue %s", cue_id)

    async def _play_and_wait(self, wav_path: Path, duration_s: float) -> None:
        if not self._live_playback:
            await self._sleep(duration_s)
            return
        play_task = asyncio.create_task(
            play_wav(
                wav_path,
                platform=self._platform,
                runner=self._playback_runner,
            )
        )
        sleep_task = asyncio.create_task(self._sleep(duration_s))
        try:
            await asyncio.gather(play_task, sleep_task)
        except BaseException:
            for task in (play_task, sleep_task):
                if not task.done():
                    task.cancel()
            await asyncio.gather(play_task, sleep_task, return_exceptions=True)
            raise

    def _get_character_sheet(self, god_id: str) -> CharacterSheet | None:
        store = self._resolve("character_store", self._character_store)
        if store is None:
            return None
        try:
            return store.get(god_id)
        except HubError:
            logger.warning("invalid character sheet for %s; using defaults", god_id)
            return None

    def _resolve[T](self, port_name: str, explicit: T | None) -> T | None:
        if explicit is not None:
            return explicit
        if self._container is not None and self._container.contains(port_name):
            return self._container.get(port_name)
        return None


def _accepts_speed_pitch(fn: Any) -> bool:
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    if any(param.kind == inspect.Parameter.VAR_KEYWORD for param in params.values()):
        return True
    return "speed" in params and "pitch" in params


def _select_voice(sheet: CharacterSheet | None, engine_name: str) -> str:
    if sheet is not None and (engine_name == "null" or sheet.voice.engine == engine_name):
        return sheet.voice.voice_id
    return default_voice(engine_name)


def _copy_wav(src: Path, dst: Path) -> Path:
    src_path = Path(src)
    dst_path = Path(dst)
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    if src_path.resolve() != dst_path.resolve():
        shutil.copyfile(src_path, dst_path)
    return dst_path


async def _read_world_time(bridge: BridgePort | None) -> tuple[int, float]:
    if bridge is None:
        return 0, 0.0
    try:
        result = await bridge.call("aigod_world_time", {})
    except HubError:
        return 0, 0.0
    raw_year = result.get("year")
    year = raw_year if isinstance(raw_year, int) and not isinstance(raw_year, bool) else 0
    raw_game_time = result.get("game_time")
    if (
        isinstance(raw_game_time, (int, float))
        and not isinstance(raw_game_time, bool)
        and isfinite(raw_game_time)
    ):
        game_time = float(raw_game_time)
    else:
        game_time = 0.0
    return year, game_time
