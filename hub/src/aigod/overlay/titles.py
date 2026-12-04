"""Turn age changes and declared prophecies into overlay title cards."""

from __future__ import annotations

import asyncio
import logging
import re

from aigod.contracts.events import Event, HubEventType
from aigod.contracts.overlay import OverlayMessage, TitleCardMessage, TitleStyle
from aigod.contracts.ports import OverlaySink
from aigod.core.container import ServiceContainer

logger = logging.getLogger(__name__)

ERA_DURATION_S = 4.0
CHAPTER_DURATION_S = 5.0

_TITLE_EVENT_TYPES = frozenset(
    {HubEventType.age_changed.value, HubEventType.prophecy_declared.value}
)
_AGE_ID_RE = re.compile(r"^age_[a-z0-9_]+$", re.IGNORECASE)


def is_title_event(event: object) -> bool:
    """Return True for event types that produce a title card."""
    return isinstance(event, Event) and event.type in _TITLE_EVENT_TYPES


def build_title_card(event: Event, registry: object | None = None) -> OverlayMessage | None:
    """Convert an `age_changed` or `prophecy_declared` event to a `title_card`."""
    if event.type == HubEventType.age_changed.value:
        return OverlayMessage(_age_changed_card(event))
    if event.type == HubEventType.prophecy_declared.value:
        return OverlayMessage(_prophecy_card(event, registry))
    return None


async def forward_titles(
    bus: object,
    hub: OverlaySink,
    *,
    registry: object | None = None,
) -> None:
    """Subscribe to title-card events on `bus` and send `title_card` messages to `hub`."""
    subscribe = getattr(bus, "subscribe", None)
    if not callable(subscribe):
        return
    stream = subscribe(is_title_event)
    try:
        async for event in stream:
            if not is_title_event(event):
                continue
            try:
                message = build_title_card(event, registry=registry)
                if message is not None:
                    await hub.send(message)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception(
                    "failed to forward title card for event %s", getattr(event, "seq", "?")
                )
    finally:
        aclose = getattr(stream, "aclose", None)
        if callable(aclose):
            await aclose()


async def run_titles(container: ServiceContainer, hub: OverlaySink) -> None:
    """Follow `event_bus` for title-card events when the container has one."""
    if not container.contains("event_bus"):
        return
    registry = container.get("god_registry") if container.contains("god_registry") else None
    try:
        await forward_titles(container.get("event_bus"), hub, registry=registry)
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception("overlay titles bridge stopped")


def _age_changed_card(event: Event) -> TitleCardMessage:
    age_id = _first_str(event.params, ("age_id",))
    if age_id is not None:
        title = _format_age_title(age_id)
    else:
        fallback = event.text.strip()
        title = _format_age_title(fallback) if _is_age_id(fallback) else fallback
    subtitle = f"Year {event.year}" if event.year > 0 else None
    return TitleCardMessage(
        type="title_card",
        title=title,
        subtitle=subtitle,
        duration_s=ERA_DURATION_S,
        style=TitleStyle.era,
    )


def _is_age_id(value: str) -> bool:
    return bool(_AGE_ID_RE.match(value.strip()))


def _prophecy_card(event: Event, registry: object | None) -> TitleCardMessage:
    god_name = _resolve_god_name(event, registry)
    prophecy_text = _first_str(event.params, ("text", "prophecy")) or event.text
    return TitleCardMessage(
        type="title_card",
        title=god_name,
        subtitle=prophecy_text,
        duration_s=CHAPTER_DURATION_S,
        style=TitleStyle.chapter,
    )


def _format_age_title(raw: str) -> str:
    cleaned = raw.strip()
    if cleaned.lower().startswith("the ") and cleaned.lower().endswith(" begins"):
        return cleaned
    if cleaned.lower().startswith("age_"):
        cleaned = cleaned[4:]
    cleaned = cleaned.replace("_", " ").strip()
    lower = cleaned.lower()
    if lower.startswith("the age of "):
        age_phrase = f"The Age of {_title_words(cleaned[11:])}"
    elif lower.startswith("age of "):
        age_phrase = f"The Age of {_title_words(cleaned[7:])}"
    else:
        age_phrase = f"The Age of {_title_words(cleaned)}"
    return f"{age_phrase} begins"


def _title_words(value: str) -> str:
    minor = {"of", "the", "and", "in"}
    words = value.split()
    return " ".join(
        word.lower() if idx > 0 and word.lower() in minor else word.capitalize()
        for idx, word in enumerate(words)
    )


def _resolve_god_name(event: Event, registry: object | None) -> str:
    explicit = _first_str(event.params, ("god_name",))
    if explicit is not None:
        return explicit
    god_id = event.caused_by or _first_str(event.params, ("god_id",))
    if god_id and god_id != "nature":
        if registry is not None:
            getter = getattr(registry, "get", None)
            if callable(getter):
                try:
                    identity = getter(god_id)
                except Exception:
                    identity = None
                name = getattr(identity, "name", None)
                if isinstance(name, str) and name.strip():
                    return name.strip()
        return god_id
    return "A god"


def _first_str(mapping: dict[str, object], keys: tuple[str, ...]) -> str | None:
    for key in keys:
        value = mapping.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None
