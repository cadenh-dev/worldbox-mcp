"""CLI tests for `aigod wiki snapshot` and `aigod wiki build` (`l03-wiki-export`)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from wiki_support import load_stats_builder, make_episode, make_event, seed_data_dir

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.cli import main


def _write_hub_config(tmp_path: Path, *, stats_db: Path) -> Path:
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    episodes_dir = tmp_path / "episodes"
    data_dir = tmp_path / "data"
    (cfg_dir / "hub.toml").write_text(
        "\n".join(
            [
                "[hub]",
                'host = "127.0.0.1"',
                "port = 8730",
                f'episodes_dir = "{episodes_dir.as_posix()}"',
                f'data_dir = "{data_dir.as_posix()}"',
                "",
                "[bridge]",
                'url = "http://127.0.0.1:8723"',
                'token_env = "WORLDBOX_MCP_TOKEN"',
                "",
                "[game]",
                'dir = "auto"',
                f'stats_db = "{stats_db.as_posix()}"',
                "",
                "[events]",
                "poll_interval_s = 1.0",
                "",
                "[snapshots]",
                "every_years = 25",
                "keep = 12",
                "pre_destructive = true",
                "",
                "[obs]",
                "enabled = false",
                'url = "ws://127.0.0.1:4455"',
                'password_env = "OBS_PASSWORD"',
                "",
                "[obs.scenes]",
                'main = "Main"',
                "",
                "[tts]",
                'engine = "kokoro"',
                'device = "auto"',
                "live_playback = false",
                "",
                "[images]",
                'backend = "local_file"',
                'model = ""',
                "",
            ]
        ),
        encoding="utf-8",
    )
    return cfg_dir


async def test_cli_build_dry_run_writes_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db_path = load_stats_builder().build_fixture_db(tmp_path / "stats.s3db", years=5)
    cfg_dir = _write_hub_config(tmp_path, stats_db=db_path)
    await seed_data_dir(tmp_path / "data")
    ep = make_episode(
        tmp_path,
        events=[
            make_event(
                1,
                "kingdom_new",
                year=1,
                importance=55,
                kingdom_ids=[1],
                params={"special1": "Alpha"},
            )
        ],
    )

    rc = main(
        [
            "wiki",
            "build",
            ep.record.episode_id,
            "--dry-run",
            "--config-dir",
            str(cfg_dir),
        ]
    )
    captured = capsys.readouterr()
    assert rc == 0
    assert "index.html" in captured.out
    assert "wiki.css" in captured.out
    assert "kingdom-1.html" in captured.out
    assert "pages ->" in captured.out
    assert not (ep.path / "exports" / "wiki").exists()


async def test_cli_build_creates_wiki_and_rebuilds_atomically(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = load_stats_builder().build_fixture_db(tmp_path / "stats.s3db", years=5)
    cfg_dir = _write_hub_config(tmp_path, stats_db=db_path)
    await seed_data_dir(tmp_path / "data")
    ep = make_episode(
        tmp_path,
        events=[
            make_event(
                1,
                "kingdom_new",
                year=1,
                importance=55,
                kingdom_ids=[1],
                params={"special1": "Alpha"},
            )
        ],
    )

    rc = main(["wiki", "build", ep.record.episode_id, "--config-dir", str(cfg_dir)])
    capsys.readouterr()
    assert rc == 0

    wiki_dir = ep.path / "exports" / "wiki"
    assert (wiki_dir / "index.html").is_file()
    assert (wiki_dir / "wiki.css").is_file()
    assert (wiki_dir / "timeline.html").is_file()
    assert (wiki_dir / "kingdom-1.html").is_file()
    assert (wiki_dir / "god-ignis.html").is_file()
    assert (wiki_dir / "book-7.html").is_file()

    # Drop a stale file in wiki_dir; rebuild replaces the folder atomically so it disappears.
    stale = wiki_dir / "stale-old-page.html"
    stale.write_text("stale", encoding="utf-8")
    rc2 = main(["wiki", "build", ep.record.episode_id, "--config-dir", str(cfg_dir)])
    capsys.readouterr()
    assert rc2 == 0
    assert not stale.exists()
    assert (wiki_dir / "index.html").is_file()

    # Also verify `--out DIR` writes to a custom directory.
    custom_out = tmp_path / "custom-wiki"
    rc_out = main(
        [
            "wiki",
            "build",
            ep.record.episode_id,
            "--out",
            str(custom_out),
            "--config-dir",
            str(cfg_dir),
        ]
    )
    capsys.readouterr()
    assert rc_out == 0
    assert (custom_out / "index.html").is_file()

    # If a subsequent build fails mid-swap, the existing folder stays intact.
    def failing_replace(src: Path, dst: Path) -> None:
        if dst == wiki_dir and ".tmp" in src.name:
            raise OSError("simulated swap error")
        import os

        os.replace(src, dst)

    monkeypatch.setattr("aigod.lore.wiki.build._rename_with_retry", failing_replace)
    rc3 = main(["wiki", "build", ep.record.episode_id, "--config-dir", str(cfg_dir)])
    err = capsys.readouterr().err
    assert rc3 == 1
    assert "simulated swap error" in err
    assert (wiki_dir / "index.html").is_file()


def test_cli_unknown_episode_exits_1(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    cfg_dir = _write_hub_config(tmp_path, stats_db=tmp_path / "missing.s3db")
    (tmp_path / "episodes").mkdir(parents=True, exist_ok=True)

    rc_build = main(["wiki", "build", "does-not-exist", "--config-dir", str(cfg_dir)])
    err_build = capsys.readouterr().err
    assert rc_build == 1
    assert "episode not found" in err_build

    rc_snap = main(["wiki", "snapshot", "does-not-exist", "--config-dir", str(cfg_dir)])
    err_snap = capsys.readouterr().err
    assert rc_snap == 1
    assert "episode not found" in err_snap


def test_cli_snapshot_writes_world_final_and_handles_bridge_down(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg_dir = _write_hub_config(tmp_path, stats_db=tmp_path / "missing.s3db")
    ep = make_episode(tmp_path)

    class _FakeCliBridge:
        fail_down = False

        def __init__(self, _config: Any) -> None:
            pass

        async def __aenter__(self) -> _FakeCliBridge:
            return self

        async def __aexit__(self, *_exc: object) -> None:
            return None

        async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
            if self.fail_down:
                raise HubError(HubErrorCode.BRIDGE_UNAVAILABLE, "bridge is down")
            if name == "aigod_world_time":
                return {"year": 55, "game_time": 100.0, "age_id": "age_hope", "paused": False}
            if name == "aigod_meta_list":
                if args["type"] == "kingdom":
                    return {
                        "items": [
                            {
                                "type": "kingdom",
                                "id": 1,
                                "name": "Alpha",
                                "population": 120,
                                "created_year": 1,
                                "color_hex": "#2563EB",
                            }
                        ],
                        "has_more": False,
                    }
                return {"items": [], "has_more": False}
            raise AssertionError(name)

    monkeypatch.setattr("aigod.core.commands.wiki.HubBridgeClient", _FakeCliBridge)

    rc = main(["wiki", "snapshot", ep.record.episode_id, "--config-dir", str(cfg_dir)])
    out = capsys.readouterr().out
    assert rc == 0
    assert "world_final.json" in out
    snap = json.loads((ep.path / "world_final.json").read_text(encoding="utf-8"))
    assert snap["year"] == 55
    assert len(snap["metas"]["kingdom"]) == 1

    _FakeCliBridge.fail_down = True
    rc_err = main(["wiki", "snapshot", ep.record.episode_id, "--config-dir", str(cfg_dir)])
    err = capsys.readouterr().err
    assert rc_err == 1
    assert "bridge is down" in err
