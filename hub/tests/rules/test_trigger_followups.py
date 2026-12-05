"""Trigger follow-ups of WP r01 (x11 items 5 and 6)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from rules_support import make_hub

from aigod.contracts.rules import (
    Predicate,
    Repeat,
    TriggerRule,
    TriggerState,
    TriggerThen,
)
from aigod.core.episode import Episode
from aigod.rules.state import dump_rule

CAST = {"power_id": "bless", "x": 30, "y": 31}
KING = {"event": {"type": "king_killed"}}
FINISHED_KEPT = 100


@pytest.fixture
def hub(tmp_path, monkeypatch, bridge, config_dir):
    """A hub app with the fake bridge, real mana and the rules services."""
    return make_hub(tmp_path, monkeypatch, bridge, config_dir / "balance.toml")


def episode_of(hub) -> Episode:
    return hub.container.get("episode")


def stored(hub) -> dict[str, Any]:
    return json.loads((Path(episode_of(hub).path) / "rules.json").read_text(encoding="utf-8"))


async def call(hub, god_id: str, tool: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    registry = hub.container.get("god_registry")
    identity = registry.get(god_id)
    result = await hub.container.get("tool_pipeline").call(identity, tool, args or {}, "mcp")
    return result.data


async def create(hub, when=KING, **extra: Any) -> str:
    args = {"when": when, "then": {"tool": "cast", "args": CAST}, **extra}
    return (await call(hub, "ignis", "trigger_create", args))["rule_id"]


def _record(rule_id: str, god_id: str, state: TriggerState) -> dict[str, Any]:
    """One stored trigger record, in the shape `TriggerManager` writes."""
    rule = TriggerRule(
        rule_id=rule_id,
        god_id=god_id,
        when=Predicate.model_validate(KING),
        then=TriggerThen(tool="cast", args=CAST),
        repeat=Repeat.once,
        state=state,
    )
    return {"rule": dump_rule(rule), "fires": 1, "created_year": 1, "last_event_seq": None}


def seed_rules(path: Path, *, oldest_state: TriggerState = TriggerState.cancelled) -> None:
    """150 finished ignis triggers, 2 armed ones, then 3 finished nix triggers."""
    rules: dict[str, Any] = {}
    number = 1
    for _ in range(150):
        rules[f"trg_{number}"] = _record(f"trg_{number}", "ignis", TriggerState.cancelled)
        number += 1
    rules["trg_1"] = _record("trg_1", "ignis", oldest_state)
    for _ in range(2):
        rules[f"trg_{number}"] = _record(f"trg_{number}", "ignis", TriggerState.armed)
        number += 1
    for _ in range(3):
        rules[f"trg_{number}"] = _record(f"trg_{number}", "nix", TriggerState.cancelled)
        number += 1
    payload = {"triggers": {"next_id": number, "rules": rules}}
    (Path(path) / "rules.json").write_text(json.dumps(payload), encoding="utf-8")


async def test_rules_json_keeps_every_armed_record_and_newest_finished_per_god(
    hub, tmp_path, monkeypatch, bridge, config_dir
) -> None:
    episode = episode_of(hub)
    seed_rules(episode.path)
    restarted = make_hub(
        tmp_path,
        monkeypatch,
        bridge,
        config_dir / "balance.toml",
        episode=Episode.open(episode.path),
    )

    created = await create(restarted)

    assert created == "trg_156"
    rules = stored(restarted)["triggers"]["rules"]
    ignis = {rid: row for rid, row in rules.items() if row["rule"]["god_id"] == "ignis"}
    assert {rid for rid, row in ignis.items() if row["rule"]["state"] == "armed"} == {
        "trg_151",
        "trg_152",
        created,
    }
    finished = {rid for rid, row in ignis.items() if row["rule"]["state"] == "cancelled"}
    assert len(finished) == FINISHED_KEPT
    assert finished == {f"trg_{number}" for number in range(51, 51 + FINISHED_KEPT)}
    nix = {rid for rid, row in rules.items() if row["rule"]["god_id"] == "nix"}
    assert nix == {"trg_153", "trg_154", "trg_155"}


async def test_save_keeps_an_old_trigger_during_its_provisional_terminal_fire(
    hub, tmp_path, monkeypatch, bridge, config_dir
) -> None:
    episode = episode_of(hub)
    seed_rules(episode.path, oldest_state=TriggerState.armed)
    restarted = make_hub(
        tmp_path,
        monkeypatch,
        bridge,
        config_dir / "balance.toml",
        episode=Episode.open(episode.path),
    )
    manager = restarted.container.get("trigger_manager")
    record = manager.get("trg_1")
    rules_at_fire: dict[str, Any] = {}

    async def inspect_saved_rules(_rule: TriggerRule) -> None:
        rules_at_fire.update(stored(restarted)["triggers"]["rules"])

    monkeypatch.setattr(manager, "_run_then", inspect_saved_rules)
    await manager._fire(record, None)

    assert rules_at_fire["trg_1"]["rule"]["state"] == "fired"
    assert "trg_50" not in rules_at_fire
    assert "trg_51" in rules_at_fire


async def test_trigger_list_reads_an_armed_trigger_past_its_expiry_as_expired(
    hub, monkeypatch
) -> None:
    rule_id = await create(hub, repeat="every", max_fires=5, expires_year=6)
    record = hub.container.get("trigger_manager").get(rule_id)
    engine = hub.container.get("rules_engine")
    # The game clock is past the expiry, but the tick has not reached the trigger yet.
    monkeypatch.setattr(engine, "_year", 7)

    (listed,) = (await call(hub, "ignis", "trigger_list"))["triggers"]

    assert listed["state"] == "expired"
    assert (await call(hub, "ignis", "trigger_list", {"state": "expired"}))["triggers"] == [listed]
    assert (await call(hub, "ignis", "trigger_list", {"state": "armed"}))["triggers"] == []
    # The underlying record and persisted state wait for the tick.
    assert record.view()["state"] == "armed"
    assert stored(hub)["triggers"]["rules"][rule_id]["rule"]["state"] == "armed"
