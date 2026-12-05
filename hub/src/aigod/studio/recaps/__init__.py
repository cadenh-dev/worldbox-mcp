"""Generate "Previously on" recap scripts and narrator audio."""

from __future__ import annotations

from aigod.studio.recaps.export import RecapExportResult, export_recap
from aigod.studio.recaps.facts import (
    GodSummary,
    RecapFacts,
    collect_facts,
    parse_episode_first_bullet,
)
from aigod.studio.recaps.script import (
    CLOSER_TEXT,
    MAX_WORDS,
    MIN_WORDS,
    OPENER_TEXT,
    RecapLine,
    RecapLineKind,
    RecapWriter,
    TemplateWriter,
    build_script,
    count_words,
)
from aigod.studio.recaps.voice import GAP_S, LineTiming, render_audio, resolve_narrator_voice

__all__ = [
    "CLOSER_TEXT",
    "GAP_S",
    "MAX_WORDS",
    "MIN_WORDS",
    "OPENER_TEXT",
    "GodSummary",
    "LineTiming",
    "RecapExportResult",
    "RecapFacts",
    "RecapLine",
    "RecapLineKind",
    "RecapWriter",
    "TemplateWriter",
    "build_script",
    "collect_facts",
    "count_words",
    "export_recap",
    "parse_episode_first_bullet",
    "render_audio",
    "resolve_narrator_voice",
]
