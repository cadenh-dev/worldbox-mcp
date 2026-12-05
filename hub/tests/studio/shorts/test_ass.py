"""Golden string and unit tests for ASS vertical caption & title generation."""

from __future__ import annotations

from pathlib import Path

from shorts_support import make_cue, write_sheet

from aigod.contracts.studio import CueKind
from aigod.studio.characters.store import CharacterStore
from aigod.studio.shorts.ass import build_clip_ass, escape_ass, format_ass_time


def test_ass_golden_string_and_wrapping_escaping(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "data")
    write_sheet(store, "ignis", "Ignis")

    cues = [
        # Completely before clip [10.0, 25.0] -> excluded.
        make_cue("c000001", god_id="ignis", start_rec=1.0, end_rec=4.0, text="Earlier line."),
        # Non-speech cue -> ignored.
        make_cue("c000002", kind=CueKind.camera, start_rec=12.0, end_rec=14.0, text="zoom"),
        # Starts before clip and overlaps into clip -> clamped to 0:00:00.00..0:00:02.00.
        make_cue(
            "c000003",
            god_id="ignis",
            start_rec=8.0,
            end_rec=12.0,
            text="Fire {burns} \\ all!",
        ),
        # Long speech cue inside clip -> wraps at 24x2 and splits proportionally.
        make_cue(
            "c000004",
            god_id="mira",
            start_rec=13.0,
            end_rec=19.0,
            text="The northern kingdoms rise together against the dark tide",
        ),
        # Starts inside clip, ends after clip -> clamped to clip_len (15.0s).
        make_cue(
            "c000005",
            god_id=None,
            start_rec=22.0,
            end_rec=28.0,
            text="Farewell mortals",
        ),
    ]

    ass_text = build_clip_ass(
        "The Great Northern War & {Ash}",
        cues,
        store,
        clip_start=10.0,
        clip_end=25.0,
    )

    expected = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        "PlayResX: 1080\n"
        "PlayResY: 1920\n"
        "WrapStyle: 0\n"
        "ScaledBorderAndShadow: yes\n"
        "\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
        "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: Title,Arial,72,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,"
        "-1,0,0,0,100,100,0,0,1,4,2,8,60,60,120,1\n"
        "Style: Caption,Arial,56,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,"
        "0,0,0,0,100,100,0,0,1,4,2,2,60,60,300,1\n"
        "\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        "Dialogue: 0,0:00:00.00,0:00:02.00,Title,,0,0,0,,The Great Northern War &\\N\\{Ash\\}\n"
        "Dialogue: 0,0:00:00.00,0:00:02.00,Caption,,0,0,0,,Ignis: Fire \\{burns\\} \\\\\\Nall!\n"
        "Dialogue: 0,0:00:03.00,0:00:06.93,Caption,,0,0,0,,"
        "mira: The northern\\Nkingdoms rise together\n"
        "Dialogue: 0,0:00:06.93,0:00:09.00,Caption,,0,0,0,,against the dark tide\n"
        "Dialogue: 0,0:00:12.00,0:00:15.00,Caption,,0,0,0,,Farewell mortals\n"
    )
    assert ass_text == expected


def test_ass_hard_splits_overlong_word_at_24_chars(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "data")
    cues = [
        make_cue(
            "c000001",
            god_id=None,
            start_rec=0.0,
            end_rec=4.0,
            text="A" * 30,
        )
    ]
    ass_text = build_clip_ass("Title", cues, store, clip_start=0.0, clip_end=15.0)
    caption_lines = [line for line in ass_text.splitlines() if ",Caption," in line]
    assert caption_lines == [
        f"Dialogue: 0,0:00:00.00,0:00:04.00,Caption,,0,0,0,,{'A' * 24}\\N{'A' * 6}"
    ]


def test_ass_helpers_time_and_escape() -> None:
    assert format_ass_time(0.0) == "0:00:00.00"
    assert format_ass_time(3661.504) == "1:01:01.50"
    assert escape_ass(r"a\b {c}") == r"a\\b \{c\}"


def test_ass_title_truncates_to_60_chars(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "data")
    long_title = "An Extraordinarily Long Title About An Ancient Kingdom Falling Into Complete Ruin"
    ass_text = build_clip_ass(long_title, [], store, clip_start=0.0, clip_end=15.0)
    title_line = [line for line in ass_text.splitlines() if ",Title," in line][0]
    rendered_text = title_line.split(",,0,0,0,,", 1)[1].replace(r"\N", " ")
    assert len(rendered_text) <= 60
