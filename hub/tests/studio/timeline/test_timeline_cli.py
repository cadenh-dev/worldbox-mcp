import json
import sys
from types import SimpleNamespace

import pytest

from aigod.core import cli
from aigod.core.commands import timeline
from aigod.studio.timeline import probe


@pytest.fixture
def config(episode, monkeypatch):
    config = SimpleNamespace(hub=SimpleNamespace(episodes_dir=str(episode.path.parent)))
    monkeypatch.setattr(timeline, "load_config", lambda _: config)
    monkeypatch.setattr(probe.shutil, "which", lambda _: None)


def test_default_cli_with_video_extra(populated_episode, config, capsys):
    pytest.importorskip("opentimelineio")
    episode = populated_episode
    assert cli.main(["timeline", episode.record.episode_id]) == 0
    assert {path.name for path in (episode.path / "exports").iterdir()} == {
        "highlights.json",
        "timeline.fcpxml",
        "timeline.edl",
        "timeline.otio",
        "timeline_markers.json",
        "resolve_import.py",
    }
    result = capsys.readouterr()
    assert "60 fps (fallback)" in result.out
    assert "no WAV=1, no audio_path=1, missing file=1" in result.out
    assert "warning: ffprobe not found" in result.err
    markers = json.loads(
        (episode.path / "exports" / "timeline_markers.json").read_text(encoding="utf-8")
    )
    assert markers[1] == {
        "frame": 720,
        "duration_frames": 120,
        "name": "The turning point",
        "note": "score=3.5, gods=zeus",
        "color": "red",
    }


def test_default_cli_without_video_extra(episode, config, monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "opentimelineio", None)
    assert cli.main(["timeline", str(episode.path)]) == 0
    assert {path.name for path in (episode.path / "exports").iterdir()} == {
        "timeline.fcpxml",
        "timeline.edl",
        "timeline_markers.json",
        "resolve_import.py",
    }
    assert "Skipping .otio" in capsys.readouterr().out


def test_format_and_rough_cut(populated_episode, config, capsys):
    episode = populated_episode
    assert (
        cli.main(
            [
                "timeline",
                str(episode.path),
                "--format",
                "edl",
                "--rough-cut",
                "--pad",
                "1",
                "--fps",
                "30000/1001",
            ]
        )
        == 0
    )
    exports = episode.path / "exports"
    assert {path.name for path in exports.iterdir()} == {
        "highlights.json",
        "timeline_rough.edl",
        "timeline_markers.json",
        "resolve_import.py",
    }
    assert (
        "* LOC: 00:00:07:00 RED The turning point" in (exports / "timeline_rough.edl").read_text()
    )
    assert "30000/1001 fps (--fps)" in capsys.readouterr().out


def test_unknown_episode(config, capsys):
    assert cli.main(["timeline", "missing"]) == 1
    assert "NOT_FOUND: episode not found: missing" in capsys.readouterr().err
