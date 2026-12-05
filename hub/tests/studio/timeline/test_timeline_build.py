import json
from fractions import Fraction
from subprocess import DEVNULL, CompletedProcess

import pytest

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.studio.timeline import build, probe
from aigod.studio.timeline.model import Marker, to_frame
from aigod.studio.timeline.probe import MediaInfo


@pytest.mark.parametrize(
    ("fps", "seconds", "expected"),
    [
        (Fraction(60), 1.5, 90),
        (Fraction(30), 0.05, 2),
        (Fraction(60), 0.075, 4),
        (Fraction(30000, 1001), 60.06, 1800),
        (Fraction(30000, 1001), 0.016, 0),
        (Fraction(30000, 1001), 0.017, 1),
    ],
)
def test_to_frame(fps, seconds, expected):
    assert to_frame(seconds, fps) == expected


@pytest.mark.parametrize(
    ("rate", "fps"), [("60/1", Fraction(60)), ("30000/1001", Fraction(30000, 1001))]
)
def test_probe_media(tmp_path, monkeypatch, rate, fps):
    recording = tmp_path / "a recording.mkv"
    recording.touch()
    monkeypatch.setattr(probe.shutil, "which", lambda key: "ffprobe" if key == "ffprobe" else None)

    def run(args, *, capture_output, check, stdin, timeout):
        assert capture_output and check
        assert stdin is DEVNULL and timeout == 60
        assert args == [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=r_frame_rate,width,height:format=duration",
            "-of",
            "json",
            str(recording),
        ]
        payload = {
            "streams": [{"r_frame_rate": rate, "width": 1280, "height": 720}],
            "format": {"duration": "12.25"},
        }
        return CompletedProcess(args, 0, stdout=json.dumps(payload).encode())

    monkeypatch.setattr(probe.subprocess, "run", run)
    assert probe.probe_media(recording) == MediaInfo(fps, 1280, 720, 12.25)


def test_probe_missing(tmp_path, monkeypatch):
    recording = tmp_path / "recording.mkv"
    with pytest.raises(HubError, match="recording not found") as error:
        probe.probe_media(recording)
    assert error.value.code == HubErrorCode.NOT_FOUND
    recording.touch()
    monkeypatch.setattr(probe.shutil, "which", lambda _: None)
    with pytest.raises(HubError, match="ffprobe not found") as error:
        probe.probe_media(recording)
    assert error.value.code == HubErrorCode.NOT_FOUND


def test_build_tracks_and_markers(populated_episode, monkeypatch):
    monkeypatch.setattr(build, "probe_media", lambda _: MediaInfo(Fraction(60), 1280, 720, 30))
    model, report = build.build_timeline(populated_episode, fps="30")
    assert (model.fps, model.width, model.height, model.duration_frames) == (30, 1280, 720, 900)
    assert report.fps_source == "--fps"
    assert report.warning is None
    assert report.skipped == {"no WAV": 1, "no audio_path": 1, "missing file": 1}
    assert [(track.name, track.kind) for track in model.tracks] == [
        ("V1", "video"),
        ("A1", "audio"),
        ("A2", "audio"),
        ("A3", "audio"),
    ]
    expected = [
        [("test recording.mkv", 0, 900)],
        [("test recording.mkv", 0, 900)],
        [("speak.wav", 30, 45), ("custom.wav", 90, 90)],
        [("sfx.wav", 60, 30), ("music.mp3", 120, 60)],
    ]
    for track, clips in zip(model.tracks, expected, strict=True):
        assert [
            (clip.media.name, clip.start_frame, clip.duration_frames) for clip in track.clips
        ] == clips
        assert all(clip.media.is_absolute() and clip.source_in_frame == 0 for clip in track.clips)
    assert model.markers == [
        Marker(0, 0, "Rise & fall", "", "blue"),
        Marker(360, 60, "The turning point", "score=3.5, gods=zeus", "red"),
    ]


def test_build_fallback(episode, write_cues):
    write_cues(
        {"cue_id": "chapter", "kind": "chapter", "start_rec": 3, "end_rec": 4, "text": "Act II"}
    )
    model, report = build.build_timeline(episode)
    assert (model.fps, model.width, model.height, model.duration_frames) == (60, 1920, 1080, 300)
    assert not model.tracks[0].clips and not model.tracks[1].clips
    assert model.markers == [Marker(180, 0, "Act II", "", "blue")]
    assert report.fps_source == "fallback"
    assert "no recording.file" in report.warning


def test_build_missing_recording_path_falls_back_to_highlight(populated_episode):
    episode = populated_episode
    episode.record.recording.file = str(episode.path / "missing")
    episode.save()
    model, report = build.build_timeline(episode)
    assert model.duration_frames == 15 * 60
    assert not model.tracks[0].clips
    assert "recording not found" in report.warning


def test_rough_build_keeps_speech_and_highlights(populated_episode, monkeypatch):
    monkeypatch.setattr(build, "probe_media", lambda _: MediaInfo(Fraction(60), 1280, 720, 30))
    model, report = build.build_timeline(populated_episode, rough_cut=True, pad_s=1)
    assert report.fps_source == "probe"
    assert model.name.endswith("_rough")
    # Speech ranges merge into [0.5, 6.5); the padded highlight is [11, 15).
    assert model.duration_frames == 600
    for track in model.tracks[:2]:
        assert [
            (clip.start_frame, clip.source_in_frame, clip.duration_frames) for clip in track.clips
        ] == [
            (0, 30, 360),
            (360, 660, 240),
        ]
    assert model.markers == [Marker(420, 120, "The turning point", "score=3.5, gods=zeus", "red")]
