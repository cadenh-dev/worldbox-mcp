"""CLI tests for `aigod wiki snapshot` and `aigod wiki build` (`l03-wiki-export`)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from wiki_support import load_stats_builder, make_episode, make_event, seed_data_dir

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.cli import main
from aigod.lore.wiki.build import _lock_target, _write_dir_atomic, build_wiki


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
    assert (wiki_dir / ".aigod-wiki").is_file()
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


@pytest.mark.parametrize("folder", ["unrelated", "episode", "episodes", "data", "cwd"])
def test_cli_build_refuses_unsafe_output(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    folder: str,
) -> None:
    cfg_dir = _write_hub_config(tmp_path, stats_db=tmp_path / "missing.s3db")
    ep = make_episode(tmp_path)
    episode_json = ep.path / "episode.json"
    episode_bytes = episode_json.read_bytes()
    targets = {
        "unrelated": tmp_path / "unrelated",
        "episode": ep.path,
        "episodes": ep.path.parent,
        "data": tmp_path / "data",
        "cwd": tmp_path / "here",
    }
    target = targets[folder]
    target.mkdir(exist_ok=True)
    keep = target / "keep.txt"
    keep.write_text("keep this", encoding="utf-8")
    if folder != "unrelated":
        # Even a marker may not authorize replacing any protected folder.
        (target / ".aigod-wiki").touch()
    if folder == "cwd":
        monkeypatch.chdir(target)

    rc = main(
        [
            "wiki",
            "build",
            ep.record.episode_id,
            "--out",
            "." if folder == "cwd" else str(target),
            "--config-dir",
            str(cfg_dir),
        ]
    )

    assert rc == 1
    assert "refusing to replace non-wiki folder" in capsys.readouterr().err
    assert keep.read_text(encoding="utf-8") == "keep this"
    assert episode_json.read_bytes() == episode_bytes


def test_rebuild_cleans_only_its_stale_siblings(tmp_path: Path) -> None:
    ep = make_episode(tmp_path)
    target = tmp_path / "wiki"
    target.mkdir()
    build_wiki(ep, target)
    stale_tmp = tmp_path / ".wiki.abcd1234.tmp"
    stale_backup = tmp_path / ".wiki.1234.old"
    unrelated = tmp_path / ".wiki.personal.old"
    unrelated_tmp = tmp_path / ".wiki.personal-notes.tmp"
    other_wiki = tmp_path / ".other.abcd1234.tmp"
    protected = tmp_path / ".wiki.protected.old"
    unmarked_tmp = tmp_path / ".wiki.zzzzzzzz.tmp"  # generated-looking name, not ours
    sibling_tmp = tmp_path / ".wiki.v2.abcd1234.tmp"  # staging of the target `wiki.v2`
    sibling_old = tmp_path / ".wiki.v2.99.old"  # backup of the target `wiki.v2`
    stale_empty = tmp_path / ".wiki.efgh5678.tmp"
    kept = (unrelated, unrelated_tmp, other_wiki, protected, unmarked_tmp, sibling_tmp, sibling_old)
    for directory in (stale_tmp, stale_backup, *kept):
        directory.mkdir()
        (directory / "keep.txt").touch()
    stale_empty.mkdir()
    for directory in (stale_tmp, stale_backup, other_wiki, protected, sibling_tmp, sibling_old):
        (directory / ".aigod-wiki").touch()

    build_wiki(ep, target, data_dir=protected)

    assert not stale_tmp.exists()
    assert not stale_backup.exists()
    assert not stale_empty.exists()
    assert (target / "index.html").is_file()
    for directory in kept:
        assert (directory / "keep.txt").is_file()


def test_a_stale_folder_that_cannot_be_removed_does_not_block_the_build(tmp_path: Path) -> None:
    ep = make_episode(tmp_path)
    target = tmp_path / "wiki"
    stale = tmp_path / ".wiki.abcd1234.tmp"
    stale.mkdir()
    (stale / ".aigod-wiki").touch()
    # On Windows an open handle makes rmtree fail (WinError 32); elsewhere it just succeeds.
    with (stale / "held.txt").open("w", encoding="utf-8"):
        build_wiki(ep, target)
    assert (target / "index.html").is_file()


def test_rebuild_cannot_sweep_an_active_build(tmp_path: Path) -> None:
    target = tmp_path / "wiki"
    staging = tmp_path / ".wiki.abcd1234.tmp"
    staging.mkdir()
    with _lock_target(target):
        with pytest.raises(HubError, match="wiki build already in progress"):
            _write_dir_atomic(target, {"index.html": "second build"})
        assert staging.is_dir()

    _write_dir_atomic(target, {"index.html": "retry"})
    assert not staging.exists()
    assert (target / "index.html").read_text(encoding="utf-8") == "retry"


@pytest.mark.parametrize("name", ["../escaped.html", r"..\escaped.html", "x..y.html", "sub/a.html"])
def test_atomic_write_rejects_unsafe_page_paths(tmp_path: Path, name: str) -> None:
    target = tmp_path / "wiki"
    _write_dir_atomic(target, {"index.html": "previous build"})

    with pytest.raises(HubError, match="invalid wiki page path") as err:
        _write_dir_atomic(target, {name: "bad path"})

    assert err.value.code == HubErrorCode.BAD_ARGS
    assert (target / "index.html").read_text(encoding="utf-8") == "previous build"
    assert not (tmp_path / "escaped.html").exists()


def test_cli_build_reports_unexpected_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg_dir = _write_hub_config(tmp_path, stats_db=tmp_path / "missing.s3db")
    ep = make_episode(tmp_path)

    def broken_build(*args: Any, **kwargs: Any) -> None:
        raise ValueError("simulated render failure")

    monkeypatch.setattr("aigod.core.commands.wiki.build_wiki", broken_build)
    rc = main(["wiki", "build", ep.record.episode_id, "--config-dir", str(cfg_dir)])

    assert rc == 1
    assert (
        capsys.readouterr().err.strip() == "INTERNAL: wiki build failed: simulated render failure"
    )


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
