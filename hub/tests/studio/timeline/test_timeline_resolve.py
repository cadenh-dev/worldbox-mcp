import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from dataclasses import asdict
from fractions import Fraction
from pathlib import Path
from unittest.mock import Mock, call

import pytest

from aigod.studio.timeline import build, resolve_import
from aigod.studio.timeline.fcpxml import write_fcpxml


@pytest.mark.parametrize(
    ("platform", "env", "modules", "library"),
    [
        (
            "win32",
            {"PROGRAMDATA": "D:/ProgramData"},
            "D:/ProgramData/Blackmagic Design/DaVinci Resolve/Support/Developer/Scripting/Modules",
            "C:/Program Files/Blackmagic Design/DaVinci Resolve/fusionscript.dll",
        ),
        (
            "darwin",
            {},
            "/Library/Application Support/Blackmagic Design/DaVinci Resolve"
            "/Developer/Scripting/Modules",
            None,
        ),
        (
            "linux",
            {},
            "/opt/resolve/Developer/Scripting/Modules",
            "/opt/resolve/libs/Fusion/fusionscript.so",
        ),
        (
            "linux",
            {"RESOLVE_SCRIPT_API": "/custom/Scripting", "RESOLVE_SCRIPT_LIB": "/lib/test.so"},
            "/custom/Scripting/Modules",
            "/lib/test.so",
        ),
    ],
)
def test_module_paths(platform, env, modules, library):
    assert resolve_import.module_paths(platform, env) == (
        Path(modules),
        Path(library) if library else None,
    )


def test_project_name():
    assert resolve_import.project_name([], "test") == "aigod_test"
    assert resolve_import.project_name(["aigod_test", "aigod_test_2"], "test") == "aigod_test_3"


@pytest.mark.parametrize("has_markers", [False, True])
def test_resolve_flow(populated_episode, monkeypatch, has_markers):
    episode = populated_episode
    exports = episode.path / "exports"
    monkeypatch.setattr(
        build, "probe_media", lambda _: build.MediaInfo(Fraction(30000, 1001), 1920, 1080, 30)
    )
    model, _ = build.build_timeline(episode)
    xml = exports / "timeline.fcpxml"
    write_fcpxml(model, xml)
    (exports / "timeline_markers.json").write_text(
        json.dumps([asdict(marker) for marker in model.markers]), encoding="utf-8"
    )
    srt = exports / "subtitles.srt"
    srt.touch()

    resolve = Mock()
    manager = resolve.GetProjectManager.return_value
    episode_id = episode.record.episode_id
    name = f"aigod_{episode_id}"
    manager.GetProjectListInCurrentFolder.return_value = [name, f"{name}_2"]
    project = manager.CreateProject.return_value
    pool = project.GetMediaPool.return_value
    timeline = pool.ImportTimelineFromFile.return_value
    timeline.GetMarkers.return_value = {0: {}} if has_markers else {}
    subtitle = object()
    pool.ImportMedia.side_effect = [[], [subtitle]]
    timeline.GetTrackCount.return_value = 1
    timeline.GetStartFrame.return_value = 0

    assert resolve_import.import_episode(resolve, episode.path) is timeline
    manager_call = call.GetProjectManager()
    project_call = manager_call.CreateProject(f"{name}_3")
    pool_call = project_call.GetMediaPool()
    timeline_call = pool_call.ImportTimelineFromFile(
        str(xml), {"timelineName": episode_id, "importSourceClips": False}
    )
    expected_media = [
        str(episode.path / "test recording.mkv"),
        *(
            str(episode.path / "audio" / name)
            for name in ("speak.wav", "custom.wav", "sfx.wav", "music.mp3")
        ),
    ]
    expected = [
        manager_call,
        manager_call.GetProjectListInCurrentFolder(),
        project_call,
        project_call.SetSetting("timelineFrameRate", "29.97"),
        pool_call,
        pool_call.ImportMedia(expected_media),
        timeline_call,
        timeline_call.GetMarkers(),
    ]
    if not has_markers:
        expected.extend(
            [
                timeline_call.AddMarker(0, "Blue", "Rise & fall", "", 1),
                timeline_call.AddMarker(
                    360, "Red", "The turning point", "score=3.5, gods=zeus", 60
                ),
            ]
        )
    expected += [
        pool_call.ImportMedia([str(srt)]),
        project_call.SetCurrentTimeline(timeline),
        timeline_call.AddTrack("subtitle"),
        timeline_call.GetTrackCount("subtitle"),
        timeline_call.GetStartFrame(),
        pool_call.AppendToTimeline(
            [{"mediaPoolItem": subtitle, "trackIndex": 1, "recordFrame": 0}]
        ),
    ]
    assert resolve.mock_calls == expected


@pytest.mark.parametrize("module_missing", [True, False])
def test_resolve_exit_2(episode, monkeypatch, capsys, module_missing):
    def connect():
        if module_missing:
            raise ModuleNotFoundError("missing Resolve module")
        return None

    monkeypatch.setattr(resolve_import, "connect", connect)
    assert resolve_import.main([str(episode.path)]) == 2
    assert (
        "Could not load Resolve scripting" if module_missing else "not running"
    ) in capsys.readouterr().err


def test_script_has_no_hub_dependencies(tmp_path):
    script = tmp_path / "resolve_import.py"
    script.write_bytes(Path(resolve_import.__file__).read_bytes())
    result = subprocess.run(
        [sys.executable, "-IS", str(script), "--help"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "episode" in result.stdout


def test_resolve_rough_uses_its_markers_when_sidecar_was_replaced(populated_episode, monkeypatch):
    episode = populated_episode
    exports = episode.path / "exports"
    monkeypatch.setattr(
        build, "probe_media", lambda _: build.MediaInfo(Fraction(60), 1920, 1080, 30)
    )
    model, _ = build.build_timeline(episode, rough_cut=True, pad_s=1)
    xml = exports / "timeline_rough.fcpxml"
    write_fcpxml(model, xml)
    sidecar = exports / "timeline_markers.json"
    full, _ = build.build_timeline(episode)
    sidecar.write_text(json.dumps([asdict(marker) for marker in full.markers]), encoding="utf-8")
    markers = resolve_import._markers(ET.parse(xml).getroot(), sidecar, model.fps)
    assert markers == [asdict(marker) for marker in model.markers]


@pytest.mark.parametrize("in_pool", [True, False])
def test_subtitle_manual_step(tmp_path, capsys, in_pool):
    srt = tmp_path / "subtitles.srt"
    srt.touch()
    pool = Mock()
    pool.ImportMedia.return_value = [object()] if in_pool else []
    pool.AppendToTimeline.return_value = []
    resolve_import._import_subtitles(Mock(), pool, Mock(), srt, False)
    assert (
        "Drag subtitles.srt" if in_pool else "File > Import > Subtitle"
    ) in capsys.readouterr().out
