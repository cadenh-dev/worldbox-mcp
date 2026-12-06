"""FIFO speech queue: synthesis, cues, audio copy, overlay, playback, and events."""

from __future__ import annotations

import asyncio
import inspect
import logging
import shutil
from collections.abc import Awaitable, Callable, Sequence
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
from aigod.gods.registry import HUMAN_GOD_ID
from aigod.studio.cues.log import CueLog
from aigod.studio.speech.playback import PlaybackRunner, play_wav
from aigod.studio.tts import MAX_SPEECH_CHARS, clean_text, default_voice, wav_duration

logger = logging.getLogger(__name__)

DEFAULT_RATE_LIMIT_S = 8.0
DEFAULT_MAX_QUEUE_SIZE = 6
DEFAULT_SPEAKER_COLOR = "#FFFFFF"
GOD_SPOKE_IMPORTANCE = 35
# Above the runner minimum (40), below the ticker and news minimum (50).
HUMAN_SPOKE_IMPORTANCE = 45
MARKER_MAX_TEXT = 120
MARKER_MIN_DURATION_S = 0.5
MARKER_MAX_DURATION_S = 60.0
MIN_AUDIO_DURATION_S = 1.0 / 24000.0
PLAYBACK_TIMEOUT_GRACE_S = 5.0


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
    enqueued_at: datetime
    previous_spoken_at: datetime | None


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
        playback_timeout_grace_s: float = PLAYBACK_TIMEOUT_GRACE_S,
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
        if playback_timeout_grace_s < 0 or not isfinite(playback_timeout_grace_s):
            raise ValueError("playback_timeout_grace_s must be finite and non-negative")

        self._engine = engine
        self._engine_name = (
            engine_name or getattr(engine, "engine_name", None) or "kokoro"
        ).lower()
        self._clock = clock
        self._episode = episode
        self._live_playback = live_playback
        self._rate_limit_s = float(rate_limit_s)
        self._max_queue_size = max_queue_size
        self._playback_timeout_grace_s = float(playback_timeout_grace_s)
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
        self._warmup_error: str | None = None
        self._warmup_error_logged = False
        self._voices_error_logged = False
        self._closed = False
        self._processing = False
        self._worker_task: asyncio.Task[None] | None = None
        self._installed_voices: tuple[str, ...] | None = None
        self._supports_speed_pitch = _accepts_speed_pitch(engine.synthesize)

    @property
    def pending(self) -> int:
        """Number of lines currently waiting in the queue."""
        return self._queue.qsize()

    @property
    def in_flight(self) -> int:
        """Number of waiting lines plus the line currently being processed."""
        return self._queue.qsize() + (1 if self._processing else 0)

    @property
    def warmed_up(self) -> bool:
        """True after `warmup()` has succeeded."""
        return self._warmed_up

    @property
    def rate_limit_s(self) -> float:
        """How long one god waits between lines, in seconds."""
        return self._rate_limit_s

    async def warmup(self) -> None:
        """Warm up the configured TTS engine once at startup."""
        if self._warmed_up:
            return
        warmup_fn = getattr(self._engine, "warmup", None)
        if callable(warmup_fn):
            try:
                await warmup_fn()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                reason = _sanitize_error_reason(exc)
                self._warmup_error = reason
                if not self._warmup_error_logged:
                    logger.error("TTS warmup failed: %s", reason)
                    self._warmup_error_logged = True
                raise
        self._warmup_error = None
        self._warmed_up = True

    async def enqueue(self, god_id: str, request: SpeechRequest) -> EnqueueResult:
        """Validate, enforce rate/queue limits, and push one line onto the FIFO queue."""
        if self._closed:
            raise HubError(HubErrorCode.INTERNAL, "speech queue is closed")
        if self._warmup_error is not None:
            raise HubError(HubErrorCode.INTERNAL, f"TTS unavailable: {self._warmup_error}")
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
        if self.in_flight >= self._max_queue_size:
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
                enqueued_at=now,
                previous_spoken_at=last,
            )
        )
        return EnqueueResult(
            text=spoken_text,
            emotion=request.emotion,
            queue_position=self._queue.qsize(),
        )

    def clear(self) -> int:
        """Drop all waiting lines from the queue and return how many were dropped.

        A dropped line never played, so its god gets its rate-limit stamp back
        and may speak again at once.
        """
        dropped = 0
        while True:
            try:
                item = self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            self._queue.task_done()
            self._refund_rate_limit(item)
            dropped += 1
        return dropped

    async def drain(self) -> None:
        """Wait until every currently queued line has finished processing."""
        await self._queue.join()

    async def aclose(self) -> None:
        """Stop the worker task if active, drop waiting lines, and close the queue."""
        self._closed = True
        self.clear()
        worker = self._worker_task
        if worker is not None and not worker.done() and worker is not asyncio.current_task():
            worker.cancel()
            try:
                await worker
            except asyncio.CancelledError:
                pass
            except Exception:
                pass

    async def run(self) -> None:
        """Warm up TTS, then process queued speech lines in FIFO order until cancelled."""
        self._worker_task = asyncio.current_task()
        try:
            try:
                await self.warmup()
            except asyncio.CancelledError:
                raise
            except Exception:
                self.clear()
                raise
            while not self._closed:
                item = await self._queue.get()
                self._processing = True
                try:
                    await self._process_item(item)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.exception("speech queue item failed for god %s", item.god_id)
                finally:
                    self._processing = False
                    self._queue.task_done()
        finally:
            if self._worker_task is asyncio.current_task():
                self._worker_task = None

    async def _process_item(self, item: _QueuedSpeech) -> None:
        sheet = self._get_character_sheet(item.god_id)
        speaker_name = sheet.name if sheet is not None else item.god_id
        installed_voices = await self._get_installed_voices()
        voice_id, used_sheet_voice, fallback_voice = _select_voice(
            sheet,
            self._engine_name,
            installed_voices=installed_voices,
        )
        speed = sheet.voice.speed if sheet is not None else 1.0
        pitch = sheet.voice.pitch if sheet is not None else 0.0
        color_hex = sheet.color_hex if sheet is not None else DEFAULT_SPEAKER_COLOR

        try:
            wav_path = await self._synthesize_with_fallback(
                item.text,
                god_id=item.god_id,
                voice_id=voice_id,
                used_sheet_voice=used_sheet_voice,
                fallback_voice=fallback_voice,
                speed=speed,
                pitch=pitch,
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            self._refund_rate_limit(item)
            raise

        try:
            duration_s = max(MIN_AUDIO_DURATION_S, await asyncio.to_thread(wav_duration, wav_path))

            raw_rec = self._clock.rec_time()
            is_recording = raw_rec is not None
            if is_recording:
                start_rec = max(raw_rec, self._queue_end_rec)
                end_rec = start_rec + duration_s
                self._queue_end_rec = end_rec
            else:
                self._queue_end_rec = 0.0
                start_rec = 0.0
                end_rec = duration_s

            cue_id = await self._record_cue(
                item,
                speaker_name=speaker_name,
                duration_s=duration_s,
                start_rec=start_rec,
                end_rec=end_rec,
            )
            dest_wav = self._episode.path / "audio" / f"{cue_id}.wav"
            await asyncio.to_thread(_copy_wav, wav_path, dest_wav)
        finally:
            await asyncio.to_thread(self._cleanup_temp_wav, wav_path)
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
        # audience=gods is treated like all for now; a later WP defines private god speech.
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

    async def _get_installed_voices(self) -> tuple[str, ...] | None:
        if self._installed_voices is not None:
            return self._installed_voices
        voices_fn = getattr(self._engine, "voices", None)
        if not callable(voices_fn):
            return None
        try:
            voices = await voices_fn()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if not self._voices_error_logged:
                logger.warning("failed to list installed TTS voices: %s", exc)
                self._voices_error_logged = True
            return None
        self._installed_voices = tuple(voices)
        return self._installed_voices

    async def _synthesize_with_fallback(
        self,
        text: str,
        *,
        god_id: str,
        voice_id: str,
        used_sheet_voice: bool,
        fallback_voice: str,
        speed: float,
        pitch: float,
    ) -> Path:
        try:
            return await self._synthesize(text, voice_id, speed=speed, pitch=pitch)
        except HubError as exc:
            if (
                used_sheet_voice
                and voice_id != fallback_voice
                and exc.code in (HubErrorCode.NOT_FOUND, HubErrorCode.BAD_ARGS)
            ):
                logger.warning(
                    "synthesis failed with %s for %s voice %r; retrying with default voice %r",
                    exc.code,
                    god_id,
                    voice_id,
                    fallback_voice,
                )
                return await self._synthesize(text, fallback_voice, speed=speed, pitch=pitch)
            raise

    def _refund_rate_limit(self, item: _QueuedSpeech) -> None:
        if self._last_spoken_at.get(item.god_id) != item.enqueued_at:
            return
        if item.previous_spoken_at is None:
            self._last_spoken_at.pop(item.god_id, None)
        else:
            self._last_spoken_at[item.god_id] = item.previous_spoken_at

    def _cleanup_temp_wav(self, wav_path: Path) -> None:
        tmp_dir = (self._episode.path / "audio" / "tmp").resolve()
        try:
            resolved = Path(wav_path).resolve()
        except OSError:
            return
        if resolved.is_relative_to(tmp_dir):
            resolved.unlink(missing_ok=True)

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
            # audience=gods is treated like all for now; a later WP defines private god speech.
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
            importance=(
                HUMAN_SPOKE_IMPORTANCE if item.god_id == HUMAN_GOD_ID else GOD_SPOKE_IMPORTANCE
            ),
        )
        try:
            await event_bus.publish(event)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("failed to publish god_spoke event for cue %s", cue_id)

    async def _play_with_timeout(self, wav_path: Path, duration_s: float) -> None:
        timeout_s = duration_s + self._playback_timeout_grace_s
        try:
            await asyncio.wait_for(
                play_wav(
                    wav_path,
                    platform=self._platform,
                    runner=self._playback_runner,
                ),
                timeout=timeout_s,
            )
        except TimeoutError:
            logger.warning(
                "live playback timed out after %.2fs for %s",
                timeout_s,
                wav_path.name,
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("live playback failed for %s", wav_path.name)

    async def _play_and_wait(self, wav_path: Path, duration_s: float) -> None:
        if not self._live_playback:
            await self._sleep(duration_s)
            return
        play_task = asyncio.create_task(self._play_with_timeout(wav_path, duration_s))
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


def _default_voice_for_engine(
    engine_name: str, installed_voices: Sequence[str] | None = None
) -> str:
    configured = default_voice(engine_name)
    if installed_voices:
        if configured in installed_voices:
            return configured
        return installed_voices[0]
    return configured


def _select_voice(
    sheet: CharacterSheet | None,
    engine_name: str,
    *,
    installed_voices: Sequence[str] | None = None,
) -> tuple[str, bool, str]:
    """Return `(voice_id, used_sheet_voice, fallback_voice)` for one speech line."""
    fallback = _default_voice_for_engine(engine_name, installed_voices)
    if sheet is None:
        return fallback, False, fallback
    if sheet.voice.engine != engine_name:
        logger.warning(
            "character %s uses voice engine %r, active engine is %s; falling back to %r",
            sheet.god_id,
            sheet.voice.engine,
            engine_name,
            fallback,
        )
        return fallback, False, fallback
    candidate = sheet.voice.voice_id
    if installed_voices is not None and candidate not in installed_voices:
        logger.warning(
            "voice %r for %s is not installed on %s; falling back to %r",
            candidate,
            sheet.god_id,
            engine_name,
            fallback,
        )
        return fallback, False, fallback
    return candidate, True, fallback


def _sanitize_error_reason(exc: BaseException, *, max_len: int = 200) -> str:
    raw = exc.message if isinstance(exc, HubError) else str(exc)
    cleaned = " ".join("".join(ch if ch.isprintable() else " " for ch in raw).split())
    if not cleaned:
        cleaned = type(exc).__name__
    if len(cleaned) > max_len:
        cleaned = cleaned[: max_len - 3].rstrip() + "..."
    return cleaned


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
