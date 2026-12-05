"""Run acting tools through the real pipeline, ledger and decision log."""

import asyncio
import json
import shutil

import pytest

from aigod.contracts.config import HubConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.app import build_app
from aigod.core.testing import make_test_config_dir

CAST = {"power_id": "bless", "x": 30, "y": 30}
AREA = {**CAST, "shape": "rect", "w": 2, "h": 1, "radius": 1, "density": 2}
SPAWN = {"actor_id": "wolf", "x": 40, "y": 40}


@pytest.fixture
def money_hub(tmp_path, monkeypatch, bridge, config_dir):
    cfg_dir = make_test_config_dir(tmp_path)
    (cfg_dir / "gods.toml").write_text(
        """
[[god]]
id = "ignis"
role = "god"
token_env = "X08_GOD_TOKEN"
persona = "gardener"
mana = { start = 100, max = 100, regen_per_year = 0 }
""",
        encoding="utf-8",
    )
    shutil.copyfile(config_dir / "balance.toml", cfg_dir / "balance.toml")
    monkeypatch.setenv("X08_GOD_TOKEN", "x08-test-god")
    monkeypatch.setenv("X08_BRIDGE_TOKEN", "x08-test-bridge")
    config = HubConfig.model_validate(
        {
            "hub": {
                "host": "127.0.0.1",
                "port": 8730,
                "episodes_dir": str(tmp_path / "episodes"),
                "data_dir": str(tmp_path / "data"),
            },
            "bridge": {"url": "http://127.0.0.1:8723", "token_env": "X08_BRIDGE_TOKEN"},
            "game": {"dir": str(tmp_path / "game"), "stats_db": str(tmp_path / "stats.s3db")},
            "events": {"poll_interval_s": 1.0},
            "snapshots": {"every_years": 25, "keep": 12, "pre_destructive": True},
            "obs": {"enabled": False, "url": "ws://127.0.0.1:4455", "password_env": "OBS_PASSWORD"},
            "tts": {"engine": "kokoro", "live_playback": False},
            "images": {"backend": "local_file"},
        }
    )
    app = build_app(config, episode_slug="x08-test", config_dir=cfg_dir)
    app.container.set("bridge_port", bridge)
    return app.container


async def call(container, tool, args):
    identity = container.get("god_registry").get("ignis")
    result = await container.get("tool_pipeline").call(identity, tool, args, via="runner")
    return result.data


def rows(container, filename):
    path = container.get("episode").path / filename
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


@pytest.mark.parametrize(("tool", "args", "cost"), [("cast", CAST, 5), ("cast_area", AREA, 10)])
@pytest.mark.parametrize(
    ("stopped", "accepted", "extra"),
    [
        ("turn_ended", 0, {}),
        ("error", 0, {"error_code": "GAME_CRASH", "error_message": "pulse failed"}),
        ("world_changed", 1, {}),
        ("deadline", 0, {}),
    ],
)
async def test_power_stop_charges_only_work_done_except_deadline(
    money_hub, bridge, monkeypatch, tool, args, cost, stopped, accepted, extra
) -> None:
    original = bridge.call
    power_calls = 0

    async def stop_power(name, args=None):
        nonlocal power_calls
        if name != "invoke_power":
            return await original(name, args)
        power_calls += 1
        if power_calls == 1:
            return {"stopped": stopped, "accepted_count": accepted, **extra}
        return {"accepted": True}

    monkeypatch.setattr(bridge, "call", stop_power)
    ledger = money_hub.get("mana_ledger")
    if accepted == 0 and stopped != "deadline":
        with pytest.raises(HubError) as error:
            await call(money_hub, tool, args)
        assert error.value.code == HubErrorCode.GAME_REJECTED
        assert error.value.message == extra.get("error_message", f"stopped: {stopped}")
        detail = {"stopped": stopped}
        if extra:
            detail["bridge_code"] = extra["error_code"]
        assert error.value.detail == detail
        assert await ledger.balance("ignis") == 100
        assert power_calls == 1
    else:
        result = await call(money_hub, tool, args)
        deadline = stopped == "deadline"
        expected_calls = 2 if deadline and tool == "cast_area" else 1
        assert result["stopped"] == stopped
        assert result["ok"] is deadline
        assert result["accepted_count"] == accepted + expected_calls - 1
        assert power_calls == expected_calls
        assert await ledger.balance("ignis") == 100 - cost
    assert ledger.open_reservations() == 0


@pytest.mark.parametrize("second", ["stop", "error"])
async def test_area_with_nothing_accepted_refunds_after_a_completed_stamp(
    money_hub, bridge, monkeypatch, second
) -> None:
    """A first stamp that completed with 0 pulses changed nothing, so a later failure refunds."""
    original = bridge.call
    power_calls = 0

    async def empty_then_fail(name, args=None):
        nonlocal power_calls
        if name != "invoke_power":
            return await original(name, args)
        power_calls += 1
        if power_calls == 1:
            return {"accepted": False}
        if second == "stop":
            return {"stopped": "turn_ended", "accepted_count": 0}
        raise HubError(HubErrorCode.GAME_REJECTED, "pulse refused")

    monkeypatch.setattr(bridge, "call", empty_then_fail)
    ledger = money_hub.get("mana_ledger")
    with pytest.raises(HubError) as error:
        await call(money_hub, "cast_area", AREA)
    assert error.value.code == HubErrorCode.GAME_REJECTED
    assert power_calls == 2
    assert await ledger.balance("ignis") == 100
    assert ledger.open_reservations() == 0


@pytest.mark.parametrize("changes_traits", [True, False])
async def test_edit_actor_set_failure_charges_only_if_traits_changed(
    money_hub, bridge, fake_world, monkeypatch, changes_traits
) -> None:
    original = bridge.call

    async def fail_set(name, args=None):
        if name == "aigod_actor_set":
            raise HubError(HubErrorCode.GAME_REJECTED, "rename refused")
        return await original(name, args)

    monkeypatch.setattr(bridge, "call", fail_set)
    actor = fake_world.actors[0]
    trait = "wise" if changes_traits else "quick"
    args = {"actor_id": actor.id, "add_traits": [trait], "name": "New name"}
    ledger = money_hub.get("mana_ledger")
    if changes_traits:
        result = await call(money_hub, "edit_actor", args)
        assert result["ok"] is False
        assert result["error"] == {"code": "GAME_REJECTED", "message": "rename refused"}
        assert result["completed"] == ["traits"]
        assert result["added"] == ["wise"]
        assert result["accepted_count"] == 1
        assert "wise" in actor.traits
        assert await ledger.balance("ignis") == 95
    else:
        with pytest.raises(HubError) as error:
            await call(money_hub, "edit_actor", args)
        assert error.value.code == HubErrorCode.GAME_REJECTED
        assert await ledger.balance("ignis") == 100
    assert actor.name != "New name"
    assert ledger.open_reservations() == 0


async def test_act_pipeline_balance_and_logs_agree_on_success_failure_and_cancel(
    money_hub, bridge, fake_world, monkeypatch
) -> None:
    ledger = money_hub.get("mana_ledger")
    assert await ledger.balance("ignis") == 100
    result = await call(money_hub, "cast", CAST)
    assert result["ok"] and result["mana_left"] == 95
    assert await ledger.balance("ignis") == 95
    assert len(fake_world.power_log) == 1

    # Move the area outside the fixture map so its first bridge call fails.
    with pytest.raises(HubError) as error:
        await call(money_hub, "cast_area", {**AREA, "x": 500})
    assert await ledger.balance("ignis") == 95
    assert len(fake_world.power_log) == 1

    entered = asyncio.Event()
    original = bridge.call

    async def pause_spawn(name, args=None):
        if name == "spawn":
            entered.set()
            await asyncio.Future()
        return await original(name, args)

    monkeypatch.setattr(bridge, "call", pause_spawn)
    actor_count = len(fake_world.actors)
    spawning = asyncio.create_task(call(money_hub, "spawn", SPAWN))
    try:
        await asyncio.wait_for(entered.wait(), timeout=5)
        assert await ledger.balance("ignis") == 90
    finally:
        spawning.cancel()
        with pytest.raises(asyncio.CancelledError):
            await spawning

    assert await ledger.balance("ignis") == 95
    assert ledger.open_reservations() == 0
    assert len(fake_world.actors) == actor_count
    assert [
        (row["ref_seq"], row["kind"], row["amount"], row["balance_after"])
        for row in rows(money_hub, "mana.jsonl")
    ] == [
        (1, "reserve", 5, 95),
        (2, "reserve", 10, 85),
        (2, "refund", 10, 95),
        (3, "reserve", 5, 90),
        (3, "refund", 5, 95),
    ]
    # The pipeline journals a cancellation in mana only, without a decision row.
    assert [
        (row["seq"], row["tool"], row["ok"], row.get("error_code"), row["cost"], row["mana_after"])
        for row in rows(money_hub, "decisions.jsonl")
    ] == [
        (1, "cast", True, None, 5, 95),
        (2, "cast_area", False, error.value.code.value, 0, 95),
    ]
