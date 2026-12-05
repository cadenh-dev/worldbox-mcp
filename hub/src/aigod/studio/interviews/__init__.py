"""Unit interviews: pick a unit near a recent event, write lines, voice, and bubble."""

from __future__ import annotations

from aigod.studio.interviews.pick import (
    EXCLUDED_EVENT_TYPES,
    MIN_IMPORTANCE,
    QUERY_ACTORS_LIMIT,
    RECENT_WINDOW,
    RECT_RADIUS,
    RECT_SIZE,
    IdlessUnit,
    pick_event,
    pick_unit,
)
from aigod.studio.interviews.service import (
    DEFAULT_COOLDOWN_S,
    PRIORITY,
    InterviewResult,
    InterviewService,
    provide,
)
from aigod.studio.interviews.writer import (
    MAX_LINE_CHARS,
    MAX_LINES,
    NEUTRAL_TRAIT_LINE,
    TRAIT_LINES,
    InterviewSubject,
    InterviewWriter,
    TemplateInterviewWriter,
    build_interview_lines,
)

__all__ = [
    "DEFAULT_COOLDOWN_S",
    "EXCLUDED_EVENT_TYPES",
    "MAX_LINE_CHARS",
    "MAX_LINES",
    "MIN_IMPORTANCE",
    "NEUTRAL_TRAIT_LINE",
    "PRIORITY",
    "QUERY_ACTORS_LIMIT",
    "RECENT_WINDOW",
    "RECT_RADIUS",
    "RECT_SIZE",
    "TRAIT_LINES",
    "IdlessUnit",
    "InterviewResult",
    "InterviewService",
    "InterviewSubject",
    "InterviewWriter",
    "TemplateInterviewWriter",
    "build_interview_lines",
    "pick_event",
    "pick_unit",
    "provide",
]
