"""Unit interview service: synthesis, speech cue, overlay subtitle, and bubble marker."""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
import shutil
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from aigod.contracts.config import HubConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Event
from aigod.contracts.overlay import OverlayMessage, SubtitleMessage
from aigod.contracts.ports import BridgePort, Clock, EventBus, OverlaySink, TtsEngine
from aigod.contracts.studio import CueKind
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode
from aigod.events.subscriptions import read_recent
from aigod.studio.cues.log import CueLog
from aigod.studio.interviews.pick import pick_event, pick_unit
from aigod.studio.interviews.writer import LINE_SEPARATOR, InterviewWriter, build_interview_lines
from aigod.studio.tts import default_voice, wav_duration

logger = logging.getLogger(__name__)

# Runs after news (40).
PRIORITY = 41

DEFAULT_COOLDOWN_S = 20.0
EVENT_BUFFER_SIZE = 200
MAX_BUBBLE_TEXT = 120
MIN_BUBBLE_DURATION_S = 0.5
MAX_BUBBLE_DURATION_S = 20.0
MIN_AUDIO_DURATION_S = 1.0 / 24000.0
BUBBLE_COLOR_HEX = "#FFFFFF"


@dataclass(frozen=True)
class InterviewResult:
    """Result returned by `InterviewService.interview_unit`."""

    actor_id: int | None
    name: str
    kingdom_id: int | None
    lines: list[str]
    cue_id: str
    duration_s: float
    event_seq: int


class InterviewService:
    """Runs unit interviews on demand, enforcing concurrency and cooldown limits."""

    def __init__(
        self,
        *,
        clock: Clock,
        episode: Episode,
        engine_name: str = "kokoro",
        container: ServiceContainer | None = None,
        tts_engine: TtsEngine | None = None,
        cue_log: CueLog | None = None,
        bridge: BridgePort | None = None,
        event_bus: EventBus | None = None,
        overlay_sink: OverlaySink | None = None,
        writer: InterviewWriter | None = None,
        cooldown_s: float = DEFAULT_COOLDOWN_S,
    ) -> None:
        self._clock = clock
        self._episode = episode
        self._engine_name = engine_name.lower()
        self._container = container
        self._tts_engine = tts_engine
        self._cue_log = cue_log
        self._bridge = bridge
        self._event_bus = event_bus
        self._overlay_sink = overlay_sink
        self._writer = writer
        self._cooldown_s = float(cooldown_s)

        self._recent_events: deque[Event] = deque(maxlen=EVENT_BUFFER_SIZE)
        self._in_progress = False
        self._last_interview_at: datetime | None = None

    def record_event(self, event: Event) -> None:
        """Append one event to the in-memory recent buffer."""
        self._recent_events.append(event)

    async def run(self) -> None:
        """Follow the event bus to keep recent events buffered in memory."""
        event_bus = self._resolve("event_bus", self._event_bus)
        if event_bus is None:
            return
        subscription = event_bus.subscribe()
        try:
            if hasattr(subscription, "aclose"):
                async with contextlib.aclosing(subscription) as stream:
                    async for event in stream:
                        self._recent_events.append(event)
            else:
                async for event in subscription:
                    self._recent_events.append(event)
        except asyncio.CancelledError:
            raise

    async def interview_unit(self, event_seq: int | None = None) -> InterviewResult:
        """Pick an event and nearby unit, voice 1-2 lines, log cue, subtitle, and bubble."""
        tts_engine = self._resolve("tts_engine", self._tts_engine)
        if tts_engine is None:
            raise HubError(HubErrorCode.NOT_FOUND, "tts_engine is not available")
        cue_log = self._resolve("cue_log", self._cue_log)
        if cue_log is None:
            raise HubError(HubErrorCode.NOT_FOUND, "cue_log is not available")
        bridge = self._resolve("bridge_port", self._bridge)
        if bridge is None:
            raise HubError(HubErrorCode.NOT_FOUND, "bridge is not available")
        if cue_log.finished:
            raise HubError(HubErrorCode.BAD_ARGS, "cue log is finished")

        if self._in_progress:
            raise HubError(HubErrorCode.RATE_LIMITED, "an interview is already in progress")

        now = self._clock.now_wall()
        if (
            self._last_interview_at is not None
            and (now - self._last_interview_at).total_seconds() < self._cooldown_s
        ):
            raise HubError(
                HubErrorCode.RATE_LIMITED,
                f"interviews are limited to once every {self._cooldown_s:g} seconds",
            )

        self._in_progress = True
        try:
            events = self._load_recent_events()
            event = pick_event(events, event_seq=event_seq)
            unit = await pick_unit(bridge, event)
            kingdom_name = await _lookup_kingdom_name(bridge, unit.kingdom_id)
            lines = build_interview_lines(unit, kingdom_name, event, writer=self._writer)
            joined_text = LINE_SEPARATOR.join(lines)

            voice_id = default_voice(self._engine_name)
            wav_path = await _synthesize(tts_engine, joined_text, voice_id)
            try:
                duration_s = max(
                    MIN_AUDIO_DURATION_S,
                    await asyncio.to_thread(wav_duration, wav_path),
                )
                raw_rec = self._clock.rec_time()
                start_rec = raw_rec if raw_rec is not None else 0.0
                end_rec = start_rec + duration_s
                cue = await cue_log.add(
                    CueKind.speech,
                    start_rec=start_rec,
                    end_rec=end_rec,
                    god_id=None,
                    text=joined_text,
                    x=unit.x,
                    y=unit.y,
                    params={
                        "speaker": unit.name,
                        "actor_id": unit.id,
                        "event_seq": event.seq,
                        "duration_s": duration_s,
                    },
                )
                dest_wav = self._episode.path / "audio" / f"{cue.cue_id}.wav"
                await asyncio.to_thread(_copy_wav, wav_path, dest_wav)
            finally:
                await asyncio.to_thread(self._cleanup_temp_wav, wav_path)

            self._last_interview_at = self._clock.now_wall()

            overlay_sink = self._resolve("overlay_sink", self._overlay_sink)
            if overlay_sink is not None:
                try:
                    await overlay_sink.send(
                        OverlayMessage(
                            SubtitleMessage(
                                type="subtitle",
                                text=joined_text,
                                speaker=unit.name,
                                duration_s=duration_s,
                            )
                        )
                    )
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.warning(
                        "failed to send interview subtitle for cue %s",
                        cue.cue_id,
                        exc_info=True,
                    )

            await _show_bubble(
                bridge,
                actor_id=unit.id,
                x=unit.x,
                y=unit.y,
                text=lines[0][:MAX_BUBBLE_TEXT],
                duration_s=duration_s,
            )

            return InterviewResult(
                actor_id=unit.id,
                name=unit.name,
                kingdom_id=unit.kingdom_id,
                lines=lines,
                cue_id=cue.cue_id,
                duration_s=duration_s,
                event_seq=event.seq,
            )
        finally:
            self._in_progress = False

    def _load_recent_events(self) -> list[Event]:
        if self._recent_events:
            return list(self._recent_events)
        events_path = self._episode.path / "events.jsonl"
        if not events_path.is_file():
            return []
        return read_recent(events_path, after_seq=None, limit=EVENT_BUFFER_SIZE, min_importance=0)

    def _cleanup_temp_wav(self, wav_path: Path) -> None:
        tmp_dir = (self._episode.path / "audio" / "tmp").resolve()
        try:
            resolved = Path(wav_path).resolve()
        except OSError:
            return
        if resolved.is_relative_to(tmp_dir):
            resolved.unlink(missing_ok=True)

    def _resolve[T](self, port_name: str, explicit: T | None) -> T | None:
        if explicit is not None:
            return explicit
        if self._container is not None and self._container.contains(port_name):
            return self._container.get(port_name)
        return None


async def _synthesize(engine: TtsEngine, text: str, voice_id: str) -> Path:
    if _accepts_speed_pitch(engine.synthesize):
        return await engine.synthesize(text, voice_id, speed=1.0, pitch=0.0)
    return await engine.synthesize(text, voice_id)


def _accepts_speed_pitch(fn: Any) -> bool:
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    if any(param.kind == inspect.Parameter.VAR_KEYWORD for param in params.values()):
        return True
    return "speed" in params and "pitch" in params


def _copy_wav(src: Path, dst: Path) -> Path:
    src_path = Path(src)
    dst_path = Path(dst)
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    if src_path.resolve() != dst_path.resolve():
        shutil.copyfile(src_path, dst_path)
    return dst_path


async def _lookup_kingdom_name(bridge: BridgePort, kingdom_id: int | None) -> str | None:
    if kingdom_id is None:
        return None
    try:
        payload = await bridge.call("list_kingdoms", {"include_wild": True})
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.debug("list_kingdoms failed while resolving kingdom %s", kingdom_id, exc_info=True)
        return None
    for item in payload.get("items", []):
        if isinstance(item, dict) and item.get("id") == kingdom_id:
            name = item.get("name")
            if isinstance(name, str) and name.strip():
                return name.strip()
    return None


async def _show_bubble(
    bridge: BridgePort,
    *,
    actor_id: int | None,
    x: int,
    y: int,
    text: str,
    duration_s: float,
) -> None:
    bubble_duration = max(MIN_BUBBLE_DURATION_S, min(duration_s, MAX_BUBBLE_DURATION_S))
    args: dict[str, Any] = {
        "kind": "bubble",
        "text": text,
        "color_hex": BUBBLE_COLOR_HEX,
        "duration_s": bubble_duration,
    }
    if actor_id is not None:
        args["actor_id"] = actor_id
    else:
        args["x"] = x
        args["y"] = y
    try:
        await bridge.call("aigod_marker_show", args)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning("aigod_marker_show failed for interview bubble: %s", exc)


def provide(container: ServiceContainer, config: HubConfig) -> None:
    """Register `interviews` on the container and follow the event bus."""
    service = InterviewService(
        clock=container.get("clock"),
        episode=container.get("episode"),
        engine_name=config.tts.engine,
        container=container,
    )
    container.set("interviews", service)
    container.add_task(service.run)
