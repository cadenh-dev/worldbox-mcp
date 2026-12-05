"""Reading the cue log, cue timing and speaker resolution.

Acceptance: `cues.closed.jsonl` preferred over `cues.jsonl`, non-speech cues
ignored; speaker names from character sheets with the god_id fallback; a
missing `end_rec`.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from subtitles_support import make_cue, write_cues, write_sheet

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.studio import CueKind
from aigod.core.episode import Episode
from aigod.studio.characters.store import CharacterStore
from aigod.studio.subtitles.export import (
    build_entries,
    cue_end_rec,
    export_episode,
    read_cues,
    speech_cues,
)


def test_closed_cues_file_is_preferred_and_non_speech_cues_are_ignored(
    episode: Episode,
) -> None:
    write_cues(episode, [make_cue("c000001", text="from the open log", start_rec=1.0, end_rec=2.0)])
    write_cues(
        episode,
        [
            make_cue("c000002", kind=CueKind.camera, text="camera", start_rec=0.5, end_rec=1.0),
            make_cue("c000003", text="from the closed log", start_rec=3.0, end_rec=5.0),
            make_cue("c000004", text="   ", start_rec=6.0, end_rec=7.0),
        ],
        closed=True,
    )
    speech = speech_cues(read_cues(episode.path))
    assert [cue.cue_id for cue in speech] == ["c000003"]


def test_speech_cues_are_sorted_by_start_rec_then_cue_id(episode: Episode) -> None:
    write_cues(
        episode,
        [
            make_cue("c000003", text="third", start_rec=5.0, end_rec=6.0),
            make_cue("c000002", text="second", start_rec=5.0, end_rec=6.0),
            make_cue("c000001", text="first", start_rec=2.0, end_rec=3.0),
        ],
    )
    speech = speech_cues(read_cues(episode.path))
    assert [cue.cue_id for cue in speech] == ["c000001", "c000002", "c000003"]


def test_speaker_names_from_sheets_with_god_id_fallback(tmp_path: Path, episode: Episode) -> None:
    store = CharacterStore(tmp_path / "data")
    write_sheet(store, "ignis", "Ignis the Bright")
    write_cues(
        episode,
        [
            make_cue("c000001", god_id="ignis", text="hello", start_rec=0.0, end_rec=2.0),
            make_cue("c000002", god_id="terra", text="hi", start_rec=3.0, end_rec=4.0),
            make_cue("c000003", text="no god", start_rec=5.0, end_rec=6.0),
        ],
    )
    entries = build_entries(read_cues(episode.path), store, count_speaker_prefix=True)
    assert [entry.speaker for entry in entries] == ["Ignis the Bright", "terra", None]


def test_missing_end_rec_uses_the_duration_estimate() -> None:
    long_text = make_cue("c000001", text="x" * 50, start_rec=10.0)
    assert cue_end_rec(long_text, last_rec=0.0) == pytest.approx(10.0 + 0.06 * 50)
    short = make_cue("c000002", text="short", start_rec=0.0)
    assert cue_end_rec(short, last_rec=0.0) == pytest.approx(1.0)


def test_missing_end_rec_ends_at_the_last_known_rec_time(tmp_path: Path, episode: Episode) -> None:
    write_cues(
        episode,
        [
            make_cue("c000001", text="hi", start_rec=2.0),  # open cue
            make_cue("c000002", kind=CueKind.chapter, start_rec=1.0, end_rec=30.0),
        ],
    )
    store = CharacterStore(tmp_path / "data")
    result = export_episode(episode, store, formats="srt")
    content = result.paths[0].read_text(encoding="utf-8")
    assert "00:00:02,000 --> 00:00:30,000" in content


def test_export_writes_both_files_atomically_with_lf_and_utf8(
    tmp_path: Path, episode: Episode
) -> None:
    write_cues(
        episode,
        [make_cue("c000001", god_id="ignis", text="héllo wörld", start_rec=0.0, end_rec=2.0)],
    )
    store = CharacterStore(tmp_path / "data")
    write_sheet(store, "ignis", "Ignis")
    result = export_episode(episode, store)
    assert [path.name for path in result.paths] == ["subtitles.srt", "subtitles.vtt"]
    assert result.speech_cues == 1
    assert result.subtitle_count == 1
    srt_bytes = result.paths[0].read_bytes()
    assert b"\r" not in srt_bytes
    assert "Ignis: héllo wörld".encode() in srt_bytes
    vtt = result.paths[1].read_text(encoding="utf-8")
    assert vtt == "WEBVTT\n\n00:00:00.000 --> 00:00:02.000\n<v Ignis>héllo wörld</v>\n"


def test_read_cues_without_any_log_raises_not_found(tmp_path: Path) -> None:
    folder = tmp_path / "episodes" / "bare"
    folder.mkdir(parents=True)
    with pytest.raises(HubError) as exc_info:
        read_cues(folder)
    assert exc_info.value.code == HubErrorCode.NOT_FOUND


def test_read_cues_wraps_a_corrupt_log(episode: Episode) -> None:
    (episode.path / "cues.jsonl").write_text(
        "not json\n"
        + make_cue("c000001", text="x", start_rec=0.0, end_rec=1.0).model_dump_json()
        + "\n",
        encoding="utf-8",
    )
    with pytest.raises(HubError) as exc_info:
        read_cues(episode.path)
    assert exc_info.value.code == HubErrorCode.INTERNAL
