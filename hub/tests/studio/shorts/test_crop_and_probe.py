"""Tests for centered 9:16 crop math and ffprobe video inspection."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.studio.shorts.crop import crop_dimensions, crop_filter
from aigod.studio.shorts.probe import VideoInfo, probe_video


def test_crop_math_1920x1080_2560x1440_and_odd_widths() -> None:
    # 1920x1080 -> 1080*9/16 = 607.5 -> round_even = 608, x = (1920-608)/2 = 656
    assert crop_dimensions(1920, 1080) == (608, 1080, 656, 0)
    assert crop_filter(1920, 1080) == "crop=608:1080:656:0"

    # 2560x1440 -> 1440*9/16 = 810, (2560-810)/2 = 875 -> round_even = 876
    assert crop_dimensions(2560, 1440) == (810, 1440, 876, 0)
    assert crop_filter(2560, 1440) == "crop=810:1440:876:0"

    # Odd width wider than target crop: (1921 - 608) / 2 = 656.5 -> round_even = 656
    assert crop_dimensions(1921, 1080) == (608, 1080, 656, 0)
    assert crop_filter(1921, 1080) == "crop=608:1080:656:0"

    # Odd width close to crop width: (611 - 608) / 2 = 1.5 -> round_even = 2; 2 + 608 <= 611
    assert crop_dimensions(611, 1080) == (608, 1080, 2, 0)

    # Narrower odd width: full width, x = 0
    assert crop_dimensions(501, 1080) == (501, 1080, 0, 0)
    assert crop_filter(501, 1080) == "crop=501:1080:0:0"


def test_crop_rejects_non_positive_dimensions() -> None:
    with pytest.raises(HubError) as exc_info:
        crop_filter(0, 1080)
    assert exc_info.value.code == HubErrorCode.BAD_ARGS


def test_probe_video_parses_ffprobe_json(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    video = tmp_path / "rec.mp4"
    video.write_bytes(b"fake")
    monkeypatch.setattr(
        shutil, "which", lambda name: "/usr/bin/ffprobe" if name == "ffprobe" else None
    )

    seen_cmds: list[list[str]] = []

    def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        seen_cmds.append(cmd)
        payload = {
            "streams": [{"width": 2560, "height": 1440}],
            "format": {"duration": "123.456"},
        }
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload), stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    info = probe_video(video)

    assert info == VideoInfo(width=2560, height=1440, duration_s=123.456)
    assert seen_cmds[0][0] == "/usr/bin/ffprobe"
    assert str(video) in seen_cmds[0]


def test_probe_video_missing_file_or_ffprobe_raises_not_found(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    missing = tmp_path / "missing.mp4"
    with pytest.raises(HubError) as exc_missing:
        probe_video(missing)
    assert exc_missing.value.code == HubErrorCode.NOT_FOUND

    video = tmp_path / "rec.mp4"
    video.write_bytes(b"fake")
    monkeypatch.setattr(shutil, "which", lambda name: None)
    with pytest.raises(HubError) as exc_no_bin:
        probe_video(video)
    assert exc_no_bin.value.code == HubErrorCode.NOT_FOUND
    assert "ffprobe" in exc_no_bin.value.message
