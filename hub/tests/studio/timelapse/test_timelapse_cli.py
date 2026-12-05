"""Tests for `aigod timelapse render`: dry run, output path, exit codes."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from timelapse_support import log_capture, make_config_dir, make_episode, make_png

from aigod.core import cli
from aigod.studio.timelapse.render import ASS_FILENAME, CONCAT_FILENAME, ffmpeg_args


@pytest.fixture
def config_dir(tmp_path: Path) -> Path:
    """A test config folder whose episodes live under `tmp_path / 'repo'`."""
    return make_config_dir(tmp_path / "repo")


@pytest.mark.asyncio
async def test_cli_dry_run_prints_the_frames_and_writes_nothing(
    tmp_path: Path, config_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    episode = make_episode(tmp_path / "repo")
    await log_capture(episode, 10, make_png(8, 8))
    await log_capture(episode, 20, make_png(8, 8))

    code = cli.main(
        [
            "timelapse",
            "render",
            episode.record.episode_id,
            "--dry-run",
            "--config-dir",
            str(config_dir),
        ]
    )

    assert code == 0
    out = capsys.readouterr().out
    assert "Year 10:" in out
    assert "Year 20:" in out
    assert "2 frames ->" in out
    assert "ffmpeg" in out
    assert "subtitles=years.ass" in out
    assert not (episode.path / "exports" / "timelapse.mp4").exists()


@pytest.mark.asyncio
async def test_cli_renders_prints_the_path_and_passes_fps(
    tmp_path: Path,
    config_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    episode = make_episode(tmp_path / "repo")
    await log_capture(episode, 10, make_png(8, 8))
    seen: list[list[str]] = []

    def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        seen.append(cmd)
        Path(cmd[-1]).write_bytes(b"mp4-data")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)

    code = cli.main(
        [
            "timelapse",
            "render",
            episode.record.episode_id,
            "--fps",
            "2",
            "--config-dir",
            str(config_dir),
        ]
    )

    assert code == 0
    out = capsys.readouterr().out
    assert "1 frames" in out
    out_path = episode.path / "exports" / "timelapse.mp4"
    assert str(out_path) in out
    assert out_path.read_bytes() == b"mp4-data"
    assert len(seen) == 1
    # `--fps 2` reaches the ffmpeg command.
    assert seen[0] == ffmpeg_args(CONCAT_FILENAME, ASS_FILENAME, Path(seen[0][-1]), fps=2)


@pytest.mark.asyncio
async def test_cli_exits_1_without_frames(
    tmp_path: Path, config_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    episode = make_episode(tmp_path / "repo")

    code = cli.main(["timelapse", "render", str(episode.path), "--config-dir", str(config_dir)])

    assert code == 1
    err = capsys.readouterr().err
    assert "NOT_FOUND" in err
    assert "Traceback" not in err


def test_cli_exits_1_for_an_unknown_episode(
    config_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = cli.main(["timelapse", "render", "no-such-episode", "--config-dir", str(config_dir)])

    assert code == 1
    err = capsys.readouterr().err
    assert "NOT_FOUND" in err
    assert "no-such-episode" in err
    assert "Traceback" not in err


def test_cli_timelapse_alone_prints_its_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["timelapse"]) == 0
    assert "render" in capsys.readouterr().out
