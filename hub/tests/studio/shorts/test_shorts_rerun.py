"""p06: a failed re-render leaves the previous short, and every failure is caught.

Rendering went straight to the final path, so a failed re-run deleted a short
that had played fine before. Each clip now renders into the work folder and
only replaces the previous file when ffmpeg succeeds.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from shorts_support import (
    make_episode,
    make_highlight,
    write_highlights,
    write_sheet,
)

from aigod.studio.characters.store import CharacterStore
from aigod.studio.shorts.render import export_shorts


def _probe(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    payload = {
        "streams": [{"width": 1920, "height": 1080}],
        "format": {"duration": "90.0"},
    }
    return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload), stderr="")


def _runner(output: bytes | None):
    """A fake `subprocess.run`: ffprobe answers, ffmpeg writes `output` or fails."""

    def run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        del kwargs
        if Path(cmd[0]).name.startswith("ffprobe"):
            return _probe(cmd)
        if output is None:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="encoder error")
        Path(cmd[-1]).write_bytes(output)
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    return run


def _episode_with_one_highlight(tmp_path: Path):
    root = tmp_path / "repo"
    recording = root / "recording.mp4"
    recording.parent.mkdir(parents=True)
    recording.write_bytes(b"fake-video")
    episode = make_episode(root, recording_file=recording)
    write_highlights(
        episode,
        [make_highlight("hl-1", score=90.0, title="First Battle", start_rec=10.0, end_rec=20.0)],
    )
    write_sheet(CharacterStore(root / "data"), "ignis", "Ignis")
    return episode, CharacterStore(root / "data")


def test_a_failed_rerun_keeps_the_previous_short(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    episode, store = _episode_with_one_highlight(tmp_path)

    monkeypatch.setattr(subprocess, "run", _runner(b"first-render"))
    _manifest, entries = export_shorts(episode, store)
    assert entries[0].ok
    target = episode.path / "exports" / "shorts" / entries[0].file
    assert target.read_bytes() == b"first-render"

    monkeypatch.setattr(subprocess, "run", _runner(None))
    _manifest, entries = export_shorts(episode, store)

    assert not entries[0].ok
    assert entries[0].error == "encoder error"
    assert target.read_bytes() == b"first-render", "a failed re-run must keep the old short"


@pytest.mark.parametrize(
    ("boom", "expected"),
    [
        (subprocess.TimeoutExpired(cmd="ffmpeg", timeout=600), "ffmpeg timed out after 600s"),
        (OSError("spawn failed"), "ffmpeg failed: spawn failed"),
    ],
)
def test_a_timeout_or_an_oserror_fails_that_short_cleanly(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    boom: BaseException,
    expected: str,
) -> None:
    episode, store = _episode_with_one_highlight(tmp_path)
    shorts_dir = episode.path / "exports" / "shorts"
    shorts_dir.mkdir(parents=True, exist_ok=True)
    previous = shorts_dir / "01_first-battle.mp4"
    previous.write_bytes(b"previous-short")

    def run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        del kwargs
        if Path(cmd[0]).name.startswith("ffprobe"):
            return _probe(cmd)
        raise boom

    monkeypatch.setattr(subprocess, "run", run)
    _manifest, entries = export_shorts(episode, store)

    assert [entry.ok for entry in entries] == [False]
    assert entries[0].error == expected
    assert previous.read_bytes() == b"previous-short"
