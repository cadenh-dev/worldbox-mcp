"""`aigod highlights <episode_id>` writes `exports/highlights.json`."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest
from highlights_support import make_event, write_events

from aigod.core import cli
from aigod.core.episode import Episode
from aigod.core.testing import make_test_config_dir
from aigod.highlights.build import build_highlights
from aigod.highlights.store import highlights_payload

WALL = datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)

HUB_TOML = """\
[hub]
host = "127.0.0.1"
port = 8730
episodes_dir = "{episodes}"
data_dir = "{data}"
[bridge]
url = "http://127.0.0.1:8723"
token_env = "WORLDBOX_MCP_TOKEN"
[game]
dir = "{game}"
stats_db = "{stats_db}"
[events]
poll_interval_s = 1.0
[snapshots]
every_years = 25
keep = 12
pre_destructive = true
[obs]
enabled = false
url = "ws://127.0.0.1:4455"
password_env = "OBS_PASSWORD"
[tts]
engine = "kokoro"
live_playback = false
[images]
backend = "local_file"
"""


def _config(tmp_path: Path, *, stats_db: Path) -> Path:
    """A config folder whose `hub.toml` points every path inside `tmp_path`."""
    config_dir = make_test_config_dir(tmp_path)
    (config_dir / "hub.toml").write_text(
        HUB_TOML.format(
            episodes=(tmp_path / "episodes").as_posix(),
            data=(tmp_path / "data").as_posix(),
            game=(tmp_path / "game").as_posix(),
            stats_db=stats_db.as_posix(),
        ),
        encoding="utf-8",
    )
    return config_dir


def _episode(tmp_path: Path) -> Episode:
    return Episode.create(tmp_path / "episodes", "demo", now=WALL)


def _stats_db(path: Path, populations: list[tuple[int, int]]) -> Path:
    """A tiny stats database with the real `KingdomYearly1` columns used here."""
    connection = sqlite3.connect(path)
    try:
        connection.execute(
            "CREATE TABLE KingdomYearly1 (id INTEGER, timestamp INTEGER, population INTEGER)"
        )
        connection.executemany(
            "INSERT INTO KingdomYearly1 VALUES (?, ?, ?)",
            [(7, (year - 1) * 60, population) for year, population in populations],
        )
        connection.commit()
    finally:
        connection.close()
    return path


def test_cli_writes_the_export(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    config_dir = _config(tmp_path, stats_db=tmp_path / "missing.s3db")
    episode = _episode(tmp_path)
    events = [
        make_event(1, year=100, importance=90, rec_time=50.0, text="Fall"),
        make_event(2, year=200, importance=20, text="Calm"),
    ]
    write_events(episode, events)

    exit_code = cli.main(["highlights", episode.record.episode_id, "--config-dir", str(config_dir)])

    assert exit_code == 0
    target = episode.path / "exports" / "highlights.json"
    assert target.read_text(encoding="utf-8") == highlights_payload(build_highlights(events))
    out = capsys.readouterr().out
    assert str(target) in out
    assert "2 highlights" in out


def test_cli_accepts_an_episode_folder(tmp_path: Path) -> None:
    config_dir = _config(tmp_path, stats_db=tmp_path / "missing.s3db")
    episode = _episode(tmp_path)
    write_events(episode, [make_event(1, importance=60, text="One moment")])

    exit_code = cli.main(["highlights", str(episode.path), "--config-dir", str(config_dir)])

    assert exit_code == 0
    payload = (episode.path / "exports" / "highlights.json").read_text(encoding="utf-8")
    assert json.loads(payload)[0]["title"] == "One moment"


def test_cli_uses_the_stats_database_for_the_shock_bonus(tmp_path: Path) -> None:
    stats_db = _stats_db(
        tmp_path / "stats.s3db",
        [(100, 1000), (101, 700), (102, 600), (103, 500)],
    )
    config_dir = _config(tmp_path, stats_db=stats_db)
    episode = _episode(tmp_path)
    write_events(
        episode,
        [
            make_event(1, year=100, importance=25, kingdom_ids=[7]),
            make_event(2, year=103, importance=25, kingdom_ids=[7]),
        ],
    )

    exit_code = cli.main(["highlights", episode.record.episode_id, "--config-dir", str(config_dir)])

    assert exit_code == 0
    (highlight,) = json.loads(
        (episode.path / "exports" / "highlights.json").read_text(encoding="utf-8")
    )
    assert highlight["score"] == 70.0
    assert highlight["event_seqs"] == [1, 2]


def test_cli_missing_episode_returns_1(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    config_dir = _config(tmp_path, stats_db=tmp_path / "missing.s3db")
    exit_code = cli.main(["highlights", "nope", "--config-dir", str(config_dir)])
    assert exit_code == 1
    assert "NOT_FOUND" in capsys.readouterr().err


def test_cli_reports_invalid_event_log(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    config_dir = _config(tmp_path, stats_db=tmp_path / "missing.s3db")
    episode = _episode(tmp_path)
    (episode.path / "events.jsonl").write_text(
        "invalid\n" + make_event(2).model_dump_json(), encoding="utf-8"
    )
    assert cli.main(["highlights", str(episode.path), "--config-dir", str(config_dir)]) == 1
    err = capsys.readouterr().err
    assert "INTERNAL" in err and "invalid events.jsonl" in err
    assert "Traceback" not in err
