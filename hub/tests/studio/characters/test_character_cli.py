"""Tests for `aigod character show|reset <god_id>` CLI commands."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from characters_support import make_sheet

from aigod.contracts.common import Emotion
from aigod.contracts.studio import CharacterSheet
from aigod.core import cli
from aigod.studio.characters.store import CharacterStore


def test_cli_character_show_prints_sheet(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data_dir = tmp_path / "data"
    store = CharacterStore(data_dir)
    expected = store.save(make_sheet("ignis"))

    exit_code = cli.main(["character", "show", "ignis", "--data-dir", str(data_dir)])
    assert exit_code == 0
    captured = capsys.readouterr()
    assert CharacterSheet.model_validate_json(captured.out) == expected


def test_cli_character_show_missing_returns_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data_dir = tmp_path / "data"
    exit_code = cli.main(["character", "show", "ignis", "--data-dir", str(data_dir)])
    assert exit_code == 1
    assert "NOT_FOUND" in capsys.readouterr().err


def test_cli_character_reset_prompts_and_respects_no(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    data_dir = tmp_path / "data"
    store = CharacterStore(data_dir)
    store.save(make_sheet("ignis"))
    monkeypatch.setattr("sys.stdin", io.StringIO("n\n"))

    exit_code = cli.main(["character", "reset", "ignis", "--data-dir", str(data_dir)])
    assert exit_code == 1
    assert store.exists("ignis")
    assert "Cancelled." in capsys.readouterr().out


def test_cli_character_reset_archives_folder_instead_of_deleting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    data_dir = tmp_path / "data"
    store = CharacterStore(data_dir)
    store.save(make_sheet("ignis", portraits={Emotion.neutral: "portraits/neutral.png"}))
    portrait = store.god_dir("ignis") / "portraits" / "neutral.png"
    portrait.parent.mkdir(parents=True)
    portrait.write_bytes(b"PNG")
    monkeypatch.setattr("sys.stdin", io.StringIO("yes\n"))

    exit_code = cli.main(["character", "reset", "ignis", "--data-dir", str(data_dir)])
    assert exit_code == 0

    assert not store.exists("ignis")
    assert not store.god_dir("ignis").exists()
    archived = list((data_dir / "gods").glob("ignis.*"))
    assert len(archived) == 1
    archived_path = archived[0]
    assert str(archived_path) in capsys.readouterr().out
    assert archived_path.is_dir()
    assert (archived_path / "character.json").is_file()
    assert (archived_path / "portraits" / "neutral.png").read_bytes() == b"PNG"


def test_cli_character_reset_missing_returns_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data_dir = tmp_path / "data"
    exit_code = cli.main(["character", "reset", "ignis", "--yes", "--data-dir", str(data_dir)])
    assert exit_code == 1
    assert "NOT_FOUND" in capsys.readouterr().err


def test_cli_character_uses_config_dir_when_data_dir_not_passed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "repo"
    config_dir = repo / "config"
    config_dir.mkdir(parents=True)
    (config_dir / "hub.toml").write_text(
        "\n".join(
            [
                "[hub]",
                'host = "127.0.0.1"',
                "port = 8730",
                'episodes_dir = "episodes"',
                'data_dir = "data"',
                "[bridge]",
                'url = "http://127.0.0.1:8723"',
                'token_env = "WORLDBOX_MCP_TOKEN"',
                "[game]",
                'dir = "C:/Games/worldbox"',
                'stats_db = "C:/stats.s3db"',
                "[events]",
                "poll_interval_s = 1.0",
                "[snapshots]",
                "every_years = 25",
                "keep = 12",
                "pre_destructive = true",
                "[obs]",
                "enabled = false",
                'url = "ws://127.0.0.1:4455"',
                'password_env = "OBS_PASSWORD"',
                "[tts]",
                'engine = "kokoro"',
                "live_playback = false",
                "[images]",
                'backend = "local_file"',
            ]
        ),
        encoding="utf-8",
    )
    store = CharacterStore(repo / "data")
    expected = store.save(make_sheet("ignis"))

    exit_code = cli.main(["character", "show", "ignis", "--config-dir", str(config_dir)])
    assert exit_code == 0
    assert CharacterSheet.model_validate_json(capsys.readouterr().out) == expected


def test_cli_character_show_escapes_non_ascii_for_cp1252_stdout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    store = CharacterStore(data_dir)
    expected = store.save(make_sheet("ignis", name="Σοφία 🔥"))

    raw = io.BytesIO()
    cp1252_stdout = io.TextIOWrapper(raw, encoding="cp1252", errors="strict")
    monkeypatch.setattr("sys.stdout", cp1252_stdout)

    exit_code = cli.main(["character", "show", "ignis", "--data-dir", str(data_dir)])
    cp1252_stdout.flush()
    assert exit_code == 0
    printed = raw.getvalue().decode("cp1252")
    assert CharacterSheet.model_validate_json(printed) == expected


def test_cli_character_reset_permission_error_returns_1_with_hint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    data_dir = tmp_path / "data"
    store = CharacterStore(data_dir)
    store.save(make_sheet("ignis"))

    def _deny_rename(self: Path, target: Path) -> Path:
        raise PermissionError("folder in use")

    monkeypatch.setattr(Path, "rename", _deny_rename)

    exit_code = cli.main(["character", "reset", "ignis", "--yes", "--data-dir", str(data_dir)])
    assert exit_code == 1
    assert "close programs using the folder" in capsys.readouterr().err
