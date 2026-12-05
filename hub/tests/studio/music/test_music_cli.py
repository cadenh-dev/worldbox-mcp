"""`aigod music` CLI tests: WP p08 acceptance (library print, episode timeline)."""

from __future__ import annotations

from pathlib import Path

import pytest
from music_support import make_config_dir, make_episode, make_library

from aigod.contracts.studio import Cue, CueKind
from aigod.core import cli
from aigod.core.episode import Episode


def _write_cues(episode: Episode, cues: list[Cue]) -> None:
    path = episode.path / "cues.jsonl"
    path.write_text("".join(cue.model_dump_json() + "\n" for cue in cues), encoding="utf-8")


def _music_cue(
    cue_id: str, *, start_rec: float, end_rec: float | None, params: dict[str, object]
) -> Cue:
    return Cue(
        cue_id=cue_id,
        kind=CueKind.music,
        start_rec=start_rec,
        end_rec=end_rec,
        audio_path="../../data/music/peace/calm-01.ogg",
        params=params,
    )


def test_cli_prints_library_for_a_temp_library(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "repo"
    config_dir = make_config_dir(root)
    music = make_library(root / "data")

    code = cli.main(["music", "--config-dir", str(config_dir)])

    assert code == 0
    out = capsys.readouterr().out
    assert f"music library: {music}" in out
    assert "  peace: 2 track(s)" in out
    assert "    peace/calm-01.ogg" in out
    assert "    peace/calm-02.mp3" in out
    assert "  war: 1 track(s)" in out
    assert "    war/battle-01.ogg" in out
    assert "  stingers: 2" in out
    assert "    stingers/war_horn.ogg" in out
    # Empty moods show the folder to fill.
    assert f"  tension: empty - put ogg/mp3/wav/flac files in {music / 'tension'}" in out
    assert f"  disaster: empty - put ogg/mp3/wav/flac files in {music / 'disaster'}" in out


def test_cli_empty_library_prints_folders_and_exits_0(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "repo"
    config_dir = make_config_dir(root)

    code = cli.main(["music", "--config-dir", str(config_dir)])

    assert code == 0
    out = capsys.readouterr().out
    assert "  peace: empty" in out
    assert "  stingers: empty" in out
    assert str(root / "data" / "music" / "peace") in out


def test_cli_episode_prints_the_mood_timeline(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "repo"
    config_dir = make_config_dir(root)
    make_library(root / "data")
    episode = make_episode(root, "tunes")
    _write_cues(
        episode,
        [
            _music_cue(
                "c000001",
                start_rec=0.0,
                end_rec=10.0,
                params={"mood": "peace", "track_id": "peace/calm-01.ogg", "reason_seq": None},
            ),
            _music_cue(
                "c000002",
                start_rec=10.0,
                end_rec=None,
                params={"mood": "war", "track_id": None, "reason_seq": 3},
            ),
        ],
    )

    code = cli.main(
        ["music", "--episode", episode.record.episode_id, "--config-dir", str(config_dir)]
    )

    assert code == 0
    out = capsys.readouterr().out
    assert "music library:" in out
    assert f"episode {episode.record.episode_id}: 2 music cue(s)" in out
    assert "  c000001 start=0 end=10 mood=peace track_id=peace/calm-01.ogg reason_seq=None" in out
    assert "  c000002 start=10 end=- mood=war track_id=None reason_seq=3" in out


def test_cli_episode_by_folder_path(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = tmp_path / "repo"
    config_dir = make_config_dir(root)
    episode = make_episode(root, "byfolder")
    _write_cues(
        episode,
        [
            _music_cue(
                "c000001",
                start_rec=1.5,
                end_rec=None,
                params={"mood": "peace", "track_id": None, "reason_seq": None},
            )
        ],
    )

    code = cli.main(["music", "--episode", str(episode.path), "--config-dir", str(config_dir)])

    assert code == 0
    out = capsys.readouterr().out
    assert f"episode {episode.record.episode_id}: 1 music cue(s)" in out
    assert "  c000001 start=1.5 end=- mood=peace" in out


def test_cli_unknown_episode_exits_1(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = tmp_path / "repo"
    config_dir = make_config_dir(root)

    code = cli.main(["music", "--episode", "does-not-exist", "--config-dir", str(config_dir)])

    assert code == 1
    err = capsys.readouterr().err
    assert "NOT_FOUND" in err
    assert "Traceback" not in err
