"""Wrapping and timing rules of `split.py`.

Acceptance: wrap at 42 chars x 2 lines; long text split across subtitles
with proportional times; overlong word hard-split; minimum 1 s, shift rule
and 0.05 s gap.
"""

from __future__ import annotations

import pytest

from aigod.studio.subtitles.split import (
    GAP_S,
    LINE_CHARS,
    MAX_LINES,
    MIN_S,
    split_cue,
    wrap_lines,
)


def test_wrap_fits_42_chars_and_two_lines_per_subtitle() -> None:
    text = "Fire answers to those who dare to ask loudly now"
    lines = wrap_lines(text)
    assert lines == ["Fire answers to those who dare to ask", "loudly now"]
    assert all(len(line) <= LINE_CHARS for line in lines)
    subtitles = split_cue(text, start=2.0, end=6.0)
    assert len(subtitles) == 1
    assert len(subtitles[0].lines) == MAX_LINES
    assert subtitles[0].start == 2.0
    assert subtitles[0].end == 6.0


def test_first_line_prefix_counts_toward_the_42() -> None:
    text = "Fire answers to those who dare to ask."
    assert wrap_lines(text) == ["Fire answers to those who dare to ask."]
    prefixed = wrap_lines(text, first_line_prefix="Ignis: ")
    assert prefixed == ["Fire answers to those who dare to", "ask."]
    assert len(prefixed[0]) <= LINE_CHARS - len("Ignis: ")


def test_long_text_splits_into_proportional_subtitles() -> None:
    text = " ".join(["a" * 40, "b" * 40, "c" * 40, "d" * 40, "e" * 10])
    subtitles = split_cue(text, start=0.0, end=170.0)
    assert [len(sub.lines) for sub in subtitles] == [2, 2, 1]
    # 80, 80 and 10 characters of 170 share the cue's time proportionally.
    assert [sub.end - sub.start for sub in subtitles] == pytest.approx([80.0, 80.0, 10.0])
    assert subtitles[0].start == 0.0
    assert subtitles[1].start == pytest.approx(subtitles[0].end + GAP_S)
    assert subtitles[2].start == pytest.approx(subtitles[1].end + GAP_S)
    assert subtitles[2].end == pytest.approx(170.0 + 2 * GAP_S)


def test_overlong_word_is_hard_split() -> None:
    text = "x" * 100
    lines = wrap_lines(text)
    assert lines == ["x" * 42, "x" * 42, "x" * 16]
    assert all(len(line) <= LINE_CHARS for line in lines)
    assert "".join(lines) == text
    subtitles = split_cue(text, start=0.0, end=10.0)
    assert [len(sub.lines) for sub in subtitles] == [2, 1]


def test_min_one_second_shifts_the_next_subtitle_and_keeps_the_gap() -> None:
    text = " ".join(["a" * 40, "b" * 40, "c" * 10])  # blocks of 80 and 10 chars
    subtitles = split_cue(text, start=0.0, end=1.5)
    assert len(subtitles) == 2
    assert subtitles[0].end - subtitles[0].start == pytest.approx(1.5 * 80 / 90)
    assert subtitles[1].end - subtitles[1].start >= MIN_S
    # The short second block still lasts MIN_S, so it shifts later by GAP_S.
    assert subtitles[1].start - subtitles[0].end == pytest.approx(GAP_S)
    assert subtitles[1].start > subtitles[0].end  # never overlaps, never dropped


def test_single_short_cue_still_lasts_one_second() -> None:
    subtitles = split_cue("hi", start=5.0, end=5.2)
    assert len(subtitles) == 1
    assert subtitles[0].start == 5.0
    assert subtitles[0].end == pytest.approx(5.0 + MIN_S)
