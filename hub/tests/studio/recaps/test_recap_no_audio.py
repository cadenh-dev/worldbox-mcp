"""p09: `recap --no-audio` must not leave the previous run's WAV behind.

An old `exports/recap.wav` no longer matches the new script, so a later edit
would cut a recap the viewer never hears.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from recaps_support import make_config_dir, make_episode

from aigod.core import cli


def test_no_audio_deletes_a_stale_recap_wav(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "repo"
    config_dir = make_config_dir(root)
    episode = make_episode(root, slug="stale-audio")
    exports = episode.path / "exports"
    stale_wav = exports / "recap.wav"
    stale_wav.write_bytes(b"audio of a longer, older recap")

    code = cli.main(
        ["recap", episode.record.episode_id, "--no-audio", "--config-dir", str(config_dir)]
    )

    assert code == 0
    assert (exports / "recap.md").is_file()
    assert not stale_wav.exists(), "the old audio does not match the new recap"
    payload = json.loads((exports / "recap.json").read_text(encoding="utf-8"))
    assert payload["duration_s"] is None
    assert "no audio" in capsys.readouterr().out
