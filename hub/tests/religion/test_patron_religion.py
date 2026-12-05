"""Patron religion through the hub, mana ledger and fake game bridge."""

from __future__ import annotations

import asyncio
import json
from collections import Counter
from dataclasses import dataclass
from typing import Any

import pytest
from fakes.client import FakeBridgeClient
from fakes.fake_world import FakeWorld
from pydantic import ValidationError

from aigod.bridge import service as bridge_service
from aigod.contracts.config import GodConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import HubEventType
from aigod.core.app import HubApp, build_app
from aigod.core.config import load_hub_config
from aigod.core.testing import write_test_importance
from aigod.mana.regen import regen_once
from aigod.religion import service


@dataclass(frozen=True)
class God:
    id: str = "ignis"
    setting: str | int = "auto"
    kingdom: int | None = 1
    maximum: int = 300


class Bridge:
    def __init__(self, client: FakeBridgeClient, world: FakeWorld) -> None:
        self.client = client
        self.world = world
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.fail_stats = False
        self.fail_kingdoms: set[int] = set()
        self.destroyed_kingdoms: dict[int, HubErrorCode] = {}
        self.dead_religions: set[int] = set()
        self.stats_entered: asyncio.Event | None = None
        self.stats_release: asyncio.Event | None = None
        self.stats_updates: dict[int, dict[str, Any]] = {}

    def convert(self, kingdom: int, religion: int | None) -> None:
        meta = self.world.ext.setdefault("metaobjects", {})
        kingdoms = meta.setdefault("overlay", {}).setdefault("kingdom", {})
        kingdoms[kingdom] = {"extra": {"religion_id": religion}}

    async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((name, args))
        if name == "aigod_meta_get" and args["id"] in self.destroyed_kingdoms:
            kingdom_id = args["id"]
            raise HubError(self.destroyed_kingdoms[kingdom_id], f"kingdom {kingdom_id} not found")
        if (name == "aigod_religion_stats" and self.fail_stats) or (
            name == "aigod_meta_get" and args.get("id") in self.fail_kingdoms
        ):
            raise HubError(HubErrorCode.BRIDGE_UNAVAILABLE, "bridge read failed")
        if name == "aigod_religion_stats" and self.stats_entered is not None:
            assert self.stats_release is not None
            self.stats_entered.set()
            await self.stats_release.wait()
        result = await self.client.call(name, args)
        if name == "aigod_religion_stats":
            result["items"] = [
                item for item in result["items"] if item["religion_id"] not in self.dead_religions
            ]
            for item in result["items"]:
                item.update(self.stats_updates.get(item["religion_id"], {}))
        return result


@dataclass
class Hub:
    app: HubApp
    bridge: Bridge

    @property
    def ledger(self):
        return self.app.container.get("mana_ledger")

    @property
    def manager(self):
        return self.app.container.get("religion_manager")

    async def tick(self, year: int) -> int:
        self.bridge.world.year = year
        return await regen_once(self.ledger, self.bridge)

    def rows(self, name: str) -> list[dict[str, Any]]:
        path = self.app.container.get("episode").path / (name + ".jsonl")
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").split("\n") if line]

    def amounts(self, kind: str) -> list[int]:
        return [
            row["amount"]
            for row in self.rows("mana")
            if row["kind"] == kind and row["god_id"] != "audience"
        ]

    def changes(self) -> list[dict[str, Any]]:
        return [row for row in self.rows("events") if row["type"] == "religion_adopted"]

    async def call(self, tool: str, args: dict[str, Any], god_id: str = "ignis") -> dict[str, Any]:
        container = self.app.container
        registry = container.get("god_registry")
        identity = registry.human_identity() if god_id == "human" else registry.get(god_id)
        return (await container.get("tool_pipeline").call(identity, tool, args, "mcp")).data


@pytest.fixture
def make_hub(tmp_path, config_dir, monkeypatch, bridge, fake_world):
    fake = Bridge(bridge, fake_world)
    monkeypatch.setattr(bridge_service, "provide", lambda box, _: box.set("bridge_port", fake))
    monkeypatch.setenv("AIGOD_DASHBOARD_TOKEN", "r08-test-dashboard")

    def make(*gods: God, enabled: bool = True) -> Hub:
        folder = tmp_path / "config"
        folder.mkdir()
        write_test_importance(folder)
        rows = []
        for god in gods or (God(),):
            token_env = "R08_" + god.id.upper()
            monkeypatch.setenv(token_env, "r08-test-" + god.id)
            patron = "" if god.kingdom is None else f"patron_kingdom = {god.kingdom}"
            rows.append(
                f"""[[god]]
id = "{god.id}"
role = "god"
token_env = "{token_env}"
persona = "test"
{patron}
patron_religion = {json.dumps(god.setting)}
mana = {{ start = 100, max = {god.maximum}, regen_per_year = 10 }}
"""
            )
        (folder / "gods.toml").write_text("\n".join(rows), encoding="utf-8")
        balance = (config_dir / "balance.toml").read_text(encoding="utf-8")
        if not enabled:
            balance = balance.split("[religion]", 1)[0]
        (folder / "balance.toml").write_text(balance, encoding="utf-8")
        config = load_hub_config(config_dir / "hub.toml")
        config.hub.episodes_dir = str(tmp_path / "episodes")
        config.hub.data_dir = str(tmp_path / "data")
        config.game.stats_db = str(tmp_path / "stats.s3db")
        app = build_app(config, episode_slug="r08-test", config_dir=folder)
        return Hub(app, fake)

    return make


def test_patron_config_defaults_to_auto_for_gods_only():
    values = {"id": "ignis", "token_env": "R08_IGNIS", "persona": "test"}
    assert GodConfig(role="god", **values).patron_religion == "auto"
    assert GodConfig(role="observer", **values).patron_religion is None
    with pytest.raises(ValidationError, match="patron_religion applies only to role god"):
        GodConfig(role="observer", patron_religion="auto", **values)


async def test_conversion_status_and_change_events(make_hub):
    hub = make_hub(God(), God("nix", 3, 2), God("umbra", "none", 3))
    hub.bridge.convert(1, 3)
    assert await hub.tick(1) == 0
    assert service.current("ignis").id == 3
    assert service.current("umbra") is None
    assert (await hub.call("religion_status", {})) == {
        "god_id": "ignis",
        "religion": {
            "id": 3,
            "name": "Sun Faith",
            "color_hex": "#FFCC00",
            "followers": 12,
            "cities": 2,
            "kingdoms": 1,
            "temples": 2,
        },
        "mode": "auto",
        "last_bonus": 0,
        "last_bonus_year": None,
        "next_adopt_year": None,
    }

    hub.bridge.convert(1, 9)
    hub.bridge.convert(2, 9)
    await hub.tick(2)
    await hub.tick(3)
    hub.bridge.convert(1, None)
    await hub.tick(4)
    assert service.current("ignis") is None
    assert service.current("nix").id == 3
    assert all(row["god_id"] != "umbra" for row in hub.rows("mana") if row["kind"] == "religion")
    changes = hub.changes()
    assert [
        (row["caused_by"], row["params"]["religion_id"], row["params"]["via"]) for row in changes
    ] == [
        ("ignis", 3, "auto"),
        ("nix", 3, "config"),
        ("umbra", None, "config"),
        ("ignis", 9, "auto"),
        ("ignis", None, "auto"),
    ]
    assert changes[-2]["params"]["previous_religion_id"] == 3
    assert changes[-2]["params"]["religion_name"] == "Moon Faith"
    assert all(row["importance"] == 30 and row["source"] == "hub" for row in changes)


@pytest.mark.parametrize(
    ("followers", "cities", "temples", "share"),
    [(149, 1, 2, 3), (5000, 5, 10, 7), (49, 0, 0, 0)],
)
async def test_formula_cap_sharing_and_zero(make_hub, followers, cities, temples, share):
    hub = make_hub(God(), God("nix"), God("umbra", "auto", 2))
    hub.bridge.convert(1, 3)
    hub.bridge.stats_updates[3] = {"followers": followers, "cities": cities, "temples": temples}
    await hub.tick(1)
    hub.bridge.calls.clear()
    assert await hub.tick(2) == 1
    assert hub.amounts("religion") == ([share, share] if share else [])
    assert await hub.ledger.balance("ignis") == 110 + share
    assert await hub.ledger.balance("nix") == 110 + share
    assert await hub.ledger.balance("umbra") == 110
    assert (await hub.call("religion_status", {}))["last_bonus"] == share
    assert Counter(args["id"] for name, args in hub.bridge.calls if name == "aigod_meta_get") == {
        1: 1,
        2: 1,
    }
    assert sum(name == "aigod_religion_stats" for name, _ in hub.bridge.calls) == 1


async def test_max_clamps_and_multi_year_jump_pays_bonus_once(make_hub):
    hub = make_hub(God(maximum=132), God("nix", "auto", 1))
    hub.bridge.convert(1, 3)
    assert await hub.tick(1) == 0
    assert await hub.tick(4) == 3
    assert await hub.tick(4) == 0
    assert await hub.tick(3) == 0
    assert await hub.ledger.balance("ignis") == 132
    assert await hub.ledger.balance("nix") == 133
    assert hub.amounts("regen") == [30, 30]
    assert hub.amounts("religion") == [2, 3]
    assert (await hub.call("religion_status", {}))["last_bonus"] == 3
    assert {row["year"] for row in hub.rows("mana")} == {4}


async def test_failed_stats_warns_once_and_keeps_flat_regen(make_hub, caplog):
    hub = make_hub(God(), God("nix", 3, 2))
    hub.bridge.convert(1, 3)
    await hub.tick(1)
    hub.bridge.fail_stats = True
    assert await hub.tick(2) == 1
    assert hub.amounts("regen") == [10, 10]
    assert hub.amounts("religion") == []
    assert service.current("ignis").id == 3
    assert sum("religion stats unavailable" in msg for msg in caplog.messages) == 1


async def test_failed_kingdom_preserves_current_without_grant(make_hub):
    hub = make_hub(God(), God("nix", 3, 2))
    hub.bridge.convert(1, 3)
    await hub.tick(1)
    hub.bridge.fail_kingdoms.add(1)
    await hub.tick(2)
    assert service.current("ignis").id == 3
    assert await hub.ledger.balance("ignis") == 110
    assert await hub.ledger.balance("nix") == 116


async def test_destroyed_kingdom_clears_auto_and_leaves_full_share(make_hub):
    hub = make_hub(God(), God("nix", 3, 2))
    hub.bridge.convert(1, 3)
    await hub.tick(1)
    await hub.tick(2)
    hub.bridge.destroyed_kingdoms[1] = HubErrorCode.BAD_ARGS
    await hub.tick(3)
    await hub.tick(4)

    assert service.current("ignis") is None
    assert [
        (row["year"], row["params"]["previous_religion_id"])
        for row in hub.changes()
        if row["caused_by"] == "ignis" and row["params"]["religion_id"] is None
    ] == [(3, 3)]
    assert [
        (row["god_id"], row["amount"])
        for row in hub.rows("mana")
        if row["kind"] == "religion" and row["year"] >= 3
    ] == [("nix", 6), ("nix", 6)]


@pytest.mark.parametrize(
    "code",
    [HubErrorCode.NOT_FOUND, HubErrorCode.BRIDGE_UNAVAILABLE, HubErrorCode.GAME_REJECTED],
)
async def test_kingdom_read_outage_keeps_the_last_religion(make_hub, code):
    hub = make_hub(God(), God("nix", 3, 2))
    hub.bridge.convert(1, 3)
    await hub.tick(1)
    await hub.tick(2)
    hub.bridge.destroyed_kingdoms[1] = code
    await hub.tick(3)

    assert service.current("ignis").id == 3
    assert not [
        row
        for row in hub.changes()
        if row["caused_by"] == "ignis" and row["params"]["religion_id"] is None
    ]


async def test_null_patron_kingdom_resolves_once_without_bonus(make_hub):
    hub = make_hub(God(kingdom=None))
    await hub.tick(1)
    await hub.tick(2)

    assert [row["params"]["religion_id"] for row in hub.changes()] == [None]
    assert (await hub.call("religion_status", {}))["mode"] == "auto"
    assert hub.amounts("religion") == []


async def test_dead_configured_religion_keeps_fixed_mode_without_bonus(make_hub):
    hub = make_hub(God(setting=3))
    await hub.tick(1)
    hub.bridge.dead_religions.add(3)
    await hub.tick(2)
    await hub.tick(3)

    status = await hub.call("religion_status", {})
    assert (status["mode"], status["religion"]) == ("fixed", None)
    assert [row["params"]["religion_id"] for row in hub.changes()] == [3, None]
    assert hub.amounts("religion") == []


async def test_new_lower_year_allows_adoption_immediately(make_hub):
    hub = make_hub()
    await hub.tick(25)
    await hub.call("adopt_religion", {"religion_id": 3})
    hub.bridge.world.year = 2

    adopted = await hub.call("adopt_religion", {"religion_id": 9})
    assert adopted["next_adopt_year"] == 12
    assert adopted["religion"]["id"] == 9
    assert hub.amounts("reserve") == [20, 20]


async def test_baseline_after_forget_year_resolves_without_stale_kingdoms(make_hub):
    hub = make_hub(God(), God("nix", 3, 2))
    hub.bridge.convert(1, 3)
    await hub.tick(25)
    hub.ledger.forget_year()
    hub.bridge.fail_kingdoms.add(1)
    assert await hub.tick(2) == 0

    assert service.current("ignis") is None
    assert [
        (row["caused_by"], row["params"]["religion_id"], row["params"]["previous_religion_id"])
        for row in hub.changes()
        if row["year"] == 2
    ] == [("nix", 3, None)]
    hub.bridge.world.year = 2
    restored = await hub.call("adopt_religion", {"religion_id": None})
    assert restored["religion"] is None


async def test_baseline_drops_dead_override_and_follows_config(make_hub):
    hub = make_hub()
    hub.bridge.convert(1, 3)
    await hub.tick(25)
    await hub.call("adopt_religion", {"religion_id": 9})
    hub.ledger.forget_year()
    hub.bridge.dead_religions.add(9)
    assert await hub.tick(2) == 0
    await hub.tick(3)

    status = await hub.call("religion_status", {})
    assert (status["mode"], status["religion"]["id"]) == ("auto", 3)
    assert [row["params"]["religion_id"] for row in hub.changes()] == [3, 9, 3]
    assert hub.amounts("religion") == [6]


async def test_baseline_calls_hook_and_resolves_without_regen_loop_or_logs(make_hub, monkeypatch):
    hub = make_hub(God(), God("nix", 9, 2))
    hub.bridge.convert(1, 3)

    async def hook(year, years):
        assert (year, years) == (1, 0)
        await hub.manager.observe_year(year, years)

    def check_enabled(_god_id):
        pytest.fail("baseline entered the regen loop")

    hub.ledger.set_regen_hook(hook)
    monkeypatch.setattr(hub.ledger, "_enabled", check_enabled)
    assert await hub.tick(1) == 0
    assert hub.rows("mana") == []
    assert [row["params"]["religion_id"] for row in hub.changes()] == [3, 9]


async def test_malformed_unfollowed_stats_are_skipped(make_hub, caplog):
    hub = make_hub(God(setting=3))
    hub.bridge.stats_updates[9] = {"followers": "invalid"}
    with caplog.at_level("DEBUG", logger="aigod.religion.manager"):
        await hub.tick(1)
        await hub.tick(2)
    assert hub.amounts("religion") == [6]
    assert any("skipping stats for unfollowed religion 9" in msg for msg in caplog.messages)


async def test_empty_stats_lookup_rejects_adoption_without_reserve(make_hub):
    hub = make_hub()
    hub.bridge.dead_religions.add(9)
    with pytest.raises(HubError) as error:
        await hub.call("adopt_religion", {"religion_id": 9})
    assert error.value.code is HubErrorCode.BAD_ARGS
    assert hub.amounts("reserve") == []
    assert await hub.ledger.balance("ignis") == 100


async def test_adopt_spends_once_and_restores_auto_after_cooldown(make_hub):
    hub = make_hub()
    hub.bridge.convert(1, 3)
    await hub.tick(1)
    reply = await hub.call("adopt_religion", {"religion_id": 9})
    assert reply["mode"] == "fixed"
    assert reply["next_adopt_year"] == 11
    assert reply["religion"]["id"] == 9
    assert await hub.ledger.balance("ignis") == 80
    assert hub.amounts("reserve") == [20]
    assert hub.rows("decisions")[-1]["cost"] == 0
    with pytest.raises(HubError) as error:
        await hub.call("adopt_religion", {"religion_id": None})
    assert error.value.code is HubErrorCode.RATE_LIMITED
    assert await hub.ledger.balance("ignis") == 80
    assert hub.amounts("reserve") == [20]

    hub.bridge.world.year = 11
    hub.bridge.calls.clear()
    restored = await hub.call("adopt_religion", {"religion_id": None})
    assert restored["mode"] == "auto"
    assert restored["religion"]["id"] == 3
    assert all(name != "aigod_meta_get" for name, _ in hub.bridge.calls)
    assert [row["params"]["via"] for row in hub.changes()] == ["auto", "tool", "tool"]
    assert await hub.ledger.balance("ignis") == 60


async def test_unknown_and_concurrent_adoption_leave_one_reserve(make_hub):
    hub = make_hub()
    with pytest.raises(HubError) as error:
        await hub.call("adopt_religion", {"religion_id": 999})
    assert error.value.code is HubErrorCode.BAD_ARGS
    assert await hub.ledger.balance("ignis") == 100
    assert hub.amounts("reserve") == []
    results = await asyncio.gather(
        hub.call("adopt_religion", {"religion_id": 3}),
        hub.call("adopt_religion", {"religion_id": 9}),
        return_exceptions=True,
    )
    assert sum(isinstance(result, dict) for result in results) == 1
    assert [result.code for result in results if isinstance(result, HubError)] == [
        HubErrorCode.RATE_LIMITED
    ]
    assert hub.amounts("reserve") == [20]
    assert await hub.ledger.balance("ignis") == 80


async def test_human_adoption_keeps_the_existing_human_mana_rule(make_hub):
    hub = make_hub(God(setting=3))
    await hub.tick(1)
    reply = await hub.call("adopt_religion", {"religion_id": 3}, god_id="human")
    assert reply["religion"]["id"] == 3
    assert hub.amounts("reserve") == []
    await hub.tick(2)
    assert hub.amounts("religion") == [6]
    assert await hub.ledger.balance("human") == 0


async def test_failed_commit_refunds_adoption(make_hub, monkeypatch):
    hub = make_hub()
    commit = hub.ledger.commit

    async def fail_paid_commit(reservation):
        if hub.ledger.collected_balance("ignis") == 80:
            raise HubError(HubErrorCode.INTERNAL, "commit failed")
        await commit(reservation)

    monkeypatch.setattr(hub.ledger, "commit", fail_paid_commit)
    with pytest.raises(HubError) as error:
        await hub.call("adopt_religion", {"religion_id": 9})
    assert error.value.code is HubErrorCode.INTERNAL
    assert hub.amounts("reserve") == [20]
    assert hub.amounts("refund") == [20]
    assert await hub.ledger.balance("ignis") == 100
    assert hub.changes() == []
    assert hub.ledger.open_reservations() == 0


async def test_cancelled_escrow_finishes_and_refunds(make_hub, monkeypatch):
    hub = make_hub()
    reserve = hub.ledger.reserve
    reserved = asyncio.Event()
    release = asyncio.Event()

    async def paused_reserve(god_id, amount, tool, ref_seq=None):
        reservation = await reserve(god_id, amount, tool, ref_seq)
        if amount:
            reserved.set()
            await release.wait()
        return reservation

    monkeypatch.setattr(hub.ledger, "reserve", paused_reserve)
    task = asyncio.create_task(hub.call("adopt_religion", {"religion_id": 9}))
    await asyncio.wait_for(reserved.wait(), timeout=2)
    task.cancel()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert hub.ledger.open_reservations() == 0
    assert hub.amounts("reserve") == [20]
    assert hub.amounts("refund") == [20]
    assert await hub.ledger.balance("ignis") == 100
    assert hub.changes() == []


@pytest.mark.parametrize("pause_at", ["commit", "publish"])
async def test_cancelled_paid_adoption_finishes_once(make_hub, monkeypatch, pause_at):
    hub = make_hub()
    await hub.tick(5)
    bus = hub.app.container.get("event_bus")
    publish = bus.publish
    commit = hub.ledger.commit
    entered = asyncio.Event()
    release = asyncio.Event()
    committed = []

    async def tracked_commit(reservation):
        if hub.ledger.collected_balance("ignis") == 80:
            if pause_at == "commit":
                entered.set()
                await release.wait()
            await commit(reservation)
            committed.append(reservation)
        else:
            await commit(reservation)

    async def paused_publish(event):
        if pause_at == "publish" and event.type == HubEventType.religion_adopted:
            assert len(committed) == 1
            entered.set()
            await release.wait()
        await publish(event)

    monkeypatch.setattr(hub.ledger, "commit", tracked_commit)
    monkeypatch.setattr(bus, "publish", paused_publish)
    task = asyncio.create_task(hub.call("adopt_religion", {"religion_id": 9}))
    try:
        await asyncio.wait_for(entered.wait(), timeout=2)
        task.cancel()
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert hub.amounts("reserve") == [20]
    assert len(committed) == 1
    assert hub.amounts("refund") == []
    assert hub.ledger.open_reservations() == 0
    status = await hub.call("religion_status", {})
    assert status["religion"]["id"] == 9
    assert status["next_adopt_year"] == 15
    with pytest.raises(HubError) as error:
        await hub.call("adopt_religion", {"religion_id": None})
    assert error.value.code is HubErrorCode.RATE_LIMITED
    await hub.tick(6)
    assert [row["params"]["religion_id"] for row in hub.changes()] == [None, 9]


@pytest.mark.parametrize("reset", [False, True])
async def test_paid_adoption_retries_failed_event_next_tick(make_hub, monkeypatch, reset):
    hub = make_hub()
    await hub.tick(1)
    bus = hub.app.container.get("event_bus")
    publish = bus.publish
    fail = True

    async def fail_tool_change(event):
        if fail and event.type == HubEventType.religion_adopted:
            raise OSError("event record unavailable")
        await publish(event)

    monkeypatch.setattr(bus, "publish", fail_tool_change)
    adopted = await hub.call("adopt_religion", {"religion_id": 9})
    assert adopted["religion"]["id"] == 9
    assert [row["params"]["religion_id"] for row in hub.changes()] == [None]
    if reset:
        hub.ledger.forget_year()
    await hub.tick(2)
    assert hub.amounts("religion") == []
    fail = False
    await hub.tick(3)
    await hub.tick(4)

    assert [(row["year"], row["params"]["religion_id"]) for row in hub.changes()] == [
        (1, None),
        (1, 9),
    ]
    assert hub.amounts("religion") == [3, 3]
    assert hub.amounts("reserve") == [20]
    assert hub.amounts("refund") == []


async def test_grant_retries_once_after_record_and_failed_grant_keeps_tick_running(
    make_hub, monkeypatch, caplog
):
    hub = make_hub(God("nix", 3, 1), God("ignis", 3, 2))
    original = hub.ledger.grant
    attempts = Counter()

    async def grant(god_id, amount, kind):
        assert {row["caused_by"] for row in hub.changes()} == {"nix", "ignis"}
        attempts[god_id] += 1
        if god_id == "nix" or attempts[god_id] == 1:
            raise RuntimeError("injected grant failure")
        await original(god_id, amount, kind)

    monkeypatch.setattr(hub.ledger, "grant", grant)
    await hub.tick(1)
    assert await hub.tick(2) == 1
    assert attempts == {"nix": 2, "ignis": 2}
    assert hub.amounts("regen") == [10, 10]
    assert hub.amounts("religion") == [3]
    assert sum("religion grant failed" in msg for msg in caplog.messages) == 3


async def test_bridge_wait_leaves_ledger_free(make_hub):
    hub = make_hub(God(setting=3))
    await hub.tick(1)
    hub.bridge.stats_entered = asyncio.Event()
    hub.bridge.stats_release = asyncio.Event()
    tick = asyncio.create_task(hub.tick(2))
    try:
        await asyncio.wait_for(hub.bridge.stats_entered.wait(), timeout=2)
        reservation = await asyncio.wait_for(hub.ledger.reserve("ignis", 5, "cast"), timeout=2)
        await hub.ledger.commit(reservation)
    finally:
        hub.bridge.stats_release.set()
        await tick
    assert await hub.ledger.balance("ignis") == 111


async def test_failed_resolution_record_prevents_its_bonus(make_hub, monkeypatch):
    hub = make_hub()
    hub.bridge.convert(1, 3)
    await hub.tick(1)
    hub.bridge.convert(1, 9)
    bus = hub.app.container.get("event_bus")
    publish = bus.publish

    async def fail_change(event):
        if event.type == "religion_adopted":
            raise OSError("event record unavailable")
        await publish(event)

    monkeypatch.setattr(bus, "publish", fail_change)
    await hub.tick(2)
    assert hub.amounts("regen") == [10]
    assert hub.amounts("religion") == []
    assert service.current("ignis").id == 3
    monkeypatch.setattr(bus, "publish", publish)
    await hub.tick(3)
    assert service.current("ignis").id == 9
    assert hub.amounts("religion") == [3]


async def test_prayer_patron_explicit_then_religion_and_lowest_id(make_hub):
    hub = make_hub(God("nix", 3, 1), God("ignis", 3, 2), God("umbra", "none", 3))
    hub.bridge.convert(3, 3)
    hub.bridge.convert(4, 3)
    await hub.tick(1)
    prayers = hub.app.container.get("prayer_manager")
    hub.bridge.calls.clear()
    assert await prayers._patron_of(3) == "umbra"
    assert hub.bridge.calls == []
    assert await prayers._patron_of(4) == "ignis"
    hub.bridge.convert(4, 9)
    assert await prayers._patron_of(4) is None


async def test_missing_table_disables_religion_with_one_startup_warning(make_hub, caplog):
    hub = make_hub(enabled=False)
    hub.bridge.convert(1, 3)
    await hub.tick(1)
    await hub.tick(2)
    assert not hub.app.container.contains("religion_manager")
    assert (await hub.call("religion_status", {}))["mode"] == "none"
    assert service.current("ignis") is None
    assert hub.amounts("regen") == [10]
    assert sum("no [religion] table" in msg for msg in caplog.messages) == 1
