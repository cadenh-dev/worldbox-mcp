"""Pure headline selection and bulletin formatting for WorldBox Nightly News."""

from __future__ import annotations

import logging
from collections.abc import Iterable, Sequence
from typing import Protocol

from aigod.contracts.events import Event, HubEventType
from aigod.overlay.ticker.core import trim_ticker_text

logger = logging.getLogger(__name__)

MIN_IMPORTANCE = 50
MAX_HEADLINES = 3
HEADLINE_MAX_CHARS = 200
MAX_LINE_CHARS = 280

EXCLUDED_EVENT_TYPES: frozenset[str] = frozenset(
    {
        HubEventType.god_spoke.value,
        HubEventType.god_action.value,
        HubEventType.mana_changed.value,
        HubEventType.time_changed.value,
        HubEventType.snapshot_taken.value,
        "character_needed",
        "runner_stopped",
    }
)


class NewsWriter(Protocol):
    """Protocol for turning a decade's top headlines into spoken lines."""

    def write(self, year: int, headlines: Sequence[Event]) -> list[str]: ...


def pick_headlines(events: Iterable[Event], max: int = MAX_HEADLINES) -> list[Event]:
    """Select up to `max` important, non-trivial, deduplicated events.

    Events are ordered by importance descending, then `seq` descending, keeping
    at most one event per `(type, first_kingdom_id)`.
    """
    if max <= 0:
        return []

    eligible = [
        event
        for event in events
        if event.importance >= MIN_IMPORTANCE
        and event.type not in EXCLUDED_EVENT_TYPES
        and event.text.strip()
    ]
    eligible.sort(key=lambda event: (event.importance, event.seq), reverse=True)

    picked: list[Event] = []
    seen_keys: set[tuple[str, int | None]] = set()
    for event in eligible:
        first_kingdom = event.kingdom_ids[0] if event.kingdom_ids else None
        key = (event.type, first_kingdom)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        picked.append(event)
        if len(picked) >= max:
            break
    return picked


class TemplateNewsWriter:
    """Deterministic template writer for WorldBox Nightly News bulletins."""

    def write(self, year: int, headlines: Sequence[Event]) -> list[str]:
        """Format `headlines` into spoken lines of at most 280 characters each."""
        if not headlines:
            return []

        body: list[str] = []
        for event in headlines:
            trimmed = trim_ticker_text(event.text, HEADLINE_MAX_CHARS)
            if not trimmed:
                continue
            if not trimmed.endswith("."):
                trimmed = f"{trimmed}."
            body.append(trim_ticker_text(trimmed, MAX_LINE_CHARS))

        if not body:
            return []

        opener = trim_ticker_text(
            f"This is WorldBox Nightly News for year {year}.",
            MAX_LINE_CHARS,
        )
        closer = "Back to you, gods."
        return [opener, *body, closer]


def _normalize_lines(raw_lines: Sequence[str]) -> list[str]:
    lines: list[str] = []
    for raw in raw_lines:
        if not isinstance(raw, str):
            continue
        trimmed = trim_ticker_text(raw, MAX_LINE_CHARS)
        if trimmed:
            lines.append(trimmed)
    return lines


def build_bulletin_lines(
    year: int,
    headlines: Sequence[Event],
    writer: NewsWriter | None = None,
) -> list[str]:
    """Build spoken bulletin lines, falling back to `TemplateNewsWriter` on failure."""
    if not headlines:
        return []

    template = TemplateNewsWriter()
    if writer is None:
        return _normalize_lines(template.write(year, headlines))

    try:
        custom_lines = _normalize_lines(writer.write(year, headlines))
    except Exception:
        logger.exception("custom NewsWriter failed; falling back to template")
        return _normalize_lines(template.write(year, headlines))

    if not custom_lines:
        logger.warning("custom NewsWriter returned no lines; falling back to template")
        return _normalize_lines(template.write(year, headlines))

    return custom_lines
