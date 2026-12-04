"""Tests for `aigod journal show|summarize` CLI commands."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from journal_support import make_episode, make_event

from aigod.core import cli
from aigod.core.testing import write_test_importance
from aigod.memory.journal import JournalEntry, JournalStore


def _write_temp_config(repo: Path) -> Path:
    cfg_dir = repo / "config"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "hub.toml").write_text(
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
                'engine = "null"',
                "live_playback = false",
                "[images]",
                'backend = "local_file"',
            ]
        ),
        encoding="utf-8",
    )
    (cfg_dir / "gods.toml").write_text(
        "\n".join(
            [
                "[[god]]",
                'id = "ignis"',
                'role = "god"',
                'token_env = "C05_CLI_IGNIS"',
                'persona = "chaotic_trickster"',
                "[[god]]",
                'id = "chronicler"',
                'role = "narrator"',
                'token_env = "C05_CLI_NARR"',
                'persona = "narrator"',
                "[[god]]",
                'id = "watcher"',
                'role = "observer"',
                'token_env = "C05_CLI_OBS"',
                'persona = "observer"',
                "[[god]]",
                'id = "dormant"',
                'role = "god"',
                'token_env = "C05_CLI_DORMANT"',
                'persona = "chaotic_trickster"',
            ]
        ),
        encoding="utf-8",
    )
    write_test_importance(cfg_dir)
    return cfg_dir


def test_cli_journal_show_with_limit_tag_and_not_found(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "repo"
    cfg_dir = _write_temp_config(repo)
    store = JournalStore(repo / "data")
    base = datetime(2026, 12, 1, 0, 0, 0, tzinfo=UTC)
    for idx in range(3):
        store.append(
            "ignis",
            JournalEntry(
                wall_time=base + timedelta(seconds=idx),
                episode_id="20261201-000000-ep1",
                year=10 + idx,
                text=f"Note {idx}",
                tags=["war"] if idx != 1 else ["peace"],
            ),
        )

    code = cli.main(
        [
            "journal",
            "show",
            "ignis",
            "--limit",
            "1",
            "--tag",
            "war",
            "--config-dir",
            str(cfg_dir),
        ]
    )
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["god_id"] == "ignis"
    assert payload["total"] == 2
    assert payload["has_more"] is True
    assert [e["text"] for e in payload["entries"]] == ["Note 2"]

    missing_code = cli.main(["journal", "show", "missing_god", "--config-dir", str(cfg_dir)])
    assert missing_code == 1
    assert "NOT_FOUND" in capsys.readouterr().err


def test_cli_journal_summarize_all_and_single_god_and_not_found(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("C05_CLI_IGNIS", "tok-cli-ignis")
    monkeypatch.setenv("C05_CLI_NARR", "tok-cli-narr")
    monkeypatch.setenv("C05_CLI_OBS", "tok-cli-obs")
    monkeypatch.delenv("C05_CLI_DORMANT", raising=False)

    repo = tmp_path / "repo"
    cfg_dir = _write_temp_config(repo)
    ep = make_episode(repo / "episodes", "cli-ep", datetime(2026, 12, 4, 9, 0, 0, tzinfo=UTC))
    ev = make_event(1, "king_new", "King crowned", year=12, importance=60, caused_by="ignis")
    (ep.path / "events.jsonl").write_text(ev.model_dump_json() + "\n", encoding="utf-8")

    # Without --god: summarizes enabled god, narrator, director roles (skips observer and disabled).
    code = cli.main(["journal", "summarize", ep.record.episode_id, "--config-dir", str(cfg_dir)])
    assert code == 0
    out = capsys.readouterr().out
    assert "ignis:" in out
    assert "chronicler:" in out
    assert "watcher:" not in out
    assert "dormant:" not in out

    store = JournalStore(repo / "data")
    assert "Y12: King crowned" in store.summary_text("ignis")
    assert "- A quiet age." in store.summary_text("chronicler")
    assert store.summary_text("watcher") == ""
    assert store.summary_text("dormant") == ""

    # With --god and episode folder path: summarizes only that god.
    code_one = cli.main(
        ["journal", "summarize", str(ep.path), "--god", "ignis", "--config-dir", str(cfg_dir)]
    )
    assert code_one == 0
    assert "ignis:" in capsys.readouterr().out

    # Missing episode returns 1 with NOT_FOUND.
    missing_code = cli.main(
        ["journal", "summarize", "20261204-000000-nope", "--config-dir", str(cfg_dir)]
    )
    assert missing_code == 1
    assert "NOT_FOUND" in capsys.readouterr().err
