"""`aigod subtitles` CLI tests.

Acceptance: the CLI writes both files, honors `--format`, writes valid empty
files for an episode without speech and says so, and exits 1 for an unknown
episode.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from subtitles_support import make_config_dir, make_cue, make_episode, write_cues, write_sheet

from aigod.core import cli
from aigod.studio.characters.store import CharacterStore


def test_cli_writes_both_files_by_default(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "repo"
    config_dir = make_config_dir(root)
    episode = make_episode(root)
    write_cues(
        episode,
        [
            make_cue(
                "c000001",
                god_id="ignis",
                text="Hello world from the gods",
                start_rec=1.0,
                end_rec=4.0,
            )
        ],
    )
    store = CharacterStore(root / "data")
    write_sheet(store, "ignis", "Ignis")

    code = cli.main(["subtitles", episode.record.episode_id, "--config-dir", str(config_dir)])

    assert code == 0
    srt_path = episode.path / "exports" / "subtitles.srt"
    vtt_path = episode.path / "exports" / "subtitles.vtt"
    assert srt_path.is_file()
    assert vtt_path.is_file()
    out = capsys.readouterr().out
    assert str(srt_path) in out
    assert str(vtt_path) in out
    srt = srt_path.read_text(encoding="utf-8")
    assert srt == ("1\n00:00:01,000 --> 00:00:04,000\nIgnis: Hello world from the gods\n")
    vtt = vtt_path.read_text(encoding="utf-8")
    assert vtt == (
        "WEBVTT\n\n00:00:01.000 --> 00:00:04.000\n<v Ignis>Hello world from the gods</v>\n"
    )


def test_cli_format_srt_only_and_vtt_only_by_folder(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "repo"
    config_dir = make_config_dir(root)
    episode = make_episode(root, slug="fmt")
    write_cues(episode, [make_cue("c000001", text="one line", start_rec=0.0, end_rec=2.0)])

    code = cli.main(
        ["subtitles", episode.record.episode_id, "--format", "srt", "--config-dir", str(config_dir)]
    )
    assert code == 0
    assert (episode.path / "exports" / "subtitles.srt").is_file()
    assert not (episode.path / "exports" / "subtitles.vtt").exists()

    code = cli.main(
        ["subtitles", str(episode.path), "--format", "vtt", "--config-dir", str(config_dir)]
    )
    assert code == 0
    vtt = (episode.path / "exports" / "subtitles.vtt").read_text(encoding="utf-8")
    assert "00:00:00.000 --> 00:00:02.000\none line\n" in vtt
    assert "<v" not in vtt  # no god_id, so no speaker


def test_cli_empty_episode_writes_valid_empty_files_and_says_so(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "repo"
    config_dir = make_config_dir(root)
    episode = make_episode(root, slug="empty")  # Episode.create writes an empty cues.jsonl

    code = cli.main(["subtitles", episode.record.episode_id, "--config-dir", str(config_dir)])

    assert code == 0
    srt_path = episode.path / "exports" / "subtitles.srt"
    vtt_path = episode.path / "exports" / "subtitles.vtt"
    assert srt_path.read_text(encoding="utf-8") == ""
    assert vtt_path.read_text(encoding="utf-8") == "WEBVTT\n"
    out = capsys.readouterr().out
    assert str(srt_path) in out
    assert "no speech cues" in out


def test_cli_unknown_episode_exits_1(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = tmp_path / "repo"
    config_dir = make_config_dir(root)

    code = cli.main(["subtitles", "does-not-exist", "--config-dir", str(config_dir)])

    assert code == 1
    err = capsys.readouterr().err
    assert "NOT_FOUND" in err
    assert "Traceback" not in err
