"""Tests for `aigod.studio.interviews.writer`."""

from __future__ import annotations

import pytest

from aigod.contracts.bridge import ActorDetail
from aigod.contracts.events import Event
from aigod.studio.interviews.pick import IdlessUnit
from aigod.studio.interviews.writer import (
    MAX_LINE_CHARS,
    NEUTRAL_TRAIT_LINE,
    TRAIT_LINES,
    TemplateInterviewWriter,
    build_interview_lines,
)


def _actor(**overrides: object) -> ActorDetail:
    data: dict[str, object] = {
        "id": 101,
        "name": "Mira",
        "species_id": "human",
        "alive": True,
        "x": 20,
        "y": 30,
        "age": 25,
        "level": 3,
        "health": 100,
        "max_health": 100,
        "kills": 0,
        "kingdom_id": 1,
        "parent_ids": [],
        "is_king": False,
        "is_city_leader": False,
        "is_favorite": False,
        "traits": ["brave"],
        "equipment": [],
    }
    data.update(overrides)
    return ActorDetail.model_validate(data)


def _event(event_type: str, seq: int = 5) -> Event:
    return Event.model_validate(
        {
            "seq": seq,
            "type": event_type,
            "source": "game",
            "year": 20,
            "game_time": 200.0,
            "wall_time": "2026-12-03T19:40:00Z",
            "x": 20,
            "y": 30,
            "text": "Something happened",
            "params": {},
            "caused_by": None,
            "attribution": "none",
            "importance": 60,
        }
    )


@pytest.mark.parametrize(
    ("event_type", "expected_opener"),
    [
        ("diplomacy_war_started", "War has reached Aletalda, and every bell in town is ringing."),
        ("worldlog_disaster_meteor", "The skies turned against Aletalda today; we barely escaped."),
        ("king_killed", "We lost a ruler in Aletalda, and nobody knows who leads us next."),
        ("kingdom_new", "Aletalda is growing fast, and new walls are going up every day."),
        ("age_changed", "Everyone in Aletalda is talking about what just happened."),
    ],
)
def test_template_writer_exact_lines_per_family(event_type: str, expected_opener: str) -> None:
    writer = TemplateInterviewWriter()
    lines = writer.write(_actor(traits=["brave"]), "Aletalda", _event(event_type, seq=5))
    assert lines == [expected_opener, TRAIT_LINES["brave"]]


@pytest.mark.parametrize("trait", ["brave", "coward", "greedy", "wise"])
def test_template_writer_traits_and_neutral(trait: str) -> None:
    writer = TemplateInterviewWriter()
    lines = writer.write(_actor(traits=[trait]), "Aletalda", _event("king_killed", seq=5))
    assert lines[1] == TRAIT_LINES[trait]

    unknown_lines = writer.write(
        _actor(traits=["unlisted_trait"]), "Aletalda", _event("king_killed", seq=5)
    )
    assert unknown_lines[1] == NEUTRAL_TRAIT_LINE


def test_template_writer_idless_unit_single_line_and_length_bounds() -> None:
    writer = TemplateInterviewWriter()
    unit = IdlessUnit(name="Bram", species_id="human", kingdom_id=None, x=10, y=15)
    lines = writer.write(unit, None, _event("diplomacy_war_started", seq=12))
    assert len(lines) == 1
    assert len(lines[0]) <= MAX_LINE_CHARS

    long_kingdom = "KingdomOf" + ("VeryLongName" * 20)
    clamped = writer.write(_actor(traits=["wise"]), long_kingdom, _event("diplomacy_war_started"))
    assert 1 <= len(clamped) <= 2
    assert all(len(line) <= MAX_LINE_CHARS for line in clamped)


def test_build_interview_lines_custom_fallback() -> None:
    actor = _actor(traits=["wise"])
    event = _event("king_killed", seq=9)
    expected = TemplateInterviewWriter().write(actor, "Aletalda", event)

    class RaisingWriter:
        def write(self, actor, kingdom_name, event):
            raise RuntimeError("boom")

    class EmptyWriter:
        def write(self, actor, kingdom_name, event):
            return ["   ", ""]

    assert build_interview_lines(actor, "Aletalda", event, writer=RaisingWriter()) == expected
    assert build_interview_lines(actor, "Aletalda", event, writer=EmptyWriter()) == expected
