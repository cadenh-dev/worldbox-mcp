"""End to end through the hub: the hook, the roles, and branching.

The other snapshot tests call the pieces directly; these go through the real
`build_app` composition root and `ToolPipeline`, so they also prove the service
is wired into `pre_action_hooks` and that the tools honour CONTRACTS.md 8.2.
"""

from __future__ import annotations

from inspect import signature
from pathlib import Path

import pytest
from fakes.client import FakeBridgeClient
from fakes.fake_world import FakeWorld
from snapshots_support import WALL, RecordingBridge, write_balance

from aigod.contracts.config import HubConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.studio import SnapshotReason
from aigod.core.app import build_app
from aigod.core.episode import Episode
from aigod.core.testing import FixedClock, make_test_config_dir
from aigod.gods.registry import DASHBOARD_TOKEN_ENV
from aigod.snapshots.store import read_snapshots

GOD_TOKEN = "h11-test-god"
DASHBOARD_TOKEN = "h11-test-dashboard"

GODS_TOML = """
[[god]]
id = "ignis"
role = "god"
token_env = "H11_GOD_TOKEN"
persona = "gardener"
patron_kingdom = 1
mana = { start = 300, max = 300, regen_per_year = 10 }

[[god]]
id = "cam"
role = "director"
token_env = "H11_DIRECTOR_TOKEN"
persona = "observer"
"""


@pytest.fixture
def hub_app(tmp_path: Path, monkeypatch, bridge: FakeBridgeClient, config_dir: Path):
    """A built hub whose services read a test config folder with a balance file."""
    cfg_dir = make_test_config_dir(tmp_path)
    (cfg_dir / "gods.toml").write_text(GODS_TOML, encoding="utf-8")
    write_balance(cfg_dir, config_dir / "balance.toml")
    monkeypatch.setenv("AIGOD_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("H11_GOD_TOKEN", GOD_TOKEN)
    monkeypatch.setenv("H11_DIRECTOR_TOKEN", "h11-test-director")
    monkeypatch.setenv(DASHBOARD_TOKEN_ENV, DASHBOARD_TOKEN)
    monkeypatch.setenv("H11_BRIDGE_TOKEN", "h11-test-bridge")
    config = HubConfig.model_validate(
        {
            "hub": {
                "host": "127.0.0.1",
                "port": 8730,
                "episodes_dir": str(tmp_path / "episodes"),
                "data_dir": str(tmp_path / "data"),
            },
            "bridge": {"url": "http://127.0.0.1:8723", "token_env": "H11_BRIDGE_TOKEN"},
            "game": {"dir": str(tmp_path / "game"), "stats_db": str(tmp_path / "stats.s3db")},
            "events": {"poll_interval_s": 1.0},
            "snapshots": {"every_years": 25, "keep": 12, "pre_destructive": True},
            "obs": {
                "enabled": False,
                "url": "ws://127.0.0.1:4455",
                "password_env": "OBS_PASSWORD",
            },
            "tts": {"engine": "kokoro", "live_playback": False},
            "images": {"backend": "local_file"},
        }
    )
    options = {"config_dir": cfg_dir} if "config_dir" in signature(build_app).parameters else {}
    app = build_app(config, episode_slug="h11-test", **options)
    app.container.set("bridge_port", RecordingBridge(bridge))
    app.container.set("clock", FixedClock(WALL))
    return app


async def test_a_destructive_cast_saves_before_it_lands(hub_app, fake_world: FakeWorld) -> None:
    container = hub_app.container
    identity = container.get("god_registry").get("ignis")
    result = await container.get("tool_pipeline").call(
        identity, "cast", {"power_id": "tsar_bomba", "x": 40, "y": 40}, via="mcp"
    )
    assert "mana_left" in result.data

    episode = container.get("episode")
    (snapshot,) = read_snapshots(episode.path)
    assert snapshot.reason is SnapshotReason.pre_destructive
    assert snapshot.year == fake_world.year
    assert snapshot.save_name.endswith("_0000")
    # The save the hook wrote is the save the game now holds.
    assert snapshot.save_name in fake_world.saves


async def test_a_blessing_does_not_save(hub_app, fake_world: FakeWorld) -> None:
    container = hub_app.container
    identity = container.get("god_registry").get("ignis")
    await container.get("tool_pipeline").call(
        identity, "cast", {"power_id": "bless", "x": 40, "y": 40}, via="mcp"
    )
    assert read_snapshots(container.get("episode").path) == []
    assert fake_world.saves == {}


async def test_a_destructive_cast_while_the_world_loads_is_refused(
    hub_app, fake_world: FakeWorld
) -> None:
    container = hub_app.container
    fake_world.loading = True
    identity = container.get("god_registry").get("ignis")
    with pytest.raises(HubError) as error:
        await container.get("tool_pipeline").call(
            identity, "cast", {"power_id": "tsar_bomba", "x": 40, "y": 40}, via="mcp"
        )
    assert error.value.code is HubErrorCode.GAME_REJECTED
    assert fake_world.saves == {}


async def test_only_the_director_and_the_human_reach_branch_from(
    hub_app, fake_world: FakeWorld
) -> None:
    container = hub_app.container
    god = container.get("god_registry").get("ignis")
    await container.get("tool_pipeline").call(
        god, "cast", {"power_id": "tsar_bomba", "x": 40, "y": 40}, via="mcp"
    )
    episode = container.get("episode")
    (snapshot,) = read_snapshots(episode.path)

    with pytest.raises(HubError) as error:
        await container.get("tool_pipeline").call(
            god, "branch_from", {"snapshot_id": snapshot.snapshot_id, "slug": "what-if"}, via="mcp"
        )
    assert error.value.code is HubErrorCode.FORBIDDEN_ROLE

    human = container.get("god_registry").by_token(DASHBOARD_TOKEN)
    result = await container.get("tool_pipeline").call(
        human,
        "branch_from",
        {"snapshot_id": snapshot.snapshot_id, "slug": "what-if"},
        via="dashboard",
    )
    branch = Episode.open(Path(episode.path).parent / result.data["episode_id"])
    assert branch.record.state["branched_from"] == {
        "episode_id": episode.record.episode_id,
        "snapshot_id": snapshot.snapshot_id,
    }
    assert fake_world.saves  # the branch point save landed before the load


async def test_the_director_lists_the_snapshots(hub_app, fake_world: FakeWorld) -> None:
    container = hub_app.container
    god = container.get("god_registry").get("ignis")
    await container.get("tool_pipeline").call(
        god, "cast", {"power_id": "meteorite", "x": 20, "y": 21}, via="mcp"
    )
    director = container.get("god_registry").by_token("h11-test-director")
    result = await container.get("tool_pipeline").call(director, "snapshots", {}, via="dashboard")
    assert result.data["total"] == 1
    assert result.data["snapshots"][0]["reason"] == "pre_destructive"
