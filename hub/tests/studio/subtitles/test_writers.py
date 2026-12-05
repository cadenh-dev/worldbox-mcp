"""Golden SRT/VTT output.

Acceptance: exact output for a fixed input, including the speaker prefix /
voice tag and VTT escaping.
"""

from __future__ import annotations

from aigod.studio.subtitles.split import CueSubtitles, Subtitle
from aigod.studio.subtitles.srt import format_srt_time, render_srt
from aigod.studio.subtitles.vtt import escape_vtt, format_vtt_time, render_vtt


def test_srt_golden_with_speaker_prefix_on_the_first_subtitle_only() -> None:
    entries = [
        CueSubtitles(
            cue_id="c000001",
            speaker="Ignis",
            subtitles=(
                Subtitle(2.0, 6.0, ("Fire answers to those who dare to", "ask.")),
                Subtitle(6.05, 10.0, ("And now", "the end")),
            ),
        ),
        CueSubtitles(
            cue_id="c000002",
            speaker=None,
            subtitles=(Subtitle(12.0, 13.5, ("No speaker here",)),),
        ),
    ]
    expected = (
        "1\n"
        "00:00:02,000 --> 00:00:06,000\n"
        "Ignis: Fire answers to those who dare to\n"
        "ask.\n"
        "\n"
        "2\n"
        "00:00:06,050 --> 00:00:10,000\n"
        "And now\n"
        "the end\n"
        "\n"
        "3\n"
        "00:00:12,000 --> 00:00:13,500\n"
        "No speaker here\n"
    )
    assert render_srt(entries) == expected


def test_srt_empty_is_an_empty_file() -> None:
    assert render_srt([]) == ""


def test_vtt_golden_with_voice_tag_and_escaping() -> None:
    entries = [
        CueSubtitles(
            cue_id="c000001",
            speaker="Ignis",
            subtitles=(Subtitle(2.0, 6.0, ("5 < 6 & 7 > 2", "plain")),),
        ),
    ]
    expected = (
        "WEBVTT\n\n00:00:02.000 --> 00:00:06.000\n<v Ignis>5 &lt; 6 &amp; 7 &gt; 2\nplain</v>\n"
    )
    assert render_vtt(entries) == expected


def test_vtt_empty_is_just_the_header() -> None:
    assert render_vtt([]) == "WEBVTT\n"


def test_vtt_escapes_the_speaker_name() -> None:
    entries = [CueSubtitles("c000001", "Tom & Jerry", (Subtitle(0.0, 1.0, ("hi",)),))]
    assert "<v Tom &amp; Jerry>hi</v>" in render_vtt(entries)


def test_time_formats() -> None:
    assert format_srt_time(0) == "00:00:00,000"
    assert format_srt_time(3661.5) == "01:01:01,500"
    assert format_srt_time(90000) == "25:00:00,000"
    assert format_vtt_time(0) == "00:00:00.000"
    assert format_vtt_time(3661.5) == "01:01:01.500"
    assert format_vtt_time(90000) == "25:00:00.000"


def test_escape_vtt() -> None:
    assert escape_vtt("a&b<c>d") == "a&amp;b&lt;c&gt;d"


def test_vtt_escapes_the_arrow_in_text() -> None:
    entries = [CueSubtitles("c000001", None, (Subtitle(0.0, 1.0, ("a --> b",)),))]
    assert "a --&gt; b" in render_vtt(entries)
