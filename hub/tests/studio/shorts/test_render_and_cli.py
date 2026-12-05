"""Tests for ffmpeg_args, fake subprocess rendering, real ffmpeg e2e, and CLI."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from shorts_support import (
    make_config_dir,
    make_cue,
    make_episode,
    make_highlight,
    write_cues,
    write_highlights,
    write_sheet,
)

from aigod.core import cli
from aigod.studio.characters.store import CharacterStore
from aigod.studio.shorts.render import export_shorts, ffmpeg_args


def test_ffmpeg_args_exact_list() -> None:
    cmd = ffmpeg_args(
        "episode.mp4",
        12.5,
        15.0,
        "crop=608:1080:656:0",
        "captions.ass",
        "01_epic.mp4",
    )
    assert cmd == [
        "ffmpeg",
        "-y",
        "-ss",
        "12.500",
        "-i",
        "episode.mp4",
        "-t",
        "15.000",
        "-vf",
        "crop=608:1080:656:0,scale=1080:1920,subtitles=captions.ass",
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "20",
        "-c:a",
        "aac",
        "-b:a",
        "160k",
        "-movflags",
        "+faststart",
        "01_epic.mp4",
    ]


def test_fake_ffmpeg_partial_failure_writes_manifest_and_cleans_workdir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "repo"
    config_dir = make_config_dir(root)
    recording = root / "recording.mp4"
    recording.write_bytes(b"fake-video")
    episode = make_episode(root, recording_file=recording)
    write_highlights(
        episode,
        [
            make_highlight("hl-1", score=90.0, title="First Battle", start_rec=10.0, end_rec=20.0),
            make_highlight("hl-2", score=80.0, title="Second Battle", start_rec=30.0, end_rec=40.0),
            make_highlight("hl-3", score=70.0, title="Third Battle", start_rec=50.0, end_rec=60.0),
        ],
    )
    write_cues(
        episode,
        [make_cue("c000001", god_id="ignis", start_rec=12.0, end_rec=15.0, text="Burn it!")],
    )
    write_sheet(CharacterStore(root / "data"), "ignis", "Ignis")

    work_dirs: list[Path] = []

    def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        if Path(cmd[0]).name.startswith("ffprobe"):
            payload = {"streams": [{"width": 1920, "height": 1080}], "format": {"duration": "90.0"}}
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload), stderr="")
        cwd = Path(str(kwargs["cwd"]))
        work_dirs.append(cwd)
        assert (cwd / "captions.ass").is_file()
        assert kwargs["timeout"] == 600
        out_path = Path(cmd[-1])
        if out_path.name.startswith("02_"):
            out_path.write_bytes(b"corrupt")
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="encoder error\nbad frame")
        out_path.write_bytes(b"mp4-data")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)

    code = cli.main(["shorts", episode.record.episode_id, "--config-dir", str(config_dir)])

    assert code == 0
    out = capsys.readouterr().out
    shorts_dir = episode.path / "exports" / "shorts"
    assert (shorts_dir / "01_first-battle.mp4").is_file()
    assert not (shorts_dir / "02_second-battle.mp4").exists()
    assert (shorts_dir / "03_third-battle.mp4").is_file()
    assert str(shorts_dir / "01_first-battle.mp4") in out
    assert "FAILED" in out and "bad frame" in out

    # Temp work folders must be removed after each render.
    assert len(work_dirs) == 3
    assert all(not d.exists() for d in work_dirs)

    manifest = json.loads((shorts_dir / "shorts.json").read_text(encoding="utf-8"))
    assert [item["rank"] for item in manifest] == [1, 2, 3]
    assert manifest[0]["ok"] is True
    assert "error" not in manifest[0]
    assert manifest[1]["ok"] is False
    assert manifest[1]["error"] == "bad frame"
    assert manifest[2]["ok"] is True


def test_cli_exits_1_when_every_short_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "repo"
    config_dir = make_config_dir(root)
    recording = root / "recording.mp4"
    recording.write_bytes(b"fake-video")
    episode = make_episode(root, recording_file=recording)
    write_highlights(episode, [make_highlight("hl-1", start_rec=10.0, end_rec=20.0)])

    def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        if Path(cmd[0]).name.startswith("ffprobe"):
            payload = {"streams": [{"width": 1920, "height": 1080}], "format": {"duration": "60.0"}}
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload), stderr="")
        return subprocess.CompletedProcess(cmd, 2, stdout="", stderr="boom")

    monkeypatch.setattr(subprocess, "run", fake_run)

    code = cli.main(["shorts", str(episode.path), "--config-dir", str(config_dir)])
    assert code == 1
    manifest = json.loads((episode.path / "exports" / "shorts" / "shorts.json").read_text())
    assert manifest[0]["ok"] is False
    assert manifest[0]["error"] == "boom"


def test_cli_dry_run_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "repo"
    config_dir = make_config_dir(root)
    recording = root / "recording.mp4"
    recording.write_bytes(b"fake-video")
    episode = make_episode(root, recording_file=recording)
    write_highlights(
        episode,
        [
            make_highlight("hl-1", score=90.0, title="First", start_rec=10.0, end_rec=20.0),
            make_highlight("hl-2", score=50.0, title="Second", start_rec=30.0, end_rec=40.0),
        ],
    )

    seen_cmds: list[list[str]] = []

    def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        seen_cmds.append(cmd)
        assert Path(cmd[0]).name.startswith("ffprobe")
        payload = {"streams": [{"width": 1920, "height": 1080}], "format": {"duration": "80.0"}}
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload), stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)

    code = cli.main(
        [
            "shorts",
            episode.record.episode_id,
            "--top",
            "1",
            "--dry-run",
            "--config-dir",
            str(config_dir),
        ]
    )

    assert code == 0
    assert len(seen_cmds) == 1  # only ffprobe ran, never ffmpeg
    assert not (episode.path / "exports" / "shorts").exists()
    out = capsys.readouterr().out
    assert "hl-1" in out
    assert "hl-2" not in out
    assert "ffmpeg" in out
    assert "subtitles=captions.ass" in out


def test_cli_missing_highlights_and_missing_recording_exit_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "repo"
    config_dir = make_config_dir(root)
    episode = make_episode(root)

    # Missing highlights.json -> exit 1
    code_no_hl = cli.main(["shorts", episode.record.episode_id, "--config-dir", str(config_dir)])
    assert code_no_hl == 1
    err_no_hl = capsys.readouterr().err
    assert "NOT_FOUND" in err_no_hl
    assert "Traceback" not in err_no_hl

    # Highlights exist, recording missing -> exit 1
    write_highlights(episode, [make_highlight("hl-1")])
    code_no_rec = cli.main(["shorts", episode.record.episode_id, "--config-dir", str(config_dir)])
    assert code_no_rec == 1
    err_no_rec = capsys.readouterr().err
    assert "NOT_FOUND" in err_no_rec
    assert "Traceback" not in err_no_rec


def test_export_shorts_missing_ffmpeg_raises_not_found(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    recording = root / "recording.mp4"
    recording.write_bytes(b"fake")
    episode = make_episode(root, recording_file=recording)
    write_highlights(episode, [make_highlight("hl-1")])
    store = CharacterStore(root / "data")

    monkeypatch.setattr(shutil, "which", lambda name: None)
    with pytest.raises(Exception) as exc_info:
        export_shorts(
            episode,
            store,
            probe_runner=lambda cmd, **kw: subprocess.CompletedProcess(
                cmd,
                0,
                stdout=json.dumps(
                    {"streams": [{"width": 1920, "height": 1080}], "format": {"duration": "60.0"}}
                ),
                stderr="",
            ),
        )
    assert "NOT_FOUND" in str(exc_info.value)


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg and ffprobe are required for the real-ffmpeg end-to-end test",
)
def test_real_ffmpeg_end_to_end_4s_clip(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    config_dir = make_config_dir(root)
    src = root / "source.mp4"

    # Generate a 4 s 1920x1080 testsrc + sine clip.
    gen = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=4:size=1920x1080:rate=30",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=4",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(src),
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert gen.returncode == 0, gen.stderr

    episode = make_episode(root, slug="real-e2e", recording_file=src)
    write_highlights(
        episode,
        [
            make_highlight(
                "hl-real",
                score=95.0,
                title="Dawn of Fire",
                start_year=10,
                end_year=12,
                start_rec=1.0,
                end_rec=2.5,
                gods=["ignis"],
            )
        ],
    )
    write_cues(
        episode,
        [
            make_cue(
                "c000001", god_id="ignis", start_rec=0.5, end_rec=3.0, text="Let there be flame!"
            )
        ],
    )
    write_sheet(CharacterStore(root / "data"), "ignis", "Ignis")

    code = cli.main(["shorts", episode.record.episode_id, "--config-dir", str(config_dir)])
    assert code == 0

    out_mp4 = episode.path / "exports" / "shorts" / "01_dawn-of-fire.mp4"
    assert out_mp4.is_file()

    probe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height",
            "-of",
            "json",
            str(out_mp4),
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    stream = json.loads(probe.stdout)["streams"][0]
    assert stream["width"] == 1080
    assert stream["height"] == 1920

    manifest = json.loads((episode.path / "exports" / "shorts" / "shorts.json").read_text())
    assert len(manifest) == 1
    assert manifest[0]["ok"] is True
    assert manifest[0]["file"] == "01_dawn-of-fire.mp4"
    assert manifest[0]["duration_s"] == pytest.approx(4.0, abs=0.01)
