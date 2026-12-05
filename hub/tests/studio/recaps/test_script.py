"""Tests for `aigod.studio.recaps.script`."""

from __future__ import annotations

import logging

import pytest
from recaps_support import make_highlight

from aigod.studio.recaps.facts import GodSummary, RecapFacts
from aigod.studio.recaps.script import (
    CLOSER_TEXT,
    MAX_WORDS,
    OPENER_TEXT,
    RecapLine,
    RecapLineKind,
    TemplateWriter,
    build_script,
    count_words,
)


def test_template_writer_exact_script_for_fixed_input() -> None:
    facts = RecapFacts(
        episode_id="20261205-120000-demo",
        highlights=(
            make_highlight(
                "h1",
                score=90.0,
                title="**The**   great fire   of [Oakhaven](https://example.com)",
                start_year=12,
                end_year=12,
            ),
            make_highlight(
                "h2",
                score=70.0,
                title="the *long* winter",
                start_year=15,
                end_year=18,
            ),
        ),
        gods=(
            GodSummary(
                god_id="ignis",
                name="Ignis",
                summary_bullet="Forged an alliance with `Elves`",
            ),
            GodSummary(
                god_id="aquos",
                name="Aquos",
                summary_bullet=None,
            ),
        ),
    )

    lines = TemplateWriter().write(facts)

    assert lines == [
        RecapLine(RecapLineKind.opener, OPENER_TEXT),
        RecapLine(RecapLineKind.highlight, "In year 12, The great fire of Oakhaven."),
        RecapLine(RecapLineKind.highlight, "Between year 15 and 18, the long winter."),
        RecapLine(RecapLineKind.god, "Ignis: Forged an alliance with Elves."),
        RecapLine(RecapLineKind.closer, CLOSER_TEXT),
    ]


def test_template_writer_word_budget_drops_highlights_first_then_gods() -> None:
    # 2 god lines of ~120 words each already exceed 225 words, so all
    # highlights are dropped first, then the second god line, leaving g1.
    long_title = " ".join(["battle"] * 38)
    long_bullet = " ".join(["scheming"] * 118)
    highlights = tuple(
        make_highlight(f"h{i}", score=float(100 - i), title=f"Event{i} {long_title}", start_year=i)
        for i in range(1, 6)
    )
    gods = (
        GodSummary(god_id="g1", name="Alpha", summary_bullet=f"G1 {long_bullet}"),
        GodSummary(god_id="g2", name="Beta", summary_bullet=f"G2 {long_bullet}"),
    )
    facts = RecapFacts(episode_id="20261205-120000-budget", highlights=highlights, gods=gods)

    lines = TemplateWriter().write(facts)

    assert count_words(lines) <= MAX_WORDS
    assert lines[0].kind == RecapLineKind.opener
    assert lines[-1].kind == RecapLineKind.closer
    # All highlights had to be dropped before dropping god g2; g1 remains.
    assert [line.kind for line in lines] == [
        RecapLineKind.opener,
        RecapLineKind.god,
        RecapLineKind.closer,
    ]
    assert lines[1].text.startswith("Alpha: G1 ")


def test_template_writer_drops_lowest_score_highlights_before_gods() -> None:
    # 3 highlights of ~55 words each + 1 god line of ~55 words -> dropping lowest-score
    # highlight (h3) brings total <= 225 while keeping h1, h2, and the god line.
    words_52 = " ".join(["ember"] * 52)
    highlights = (
        make_highlight("h3", score=60.0, title=f"Third {words_52}", start_year=3),
        make_highlight("h2", score=80.0, title=f"Second {words_52}", start_year=2),
        make_highlight("h1", score=95.0, title=f"First {words_52}", start_year=1),
    )
    gods = (GodSummary(god_id="ignis", name="Ignis", summary_bullet=f"Summary {words_52}"),)
    facts = RecapFacts(episode_id="20261205-120000-order", highlights=highlights, gods=gods)

    lines = TemplateWriter().write(facts)

    assert count_words(lines) <= MAX_WORDS
    kinds = [line.kind for line in lines]
    assert kinds == [
        RecapLineKind.opener,
        RecapLineKind.highlight,
        RecapLineKind.highlight,
        RecapLineKind.god,
        RecapLineKind.closer,
    ]
    assert "First " in lines[1].text
    assert "Second " in lines[2].text


def test_build_script_falls_back_when_custom_writer_raises_or_returns_empty(
    caplog: pytest.LogCaptureFixture,
) -> None:
    facts = RecapFacts(episode_id="20261205-120000-fb", highlights=(), gods=())
    expected = TemplateWriter().write(facts)

    class RaisingWriter:
        def write(self, facts: RecapFacts) -> list[RecapLine]:
            raise RuntimeError("boom")

    class EmptyWriter:
        def write(self, facts: RecapFacts) -> list[RecapLine]:
            return []

    with caplog.at_level(logging.WARNING):
        assert build_script(facts, writer=RaisingWriter()) == expected
        assert build_script(facts, writer=EmptyWriter()) == expected

    assert "falling back to template" in caplog.text
