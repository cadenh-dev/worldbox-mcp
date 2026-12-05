"""Tests for `aigod.studio.timelapse.render`: concat list, year ASS, the ffmpeg run."""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from timelapse_support import WALL, log_capture, make_png

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.episode import Episode
from aigod.studio.timelapse.frames import (
    DIRECT_MODE,
    SKIP_RECORDING_WITHOUT_MAP_SCENE,
    append_record,
    captured_record,
    frame_path,
    relative_frame_path,
    skipped_record,
)
from aigod.studio.timelapse.render import (
    CONCAT_FILENAME,
    DEFAULT_FPS,
    FRAME_HEIGHT,
    FRAME_WIDTH,
    HOLD_LAST_S,
    SCALE_PAD_FILTER,
    ass_time,
    build_year_ass,
    concat_list,
    ffmpeg_args,
    plan_timelapse,
    render_timelapse,
    usable_frames,
)

EXPECTED_CONCAT = """\
ffconcat version 1.0
file '00010.png'
duration 0.25
file '00020.png'
duration 0.25
file '00030.png'
duration 2
file '00030.png'
"""

# The ASS header the renderer writes, verbatim. The two long `Format:` and
# `Style:` lines are built from shorter pieces to stay inside 100 columns.
EXPECTED_ASS_FORMAT = (
    "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
    "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
    "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding"
)
EXPECTED_ASS_STYLE = (
    "Style: Year,Arial,72,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,"
    "0,0,0,0,100,100,0,0,1,4,2,3,40,80,60,1"
)
EXPECTED_ASS = (
    "[Script Info]\n"
    "ScriptType: v4.00+\n"
    "PlayResX: 1920\n"
    "PlayResY: 1080\n"
    "WrapStyle: 2\n"
    "ScaledBorderAndShadow: yes\n"
    "\n"
    "[V4+ Styles]\n"
    f"{EXPECTED_ASS_FORMAT}\n"
    f"{EXPECTED_ASS_STYLE}\n"
    "\n"
    "[Events]\n"
    "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    "Dialogue: 0,0:00:00.00,0:00:00.25,Year,,0,0,0,,Year 10\n"
    "Dialogue: 0,0:00:00.25,0:00:00.50,Year,,0,0,0,,Year 20\n"
    "Dialogue: 0,0:00:00.50,0:00:02.50,Year,,0,0,0,,Year 30\n"
)


def test_the_render_defaults() -> None:
    assert DEFAULT_FPS == 4
    assert HOLD_LAST_S == 2.0
    assert (FRAME_WIDTH, FRAME_HEIGHT) == (1920, 1080)
    assert SCALE_PAD_FILTER == (
        "scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2"
    )


def test_concat_list_golden_for_three_frames() -> None:
    assert concat_list(["00010.png", "00020.png", "00030.png"]) == EXPECTED_CONCAT


def test_concat_list_repeats_the_last_frame_for_the_hold() -> None:
    # Without the trailing repeat ffmpeg drops the last duration entirely.
    assert concat_list(["00010.png"]) == (
        "ffconcat version 1.0\nfile '00010.png'\nduration 2\nfile '00010.png'\n"
    )
    assert concat_list(["00010.png", "00020.png"], fps=2, hold_last_s=1.5) == (
        "ffconcat version 1.0\n"
        "file '00010.png'\nduration 0.5\n"
        "file '00020.png'\nduration 1.5\n"
        "file '00020.png'\n"
    )


def test_concat_list_needs_a_frame() -> None:
    with pytest.raises(HubError) as exc_info:
        concat_list([])
    assert exc_info.value.code == HubErrorCode.BAD_ARGS


def test_year_ass_golden_for_three_frames() -> None:
    assert build_year_ass([10, 20, 30]) == EXPECTED_ASS


def test_year_ass_holds_the_last_frame() -> None:
    text = build_year_ass([5], hold_last_s=3.0)
    assert "Dialogue: 0,0:00:00.00,0:00:03.00,Year,,0,0,0,,Year 5\n" in text


def test_ass_time_formats_whole_and_fractional_seconds() -> None:
    assert ass_time(0) == "0:00:00.00"
    assert ass_time(2.5) == "0:00:02.50"
    assert ass_time(3725.25) == "1:02:05.25"
    assert ass_time(-1) == "0:00:00.00"


def test_ffmpeg_args_exact_list() -> None:
    assert ffmpeg_args("frames.txt", "years.ass", "exports/timelapse.mp4") == [
        "ffmpeg",
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        "frames.txt",
        "-vf",
        "scale=1920:1080:force_original_aspect_ratio=decrease,"
        "pad=1920:1080:(ow-iw)/2:(oh-ih)/2,subtitles=years.ass",
        "-r",
        "4",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-crf",
        "20",
        "-movflags",
        "+faststart",
        "exports/timelapse.mp4",
    ]


@pytest.mark.asyncio
async def test_usable_frames_skips_skipped_decades_missing_files_and_duplicates(
    episode: Episode,
) -> None:
    await log_capture(episode, 30, make_png(8, 8))
    await log_capture(episode, 10, make_png(8, 8))
    await log_capture(episode, 20, make_png(8, 8))
    # A decade the service skipped, and a frame whose PNG was deleted.
    await append_record(episode, skipped_record(40, SKIP_RECORDING_WITHOUT_MAP_SCENE))
    frame_path(episode, 20).unlink()
    # The same year logged twice (a hub restart) keeps the first usable file.
    await append_record(
        episode, captured_record(30, file=relative_frame_path(30), wall_time=WALL, mode=DIRECT_MODE)
    )

    frames = usable_frames(episode)

    assert [frame.year for frame in frames] == [10, 30]
    assert frames[0].path == frame_path(episode, 10)


@pytest.mark.asyncio
async def test_plan_orders_the_frames_by_year(episode: Episode) -> None:
    await log_capture(episode, 30, make_png(8, 8))
    await log_capture(episode, 10, make_png(8, 8))
    await log_capture(episode, 20, make_png(8, 8))

    plan = plan_timelapse(episode)

    assert plan.out_path == episode.path / "exports" / "timelapse.mp4"
    assert plan.concat_text == EXPECTED_CONCAT
    assert plan.ass_text == EXPECTED_ASS
    assert plan.command == ffmpeg_args(CONCAT_FILENAME, "years.ass", plan.out_path)


@pytest.mark.asyncio
async def test_no_frames_is_not_found(episode: Episode) -> None:
    with pytest.raises(HubError) as exc_info:
        plan_timelapse(episode)
    assert exc_info.value.code == HubErrorCode.NOT_FOUND
    assert "no timelapse frames" in str(exc_info.value)


@pytest.mark.asyncio
async def test_a_bad_fps_or_hold_is_bad_args(episode: Episode) -> None:
    await log_capture(episode, 10, make_png(8, 8))
    with pytest.raises(HubError) as fps_error:
        plan_timelapse(episode, fps=0)
    assert fps_error.value.code == HubErrorCode.BAD_ARGS
    with pytest.raises(HubError) as hold_error:
        plan_timelapse(episode, hold_last_s=0)
    assert hold_error.value.code == HubErrorCode.BAD_ARGS


@pytest.mark.asyncio
async def test_render_runs_ffmpeg_in_a_work_folder_and_replaces_the_output(
    episode: Episode, monkeypatch: pytest.MonkeyPatch
) -> None:
    await log_capture(episode, 10, make_png(8, 8))
    await log_capture(episode, 20, make_png(8, 8))

    seen: dict[str, object] = {}

    def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        seen["cmd"] = cmd
        seen["kwargs"] = kwargs
        cwd = Path(str(kwargs["cwd"]))
        seen["files"] = sorted(path.name for path in cwd.iterdir())
        seen["concat"] = (cwd / CONCAT_FILENAME).read_text(encoding="utf-8")
        seen["ass"] = (cwd / "years.ass").read_text(encoding="utf-8")
        Path(cmd[-1]).write_bytes(b"mp4-data")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    out_path = render_timelapse(episode)

    cmd = seen["cmd"]
    assert isinstance(cmd, list)
    # The output is a temp name next to the final file, so the replace is atomic.
    temp_out = Path(cmd[-1])
    assert temp_out.parent == episode.path / "exports"
    assert temp_out.name.startswith(".timelapse-") and temp_out.suffix == ".mp4"
    assert cmd == ffmpeg_args(CONCAT_FILENAME, "years.ass", temp_out)
    assert seen["files"] == ["00010.png", "00020.png", CONCAT_FILENAME, "years.ass"]
    assert seen["concat"] == concat_list(["00010.png", "00020.png"])
    assert seen["ass"] == build_year_ass([10, 20])
    kwargs = seen["kwargs"]
    assert isinstance(kwargs, dict)
    assert kwargs["stdin"] is subprocess.DEVNULL
    assert kwargs["timeout"] == 600
    assert kwargs["text"] is True
    assert kwargs["encoding"] == "utf-8"
    assert kwargs["errors"] == "replace"
    assert kwargs["check"] is False

    assert out_path == episode.path / "exports" / "timelapse.mp4"
    assert out_path.read_bytes() == b"mp4-data"
    # No temp MP4 and no work folder are left behind.
    assert sorted(path.name for path in out_path.parent.iterdir()) == ["timelapse.mp4"]


@pytest.mark.asyncio
async def test_a_failed_render_leaves_no_output(
    episode: Episode, monkeypatch: pytest.MonkeyPatch
) -> None:
    await log_capture(episode, 10, make_png(8, 8))

    def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="encoder error\nboom")

    monkeypatch.setattr(subprocess, "run", fake_run)

    with pytest.raises(HubError) as exc_info:
        render_timelapse(episode)

    assert exc_info.value.code == HubErrorCode.INTERNAL
    assert "boom" in str(exc_info.value)
    assert not (episode.path / "exports" / "timelapse.mp4").exists()
    assert list((episode.path / "exports").iterdir()) == []


@pytest.mark.asyncio
async def test_a_timed_out_render_is_an_internal_error(
    episode: Episode, monkeypatch: pytest.MonkeyPatch
) -> None:
    await log_capture(episode, 10, make_png(8, 8))

    def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(cmd, 600)

    monkeypatch.setattr(subprocess, "run", fake_run)

    with pytest.raises(HubError) as exc_info:
        render_timelapse(episode)

    assert exc_info.value.code == HubErrorCode.INTERNAL
    assert "timed out after 600s" in str(exc_info.value)
    assert list((episode.path / "exports").iterdir()) == []


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg and ffprobe are required for the real-ffmpeg end-to-end test",
)
@pytest.mark.asyncio
async def test_real_ffmpeg_renders_a_1920x1080_timelapse(episode: Episode, tmp_path: Path) -> None:
    # Three tiny PNGs of different shapes: the scale/pad chain has to fit them.
    await log_capture(episode, 10, make_png(64, 36, (200, 40, 40)))
    await log_capture(episode, 20, make_png(36, 64, (40, 200, 40)))
    await log_capture(episode, 30, make_png(48, 48, (40, 40, 200)))

    out_path = render_timelapse(episode)

    assert out_path.is_file()
    probe = _probe(out_path)
    stream = probe["streams"][0]
    assert (stream["width"], stream["height"]) == (FRAME_WIDTH, FRAME_HEIGHT)
    # Two frames at 4 fps plus the 2 s hold on the last one.
    assert float(probe["format"]["duration"]) == pytest.approx(2.5, abs=0.2)

    # The year counter really is burned in: white pixels in the bottom right.
    frame = tmp_path / "frame.png"
    await asyncio.to_thread(_extract_frame, out_path, frame)
    assert _white_pixels_in_bottom_right(frame) > 100


def _extract_frame(video: Path, target: Path) -> None:
    """Pull one still out of the video; 1.9 s is inside the held last frame."""
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-ss",
            "1.9",
            "-i",
            str(video),
            "-frames:v",
            "1",
            str(target),
        ],
        check=True,
        capture_output=True,
        timeout=60,
    )


def _probe(path: Path) -> dict[str, object]:
    """`ffprobe` the rendered video: size and duration."""
    proc = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height:format=duration",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    return json.loads(proc.stdout)


def _white_pixels_in_bottom_right(path: Path) -> int:
    """How many near-white pixels sit in the bottom-right part of the frame."""
    from PIL import Image

    with Image.open(path) as image:
        rgb = image.convert("RGB")
        width, height = rgb.size
        box = rgb.crop((width // 2, int(height * 0.7), width, height)).convert("L")
        return sum(1 for value in box.tobytes() if value > 200)
