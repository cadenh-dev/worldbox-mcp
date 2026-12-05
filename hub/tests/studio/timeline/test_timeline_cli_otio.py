"""p04: `--format otio` without the video extra fails; `--format all` skips.

A run that was asked for OTIO and cannot write it must exit 1, so a script
around the CLI does not think the export succeeded.
"""

from __future__ import annotations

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
    return config


def test_explicit_otio_without_the_video_extra_exits_1(
    episode, config, monkeypatch, capsys
) -> None:
    del config
    monkeypatch.setitem(sys.modules, "opentimelineio", None)

    code = cli.main(["timeline", str(episode.path), "--format", "otio"])

    assert code == 1
    result = capsys.readouterr()
    assert "opentimelineio" in result.err
    assert "Traceback" not in result.err
    assert not (episode.path / "exports" / "timeline.otio").exists()


def test_format_all_without_the_video_extra_still_exits_0(
    episode, config, monkeypatch, capsys
) -> None:
    del config
    monkeypatch.setitem(sys.modules, "opentimelineio", None)

    assert cli.main(["timeline", str(episode.path)]) == 0

    result = capsys.readouterr()
    assert "Skipping .otio" in result.out
    assert (episode.path / "exports" / "timeline.fcpxml").is_file()
    assert (episode.path / "exports" / "timeline.edl").is_file()
    assert not (episode.path / "exports" / "timeline.otio").exists()
