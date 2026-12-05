"""p11: the whole interview text fits one `SpeechRequest` (CONTRACTS.md 5.2).

Two maximal 140-character lines joined with a separator made 281 characters,
one over the 280 limit. The writer now keeps the joined text inside the limit.
"""

from __future__ import annotations

from typing import Any

from aigod.contracts.events import Event
from aigod.studio.interviews.writer import (
    MAX_LINE_CHARS,
    MAX_LINES,
    TemplateInterviewWriter,
    build_interview_lines,
)

SPEECH_LIMIT = 280
SEPARATOR = " "

# Two lines of exactly MAX_LINE_CHARS characters, with no doubled spaces.
_OPENER = "ab " * 46 + "ab"
_TRAIT = "cd " * 46 + "cd"


def _event(seq: int = 5) -> Event:
    return Event.model_validate(
        {
            "seq": seq,
            "type": "diplomacy_war_started",
            "source": "game",
            "year": 10,
            "game_time": 100.0,
            "wall_time": "2026-12-05T12:00:00Z",
            "text": "War started",
            "params": {},
            "attribution": "none",
            "importance": 70,
        }
    )


class _Unit:
    """A minimal interview subject."""

    def __init__(self) -> None:
        self.id = 7
        self.name = "Kael"
        self.x = 12
        self.y = 34
        self.traits = ["brave"]
        self.kingdom_id = 1


class _MaximalWriter:
    """A writer that returns two maximal lines."""

    def write(self, actor: Any, kingdom_name: str | None, event: Event) -> list[str]:
        return [_OPENER, _TRAIT]


def test_two_maximal_custom_lines_are_fitted_into_one_speech_request() -> None:
    assert len(_OPENER) == MAX_LINE_CHARS
    assert len(_TRAIT) == MAX_LINE_CHARS
    assert len(SEPARATOR.join([_OPENER, _TRAIT])) > SPEECH_LIMIT

    lines = build_interview_lines(_Unit(), "Aletalda", _event(), writer=_MaximalWriter())

    assert len(lines) == MAX_LINES
    joined = SEPARATOR.join(lines)
    assert len(joined) <= SPEECH_LIMIT, f"{len(joined)} characters is over the limit"
    # Both lines survive; only the tail is trimmed.
    assert lines[0] == _OPENER
    assert lines[1].startswith("cd cd cd")
    assert len(lines[1]) < MAX_LINE_CHARS


def test_the_template_writer_stays_inside_one_speech_request() -> None:
    long_kingdom = "Kingdom " * 40
    lines = TemplateInterviewWriter().write(_Unit(), long_kingdom, _event())

    assert len(SEPARATOR.join(lines)) <= SPEECH_LIMIT
    for line in lines:
        assert len(line) <= MAX_LINE_CHARS
