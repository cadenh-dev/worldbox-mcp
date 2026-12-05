"""CLI and export tests for `aigod recap`."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest
from recaps_support import (
    make_config_dir,
    make_episode,
    make_highlight,
    write_highlights,
    write_sheet,
)

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core import cli
from aigod.memory.journal.store import JournalStore
from aigod.studio.characters.store import CharacterStore
from aigod.studio.recaps.script import CLOSER_TEXT, OPENER_TEXT
from aigod.studio.tts import NullTts

GODS_WITH_NARRATOR = """\
[[god]]
id = "ignis"
role = "god"
token_env = "AIGOD_H01_TEST_GOD"
patron_kingdom = "auto"
persona = "chaotic_trickster"
mana = { start = 100, max = 300, regen_per_year = 10 }

[[god]]
id = "chronicle"
role = "narrator"
token_env = "AIGOD_TOKEN_CHRONICLE"
persona = "narrator"
"""


def test_cli_recap_writes_all_outputs_with_null_engine(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "repo"
    config_dir = make_config_dir(root, gods_toml=GODS_WITH_NARRATOR)
    ep = make_episode(root, gods=["ignis", "chronicle"])
    write_highlights(
        ep,
        [make_highlight("h1", score=88.0, title="Fall of Ironhold", start_year=12)],
    )
    data_dir = root / "data"
    write_sheet(CharacterStore(data_dir), "ignis", "Ignis")
    JournalStore(data_dir).write_summary(
        "ignis",
        f"## Episode {ep.record.episode_id} (2026-12-05)\n- Burned the northern bridge.\n",
    )
    tts_tmp = tmp_path / "tts-temp"
    tts_tmp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tts_tmp))

    code = cli.main(
        [
            "recap",
            ep.record.episode_id,
            "--engine",
            "null",
            "--config-dir",
            str(config_dir),
        ]
    )

    assert code == 0
    md_path = ep.path / "exports" / "recap.md"
    json_path = ep.path / "exports" / "recap.json"
    wav_path = ep.path / "exports" / "recap.wav"
    assert md_path.is_file()
    assert json_path.is_file()
    assert wav_path.is_file()
    assert not list(tts_tmp.iterdir())

    md_text = md_path.read_text(encoding="utf-8")
    assert OPENER_TEXT in md_text
    assert "In year 12, Fall of Ironhold." in md_text
    assert "Ignis: Burned the northern bridge." in md_text
    assert CLOSER_TEXT in md_text

    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["source_episode_id"] == ep.record.episode_id
    assert payload["words"] > 0
    assert payload["duration_s"] > 0
    assert payload["voice"] == {"engine": "null", "voice_id": "null_default"}
    assert len(payload["lines"]) == 4
    assert all(
        line["start_s"] is not None and line["end_s"] is not None for line in payload["lines"]
    )

    out = capsys.readouterr().out
    assert str(md_path) in out
    assert str(json_path) in out
    assert str(wav_path) in out
    assert "words" in out


def test_cli_recap_cleans_up_wavs_when_synthesis_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "repo"
    config_dir = make_config_dir(root)
    ep = make_episode(root)
    tts_tmp = tmp_path / "tts-temp"
    tts_tmp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tts_tmp))

    synthesize = NullTts.synthesize

    async def fail_on_closer(
        self: NullTts, text: str, voice: str, *, speed: float = 1.0, pitch: float = 0.0
    ) -> Path:
        if text == CLOSER_TEXT:
            assert list(tts_tmp.rglob("*.wav"))
            raise HubError(HubErrorCode.GAME_REJECTED, "synthesis failed")
        return await synthesize(self, text, voice, speed=speed, pitch=pitch)

    monkeypatch.setattr(NullTts, "synthesize", fail_on_closer)

    code = cli.main(
        ["recap", ep.record.episode_id, "--engine", "null", "--config-dir", str(config_dir)]
    )

    assert code == 1
    assert "synthesis failed" in capsys.readouterr().err
    assert not list(tts_tmp.iterdir())


def test_cli_recap_no_audio_and_empty_episode_by_folder(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "repo"
    config_dir = make_config_dir(root)
    ep = make_episode(root, slug="empty")

    code = cli.main(
        [
            "recap",
            str(ep.path),
            "--no-audio",
            "--config-dir",
            str(config_dir),
        ]
    )

    assert code == 0
    md_path = ep.path / "exports" / "recap.md"
    json_path = ep.path / "exports" / "recap.json"
    wav_path = ep.path / "exports" / "recap.wav"
    assert md_path.is_file()
    assert json_path.is_file()
    assert not wav_path.exists()

    assert md_path.read_text(encoding="utf-8") == f"{OPENER_TEXT}\n\n{CLOSER_TEXT}\n"
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["duration_s"] is None
    assert [line["kind"] for line in payload["lines"]] == ["opener", "closer"]
    assert all(line["start_s"] is None and line["end_s"] is None for line in payload["lines"])

    out = capsys.readouterr().out
    assert "no audio" in out
    assert "no highlights or summaries" in out


def test_cli_recap_unknown_episode_exits_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "repo"
    config_dir = make_config_dir(root)

    code = cli.main(["recap", "does-not-exist", "--config-dir", str(config_dir)])

    assert code == 1
    err = capsys.readouterr().err
    assert "NOT_FOUND" in err
    assert "Traceback" not in err
