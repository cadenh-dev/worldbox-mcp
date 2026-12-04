"""Tests for `aigod portraits <god_id> [--force]` CLI command."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from images_support import make_png_bytes, make_sheet, write_hub_toml

from aigod.contracts.common import Emotion
from aigod.core import cli
from aigod.core.episode import Episode
from aigod.studio.characters.store import CharacterStore
from aigod.studio.images import PORTRAIT_EMOTIONS


def test_cli_portraits_generates_caches_and_reads_config_dir(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "repo"
    config_dir = repo / "config"
    write_hub_toml(config_dir, backend="solid_color")
    store = CharacterStore(repo / "data")
    store.save(make_sheet("ignis"))

    exit_code = cli.main(["portraits", "ignis", "--config-dir", str(config_dir)])
    assert exit_code == 0
    out = capsys.readouterr().out
    for emotion in PORTRAIT_EMOTIONS:
        assert f"{emotion.value}:" in out
        assert (store.god_dir("ignis") / "portraits" / f"{emotion.value}.png").is_file()

    saved = store.get("ignis")
    assert saved is not None
    assert saved.version == 2
    assert saved.created_with.image_backend == "solid_color"

    # Second CLI run is a no-op (version stays 2).
    assert cli.main(["portraits", "ignis", "--config-dir", str(config_dir)]) == 0
    assert store.get("ignis").version == 2


def test_cli_portraits_missing_god_returns_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "repo"
    config_dir = repo / "config"
    write_hub_toml(config_dir, backend="solid_color")

    exit_code = cli.main(["portraits", "ignis", "--config-dir", str(config_dir)])
    assert exit_code == 1
    assert "NOT_FOUND" in capsys.readouterr().err


def test_cli_portraits_blocks_during_active_episode_unless_force(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "repo"
    config_dir = repo / "config"
    write_hub_toml(config_dir, backend="solid_color")
    store = CharacterStore(repo / "data")
    store.save(make_sheet("ignis"))

    active = Episode.create(repo / "episodes", "live")
    assert active.record.ended_wall is None

    # Without --force: refused with GAME_REJECTED, no portraits created.
    exit_code = cli.main(["portraits", "ignis", "--config-dir", str(config_dir)])
    assert exit_code == 1
    assert "GAME_REJECTED" in capsys.readouterr().err
    assert not (store.god_dir("ignis") / "portraits").exists()

    # With --force: succeeds even while the episode is active.
    forced_code = cli.main(["portraits", "ignis", "--force", "--config-dir", str(config_dir)])
    assert forced_code == 0
    assert (store.god_dir("ignis") / "portraits" / "neutral.png").is_file()
    assert store.get("ignis").version == 2


def test_cli_portraits_allows_after_episode_ended_and_with_local_file(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    config_dir = repo / "config"
    write_hub_toml(config_dir, backend="local_file")

    store = CharacterStore(repo / "data")
    store.save(make_sheet("mira"))
    src_dir = store.god_dir("mira") / "portraits_src"
    src_dir.mkdir(parents=True)
    for emotion in Emotion:
        (src_dir / f"{emotion.value}.png").write_bytes(make_png_bytes(256, 256))

    ep = Episode.create(repo / "episodes", "finished")
    ep.record.ended_wall = datetime(2026, 12, 4, 15, 0, 0, tzinfo=UTC)
    ep.save()

    exit_code = cli.main(["portraits", "mira", "--config-dir", str(config_dir)])
    assert exit_code == 0
    saved = store.get("mira")
    assert saved is not None
    assert saved.created_with.image_backend == "local_file"
    assert (store.god_dir("mira") / "portraits" / "shocked.png").is_file()


def test_cli_portraits_explicit_dir_and_backend_overrides(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    episodes_dir = tmp_path / "episodes"
    store = CharacterStore(data_dir)
    store.save(make_sheet("ignis"))

    exit_code = cli.main(
        [
            "portraits",
            "ignis",
            "--data-dir",
            str(data_dir),
            "--episodes-dir",
            str(episodes_dir),
            "--backend",
            "solid_color",
        ]
    )
    assert exit_code == 0
    saved = store.get("ignis")
    assert saved is not None
    assert saved.created_with.image_backend == "solid_color"
    assert (store.god_dir("ignis") / "portraits" / "neutral.png").is_file()


def test_cli_portraits_seed_flag_records_the_seed(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    config_dir = repo / "config"
    write_hub_toml(config_dir, backend="solid_color")
    store = CharacterStore(repo / "data")
    store.save(make_sheet("ignis"))

    exit_code = cli.main(["portraits", "ignis", "--seed", "4242", "--config-dir", str(config_dir)])
    assert exit_code == 0
    saved = store.get("ignis")
    assert saved is not None
    assert saved.created_with.seed == 4242

    # --force without --seed draws a fresh seed and records it.
    forced_code = cli.main(["portraits", "ignis", "--force", "--config-dir", str(config_dir)])
    assert forced_code == 0
    forced = store.get("ignis")
    assert forced is not None
    assert isinstance(forced.created_with.seed, int)
    assert forced.created_with.seed != 4242


def test_cli_portraits_force_passes_with_a_corrupt_episode_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "repo"
    config_dir = repo / "config"
    write_hub_toml(config_dir, backend="solid_color")
    store = CharacterStore(repo / "data")
    store.save(make_sheet("ignis"))

    broken = Episode.create(repo / "episodes", "broken")
    (broken.path / "episode.json").write_text("{not json", encoding="utf-8")
    capsys.readouterr()

    # An unreadable episode is skipped, so the guard does not raise and --force works.
    exit_code = cli.main(["portraits", "ignis", "--force", "--config-dir", str(config_dir)])
    assert exit_code == 0
    assert "ERROR" not in capsys.readouterr().err
    saved = store.get("ignis")
    assert saved is not None
    assert saved.version == 2


def test_cli_portraits_reports_an_os_error_as_internal(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    config_dir = repo / "config"
    write_hub_toml(config_dir, backend="solid_color")

    def _denied(self: CharacterStore, god_id: str) -> None:
        raise OSError(13, "Permission denied")

    monkeypatch.setattr(CharacterStore, "get", _denied)

    exit_code = cli.main(["portraits", "ignis", "--config-dir", str(config_dir)])
    assert exit_code == 1
    err = capsys.readouterr().err
    assert "INTERNAL" in err
    assert "Permission denied" in err
