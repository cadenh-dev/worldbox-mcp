"""Turn an events or cues JSONL file into timed overlay messages.

Speech cues and `god_spoke` events become `speak_start` and `speak_end`.
Other events with importance >= 40 become `event` messages. Other cues are
skipped. Times are seconds: `rec_time` for events, `start_rec` for cues.
"""

from __future__ import annotations

import asyncio
import json
import math
import time
from dataclasses import dataclass
from pathlib import Path

from pydantic import ValidationError

from aigod.contracts.common import Emotion
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Event
from aigod.contracts.overlay import (
    EventMessage,
    GodStateMessage,
    OverlayMessage,
    SpeakEndMessage,
    SpeakStartMessage,
)
from aigod.contracts.ports import OverlaySink
from aigod.contracts.studio import Cue, CueKind
from aigod.overlay.bridge import EVENT_IMPORTANCE_MIN

# Spoken lines with no end time use this many characters per second.
_CHARS_PER_SECOND = 14.0
_MIN_SPEECH_S = 1.0


@dataclass(frozen=True)
class Scheduled:
    """One overlay message at a replay time, in file order."""

    at_s: float
    order: int
    message: OverlayMessage


@dataclass(frozen=True)
class _ReplayedGodState:
    at_s: float
    message: OverlayMessage


def load_replay(path: str | Path) -> list[Scheduled]:
    """Read a JSONL file of events, cues, `god_state` messages, or a mix."""
    file_path = Path(path)
    if not file_path.is_file():
        raise HubError(HubErrorCode.NOT_FOUND, f"replay file not found: {file_path}")
    scheduled: list[Scheduled] = []
    order = 0
    try:
        text = file_path.read_bytes().decode("utf-8-sig")
    except OSError as exc:
        raise HubError(HubErrorCode.BAD_ARGS, f"could not read replay file: {file_path}") from exc
    for number, raw_line in enumerate(text.split("\n"), start=1):
        line = raw_line.removesuffix("\r")
        if line.strip() == "":
            continue
        record = _parse_line(line, number)
        extra, order = schedule_record(record, order)
        scheduled.extend(extra)
    scheduled.sort(key=lambda item: (item.at_s, item.order))
    return scheduled


def schedule_record(
    record: Event | Cue | OverlayMessage | _ReplayedGodState, order: int
) -> tuple[list[Scheduled], int]:
    """Convert one record. `order` is the next free sequence number."""
    if isinstance(record, _ReplayedGodState):
        return [Scheduled(at_s=record.at_s, order=order, message=record.message)], order + 1
    if isinstance(record, OverlayMessage):
        if isinstance(record.root, GodStateMessage):
            return [Scheduled(at_s=0.0, order=order, message=record)], order + 1
        raise HubError(
            HubErrorCode.BAD_ARGS,
            f"unsupported overlay replay type: {record.root.type}",
        )
    if isinstance(record, Cue):
        return _schedule_cue(record, order)
    return _schedule_event(record, order)


def speech_duration(text: str, explicit: object) -> float:
    """Seconds the line stays on screen. An explicit positive number wins."""
    if isinstance(explicit, int | float) and not isinstance(explicit, bool) and explicit > 0:
        return float(explicit)
    return max(_MIN_SPEECH_S, len(text) / _CHARS_PER_SECOND)


async def play(hub: OverlaySink, items: list[Scheduled], speed: float) -> None:
    """Send `items` in order. `speed` 4 plays four times faster than the times."""
    if speed <= 0:
        raise HubError(HubErrorCode.BAD_ARGS, "replay speed must be greater than 0")
    if not items:
        return
    items = sorted(items, key=lambda item: (item.at_s, item.order))
    origin = items[0].at_s
    started = time.monotonic()
    for item in items:
        delay = (item.at_s - origin) / speed - (time.monotonic() - started)
        if delay > 0:
            await asyncio.sleep(delay)
        await hub.send(item.message)


def _parse_line(line: str, number: int) -> Event | Cue | _ReplayedGodState:
    try:
        data = json.loads(line)
    except json.JSONDecodeError as exc:
        raise HubError(HubErrorCode.BAD_ARGS, f"replay line {number} is not JSON") from exc
    if not isinstance(data, dict):
        raise HubError(HubErrorCode.BAD_ARGS, f"replay line {number} must be an object")
    if "cue_id" in data or "start_rec" in data:
        try:
            return Cue.model_validate(data)
        except ValidationError as exc:
            raise HubError(HubErrorCode.BAD_ARGS, f"replay line {number} is not a cue") from exc
    if data.get("type") == "god_state":
        return _parse_god_state(data, number)
    try:
        return Event.model_validate(data)
    except ValidationError as exc:
        raise HubError(
            HubErrorCode.BAD_ARGS, f"replay line {number} is not an event or a cue"
        ) from exc


def _parse_god_state(data: dict[str, object], number: int) -> _ReplayedGodState:
    rec_time = data.get("rec_time")
    if rec_time is not None and (
        isinstance(rec_time, bool)
        or not isinstance(rec_time, int | float)
        or not math.isfinite(rec_time)
        or rec_time < 0
    ):
        raise HubError(HubErrorCode.BAD_ARGS, f"replay line {number} has invalid rec_time")
    payload = {key: value for key, value in data.items() if key != "rec_time"}
    try:
        message = OverlayMessage.model_validate(payload)
    except ValidationError as exc:
        raise HubError(
            HubErrorCode.BAD_ARGS, f"replay line {number} is not a god_state message"
        ) from exc
    if not isinstance(message.root, GodStateMessage):
        raise HubError(HubErrorCode.BAD_ARGS, f"replay line {number} is not a god_state message")
    at_s = 0.0 if rec_time is None else float(rec_time)
    return _ReplayedGodState(at_s=at_s, message=message)


def _schedule_event(event: Event, order: int) -> tuple[list[Scheduled], int]:
    if event.type == "god_spoke":
        return _schedule_god_spoke(event, order)
    if event.importance < EVENT_IMPORTANCE_MIN:
        return [], order
    at_s = 0.0 if event.rec_time is None else event.rec_time
    message = OverlayMessage(EventMessage(type="event", event=event))
    return [Scheduled(at_s=at_s, order=order, message=message)], order + 1


def _schedule_god_spoke(event: Event, order: int) -> tuple[list[Scheduled], int]:
    text = _speech_text(event)
    god_id = event.caused_by
    if god_id is None or god_id == "nature":
        raise HubError(
            HubErrorCode.BAD_ARGS,
            f"god_spoke seq {event.seq} needs caused_by to name a god",
        )
    cue_id = event.params.get("cue_id")
    if not isinstance(cue_id, str) or cue_id == "":
        cue_id = f"god-spoke-{event.seq}"
    emotion = _emotion(event.params.get("emotion"), f"god_spoke seq {event.seq}")
    duration = speech_duration(text, event.params.get("duration_s"))
    at_s = 0.0 if event.rec_time is None else event.rec_time
    return _speak_pair(
        order,
        at_s=at_s,
        cue_id=cue_id,
        god_id=god_id,
        text=text,
        emotion=emotion,
        duration_s=duration,
        audio_url=None,
    )


def _schedule_cue(cue: Cue, order: int) -> tuple[list[Scheduled], int]:
    if cue.kind != CueKind.speech:
        return [], order
    if cue.god_id is None or cue.text is None:
        raise HubError(
            HubErrorCode.BAD_ARGS,
            f"speech cue {cue.cue_id} needs god_id and text",
        )
    if cue.end_rec is not None and cue.end_rec > cue.start_rec:
        duration = cue.end_rec - cue.start_rec
    else:
        duration = speech_duration(cue.text, None)
    emotion = cue.emotion if cue.emotion is not None else Emotion.neutral
    return _speak_pair(
        order,
        at_s=cue.start_rec,
        cue_id=cue.cue_id,
        god_id=cue.god_id,
        text=cue.text,
        emotion=emotion,
        duration_s=duration,
        audio_url=None,
    )


def _speak_pair(
    order: int,
    *,
    at_s: float,
    cue_id: str,
    god_id: str,
    text: str,
    emotion: Emotion,
    duration_s: float,
    audio_url: str | None,
) -> tuple[list[Scheduled], int]:
    try:
        start = SpeakStartMessage(
            type="speak_start",
            cue_id=cue_id,
            god_id=god_id,
            text=text,
            emotion=emotion,
            audio_url=audio_url,
            duration_s=duration_s,
        )
        end = SpeakEndMessage(type="speak_end", cue_id=cue_id, god_id=god_id)
    except ValidationError as exc:
        raise HubError(HubErrorCode.BAD_ARGS, f"speech cue {cue_id} is invalid") from exc
    return [
        Scheduled(at_s=at_s, order=order, message=OverlayMessage(start)),
        Scheduled(at_s=at_s + duration_s, order=order + 1, message=OverlayMessage(end)),
    ], order + 2


def _speech_text(event: Event) -> str:
    text = event.params.get("text")
    if not isinstance(text, str) or text.strip() == "":
        text = event.text
    return text


def _emotion(value: object, label: str) -> Emotion:
    if value is None:
        return Emotion.neutral
    try:
        return Emotion(value)
    except ValueError as exc:
        raise HubError(HubErrorCode.BAD_ARGS, f"{label} has an unknown emotion") from exc
