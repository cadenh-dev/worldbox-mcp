"""End-to-end CLI tests for `aigod thumbnail` with the fake bridge."""

from __future__ import annotations

import io
import os
import threading
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fakes.client import FakeBridgeClient
from fakes.fake_bridge import make_app
from fakes.fake_world import FakeWorld
from PIL import Image

from aigod.contracts.common import Emotion, Role
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.logs import ActionRecord, Via
from aigod.contracts.studio import CharacterSheet, CreatedWith, Highlight, Voice
from aigod.core import cli
from aigod.core.commands import thumbnail as thumbnail_cmd
from aigod.core.episode import Episode
from aigod.core.testing import write_test_importance
from aigod.highlights.store import write_highlights
from aigod.studio.characters.store import CharacterStore
from aigod.studio.thumbnails import capture
from aigod.studio.thumbnails.compose import THUMBNAIL_HEIGHT, THUMBNAIL_WIDTH


def _write_test_configs(repo: Path) -> Path:
    config_dir = repo / "config"
    config_dir.mkdir(parents=True, exist_ok=True)
    episodes_dir = (repo / "episodes").as_posix()
    data_dir = (repo / "data").as_posix()
    game_dir = (repo / "game").as_posix()
    stats_db = (repo / "stats.s3db").as_posix()
    (config_dir / "hub.toml").write_text(
        f"""
[hub]
host = "127.0.0.1"
port = 8730
episodes_dir = "{episodes_dir}"
data_dir = "{data_dir}"

[bridge]
url = "http://127.0.0.1:8723"
token_env = "WORLDBOX_MCP_TOKEN"

[game]
dir = "{game_dir}"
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
backend = "solid_color"
""".lstrip(),
        encoding="utf-8",
    )
    (config_dir / "gods.toml").write_text(
        """
[[god]]
id = "ignis"
role = "god"
token_env = "AIGOD_H01_TEST_GOD"
patron_kingdom = "auto"
persona = "chaotic_trickster"
mana = { start = 100, max = 300, regen_per_year = 10 }
""".lstrip(),
        encoding="utf-8",
    )
    write_test_importance(config_dir)
    return config_dir


def _make_portrait_png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGBA", (128, 128), (220, 90, 40, 255)).save(buf, format="PNG")
    return buf.getvalue()


def test_cli_thumbnail_writes_thumbnail_and_atlas(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo = tmp_path / "repo"
    config_dir = _write_test_configs(repo)
    episode = Episode.create(repo / "episodes", "ep-one")

    write_highlights(
        episode.path,
        [
            Highlight(
                highlight_id="hl-1",
                score=90.0,
                title="Siege of Suncrest",
                start_year=10,
                end_year=12,
                x=20,
                y=24,
                event_seqs=[1],
                gods=["ignis"],
            )
        ],
    )
    (episode.path / "decisions.jsonl").write_text(
        ActionRecord(
            seq=1,
            god_id="ignis",
            role=Role.god,
            tool="smite",
            args={},
            ok=True,
            cost=5,
            mana_after=95,
            year=10,
            wall_time=datetime(2026, 1, 1, tzinfo=UTC),
            latency_ms=10,
            via=Via.mcp,
        ).model_dump_json()
        + "\n",
        encoding="utf-8",
    )

    store = CharacterStore(repo / "data")
    portrait = store.god_dir("ignis") / "portraits" / "neutral.png"
    portrait.parent.mkdir(parents=True, exist_ok=True)
    portrait.write_bytes(_make_portrait_png())
    store.save(
        CharacterSheet(
            god_id="ignis",
            name="Ignis",
            title="Architect of Ash",
            domain="fire",
            personality="bold",
            appearance_prompt="ember deity",
            color_hex="#E8572A",
            voice=Voice(engine="kokoro", voice_id="am_adam", speed=1.0, pitch=0.0),
            catchphrases=["From ash, order."],
            portraits={Emotion.neutral: "portraits/neutral.png"},
            created_with=CreatedWith(image_backend="solid_color", model="pending", seed=1),
            version=1,
        )
    )

    world = FakeWorld(width=64, height=64)
    fake_client = FakeBridgeClient(make_app(world))
    monkeypatch.setattr(capture, "SETTLE_S", 0.0)
    monkeypatch.setattr("aigod.bridge.client.HubBridgeClient", lambda _cfg: fake_client)

    code = cli.main(
        [
            "thumbnail",
            episode.record.episode_id,
            "--title",
            "Custom War Title",
            "--config-dir",
            str(config_dir),
        ]
    )
    assert code == 0
    out = capsys.readouterr().out
    thumb_path = episode.path / "images" / "thumbnail.png"
    atlas_path = episode.path / "images" / "atlas.png"
    assert str(thumb_path) in out
    assert str(atlas_path) in out
    assert thumb_path.is_file()
    assert atlas_path.is_file()

    with Image.open(thumb_path) as img:
        assert img.format == "PNG"
        assert img.size == (THUMBNAIL_WIDTH, THUMBNAIL_HEIGHT)
    with Image.open(atlas_path) as img:
        assert img.format == "PNG"


def test_cli_thumbnail_no_atlas_and_error_exit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo = tmp_path / "repo"
    config_dir = _write_test_configs(repo)
    episode = Episode.create(repo / "episodes", "ep-two")
    write_highlights(
        episode.path,
        [
            Highlight(
                highlight_id="hl-1",
                score=90.0,
                title="Battle",
                start_year=1,
                end_year=1,
                x=15,
                y=15,
                event_seqs=[1],
                gods=[],
            )
        ],
    )

    world = FakeWorld(width=64, height=64)
    fake_client = FakeBridgeClient(make_app(world))
    monkeypatch.setattr(capture, "SETTLE_S", 0.0)
    monkeypatch.setattr("aigod.bridge.client.HubBridgeClient", lambda _cfg: fake_client)

    code = cli.main(
        [
            "thumbnail",
            episode.record.episode_id,
            "--no-atlas",
            "--config-dir",
            str(config_dir),
        ]
    )
    assert code == 0
    assert (episode.path / "images" / "thumbnail.png").is_file()
    assert not (episode.path / "images" / "atlas.png").exists()

    # Missing episode returns exit 1 with NOT_FOUND on stderr.
    err_code = cli.main(["thumbnail", "does-not-exist", "--config-dir", str(config_dir)])
    assert err_code == 1
    assert "NOT_FOUND" in capsys.readouterr().err


@pytest.mark.asyncio
async def test_capture_and_compose_runs_compose_off_event_loop_thread(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = FakeWorld(width=64, height=64)
    fake_client = FakeBridgeClient(make_app(world))
    monkeypatch.setattr(capture, "SETTLE_S", 0.0)

    loop_thread = threading.get_ident()
    compose_threads: list[int] = []

    def _fake_compose(shot: bytes, gods, title: str) -> bytes:
        compose_threads.append(threading.get_ident())
        return b"\x89PNG\r\n\x1a\nfake"

    monkeypatch.setattr("aigod.studio.thumbnails.compose.compose_thumbnail", _fake_compose)

    thumb_bytes, atlas_bytes = await thumbnail_cmd._capture_and_compose(
        fake_client,
        x=10.0,
        y=20.0,
        gods=[],
        title="Test",
        include_atlas=False,
    )
    assert thumb_bytes == b"\x89PNG\r\n\x1a\nfake"
    assert atlas_bytes is None
    assert len(compose_threads) == 1
    assert compose_threads[0] != loop_thread


def test_write_atomic_unlinks_tmp_on_replace_and_write_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = tmp_path / "images" / "thumbnail.png"
    tmp_file = target.parent / f".{target.name}.tmp"

    def _fail_replace(src: Path, dst: Path) -> None:
        raise PermissionError("locked")

    monkeypatch.setattr(os, "replace", _fail_replace)
    with pytest.raises(HubError) as exc_info:
        thumbnail_cmd._write_atomic(target, b"png-bytes")
    assert exc_info.value.code == HubErrorCode.INTERNAL
    assert not tmp_file.exists()

    def _fail_write(self: Path, data: bytes) -> int:
        self.touch()
        raise OSError("disk full")

    monkeypatch.setattr(Path, "write_bytes", _fail_write)
    with pytest.raises(OSError, match="disk full"):
        thumbnail_cmd._write_atomic(target, b"png-bytes")
    assert not tmp_file.exists()


def test_cli_thumbnail_rejects_highlight_missing_coordinates(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo = tmp_path / "repo"
    config_dir = _write_test_configs(repo)
    episode = Episode.create(repo / "episodes", "ep-missing-coords")

    monkeypatch.setattr(
        "aigod.studio.thumbnails.content.choose_best_highlight",
        lambda _path: Highlight(
            highlight_id="hl-bad",
            score=10.0,
            title="No Place",
            start_year=1,
            end_year=1,
            x=None,
            y=None,
            event_seqs=[1],
            gods=[],
        ),
    )

    code = cli.main(["thumbnail", episode.record.episode_id, "--config-dir", str(config_dir)])
    assert code == 1
    assert "INTERNAL" in capsys.readouterr().err
