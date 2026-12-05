"""Tests for o08 god_state fields (patron kingdom, cooldowns, recent actions) and static assets."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from aigod.contracts.common import Role
from aigod.contracts.config import TierName
from aigod.contracts.logs import ActionRecord, Via
from aigod.contracts.overlay import GodStateMessage, OverlayGod
from aigod.core.container import ServiceContainer
from aigod.decisions.log import DecisionLog
from aigod.overlay import bridge as bridge_module
from aigod.overlay import state as state_module
from aigod.overlay.bridge import run_god_state
from aigod.overlay.paths import overlay_static_root
from aigod.overlay.routes import make_routes
from aigod.overlay.sink import OverlayHub
from aigod.overlay.state import (
    DEFAULT_KINGDOM_CACHE_TTL_S,
    KingdomNameCache,
    build_god_state,
)


def _identity(
    god_id: str,
    *,
    role: str = "god",
    patron_kingdom_id: int | None = None,
    mana_max: int = 300,
) -> SimpleNamespace:
    return SimpleNamespace(
        god_id=god_id,
        role=role,
        name=god_id.title(),
        color_hex="#E8572A" if god_id == "ignis" else "#44AAFF",
        patron_kingdom_id=patron_kingdom_id,
        config=SimpleNamespace(mana=SimpleNamespace(max=mana_max)),
    )


class _StubRegistry:
    def __init__(self, identities: list[SimpleNamespace]) -> None:
        self._items = identities

    def identities(self) -> list[SimpleNamespace]:
        return list(self._items)

    def is_enabled(self, _god_id: str) -> bool:
        return True


class _LedgerWithCooldowns:
    def __init__(self, balances: dict[str, int], cooldowns: dict[str, dict[str, int]]) -> None:
        self._balances = balances
        self._cooldowns = cooldowns

    async def balance(self, god_id: str) -> int:
        return self._balances.get(god_id, 0)

    def cooldowns_left(self, god_id: str) -> dict[str, int]:
        return dict(self._cooldowns.get(god_id, {}))


class _CountingBridge:
    def __init__(
        self,
        kingdoms: dict[int, str],
        *,
        fail: bool = False,
        hang: bool = False,
    ) -> None:
        self.kingdoms = dict(kingdoms)
        self.fail = fail
        self.hang = hang
        self.calls: list[tuple[str, dict[str, object]]] = []

    async def call(self, name: str, args: dict[str, object]) -> dict[str, object]:
        self.calls.append((name, dict(args)))
        if self.hang:
            await asyncio.Future()
        if self.fail:
            raise RuntimeError("bridge unavailable")
        if name == "aigod_meta_get":
            kingdom_id = args.get("id")
            if isinstance(kingdom_id, int) and kingdom_id in self.kingdoms:
                return {"type": "kingdom", "id": kingdom_id, "name": self.kingdoms[kingdom_id]}
            raise RuntimeError(f"kingdom {kingdom_id} not found")
        raise AssertionError(f"unexpected bridge command: {name}")


def _action(
    seq: int,
    god_id: str,
    tool: str,
    *,
    ok: bool = True,
    year: int | None = 140,
    cost: int = 5,
) -> ActionRecord:
    return ActionRecord(
        seq=seq,
        god_id=god_id,
        role=Role.god,
        tool=tool,
        args={},
        ok=ok,
        cost=cost,
        mana_after=100,
        year=year,
        wall_time=datetime(2026, 12, 5, 12, 0, seq % 60, tzinfo=UTC),
        latency_ms=10,
        via=Via.mcp,
    )


def test_overlay_god_accepts_legacy_payload_without_new_fields() -> None:
    god = OverlayGod.model_validate(
        {
            "god_id": "ignis",
            "name": "Ignis",
            "color_hex": "#E8572A",
            "mana": 50,
            "mana_max": 300,
            "portrait_urls": {},
        }
    )
    assert god.patron_kingdom_name is None
    assert god.cooldowns == {}
    assert god.recent_actions == []


async def test_kingdom_name_cache_reads_only_patron_kingdoms_and_throttles_10s(
    caplog: pytest.LogCaptureFixture,
) -> None:
    assert DEFAULT_KINGDOM_CACHE_TTL_S == 10.0
    now = 100.0
    cache = KingdomNameCache(monotonic=lambda: now)
    bridge = _CountingBridge({1: "Aletalda", 2: "Vaelorin", 99: "Unused"})
    ignis = _identity("ignis", patron_kingdom_id=1)
    mira = _identity("mira", patron_kingdom_id=2)
    sol = _identity("sol", patron_kingdom_id=1)
    herald = _identity("herald", role="narrator", patron_kingdom_id=None)
    registry = _StubRegistry([ignis, mira, sol, herald])
    ledger = _LedgerWithCooldowns({"ignis": 100, "mira": 200, "sol": 50, "herald": 0}, {})

    try:
        # First call returns immediately (no bridge await) and starts background refresh.
        first = await build_god_state(registry, ledger, None, bridge=bridge, kingdom_cache=cache)
        assert isinstance(first.root, GodStateMessage)
        assert [g.patron_kingdom_name for g in first.root.gods] == [None, None, None, None]
        await cache.wait_for_refresh()

        # Only the 2 distinct patron kingdoms were queried via aigod_meta_get.
        assert bridge.calls == [
            ("aigod_meta_get", {"type": "kingdom", "id": 1}),
            ("aigod_meta_get", {"type": "kingdom", "id": 2}),
        ]

        # Within 10s, cached names are returned and no new refresh runs.
        now = 109.9
        second = await build_god_state(registry, ledger, None, bridge=bridge, kingdom_cache=cache)
        assert isinstance(second.root, GodStateMessage)
        assert [g.patron_kingdom_name for g in second.root.gods] == [
            "Aletalda",
            "Vaelorin",
            "Aletalda",
            None,
        ]
        await cache.wait_for_refresh()
        assert len(bridge.calls) == 2

        # After 10s, a god whose patron kingdom changed gets the new name after refresh.
        now = 110.1
        mira.patron_kingdom_id = 3
        bridge.kingdoms[3] = "Solis"
        third = await build_god_state(registry, ledger, None, bridge=bridge, kingdom_cache=cache)
        assert isinstance(third.root, GodStateMessage)
        await cache.wait_for_refresh()
        assert bridge.calls[2:] == [
            ("aigod_meta_get", {"type": "kingdom", "id": 1}),
            ("aigod_meta_get", {"type": "kingdom", "id": 3}),
        ]
        fourth = await build_god_state(registry, ledger, None, bridge=bridge, kingdom_cache=cache)
        assert isinstance(fourth.root, GodStateMessage)
        assert [g.patron_kingdom_name for g in fourth.root.gods] == [
            "Aletalda",
            "Solis",
            "Aletalda",
            None,
        ]

        # Failure keeps old names and throttles warnings across a streak.
        with caplog.at_level(logging.WARNING):
            bridge.fail = True
            now = 120.5
            await build_god_state(registry, ledger, None, bridge=bridge, kingdom_cache=cache)
            await cache.wait_for_refresh()

            now = 131.0
            fifth = await build_god_state(
                registry, ledger, None, bridge=bridge, kingdom_cache=cache
            )
            await cache.wait_for_refresh()

        assert isinstance(fifth.root, GodStateMessage)
        assert [g.patron_kingdom_name for g in fifth.root.gods] == [
            "Aletalda",
            "Solis",
            "Aletalda",
            None,
        ]
        kingdom_warnings = [
            rec for rec in caplog.records if "kingdom name lookup failed" in rec.message
        ]
        assert len(kingdom_warnings) == 1
    finally:
        await cache.aclose()


async def test_hung_bridge_does_not_delay_god_state_and_keeps_names(
    caplog: pytest.LogCaptureFixture,
) -> None:
    now = 10.0
    cache = KingdomNameCache(monotonic=lambda: now, timeout_s=0.05)
    bridge = _CountingBridge({1: "Aletalda"})
    registry = _StubRegistry([_identity("ignis", patron_kingdom_id=1)])
    ledger = _LedgerWithCooldowns({"ignis": 100}, {})

    try:
        await build_god_state(registry, ledger, None, bridge=bridge, kingdom_cache=cache)
        await cache.wait_for_refresh()
        warm = await build_god_state(registry, ledger, None, bridge=bridge, kingdom_cache=cache)
        assert isinstance(warm.root, GodStateMessage)
        assert warm.root.gods[0].patron_kingdom_name == "Aletalda"

        # Now the bridge hangs indefinitely; build_god_state returns immediately with old names.
        bridge.hang = True
        now = 21.0
        during_hang = await asyncio.wait_for(
            build_god_state(registry, ledger, None, bridge=bridge, kingdom_cache=cache),
            timeout=0.1,
        )
        assert isinstance(during_hang.root, GodStateMessage)
        assert during_hang.root.gods[0].patron_kingdom_name == "Aletalda"

        # Even after the refresh times out, the last good name stays and one warning is logged.
        with caplog.at_level(logging.WARNING):
            await cache.wait_for_refresh()
        after_timeout = await build_god_state(
            registry, ledger, None, bridge=bridge, kingdom_cache=cache
        )
        assert isinstance(after_timeout.root, GodStateMessage)
        assert after_timeout.root.gods[0].patron_kingdom_name == "Aletalda"
        assert any("kingdom name lookup failed" in rec.message for rec in caplog.records)
    finally:
        await cache.aclose()


async def test_god_state_filters_active_cooldowns() -> None:
    registry = _StubRegistry(
        [
            _identity("ignis", patron_kingdom_id=1),
            _identity("mira", patron_kingdom_id=None),
        ]
    )
    ledger = _LedgerWithCooldowns(
        {"ignis": 80, "mira": 150},
        {
            "ignis": {"minor": 0, "moderate": 0, "major": 17, "cataclysm": 95},
            "mira": {"major": 0, "cataclysm": 0},
        },
    )

    msg = await build_god_state(registry, ledger, None)
    assert isinstance(msg.root, GodStateMessage)
    by_id = {god.god_id: god for god in msg.root.gods}
    assert by_id["ignis"].cooldowns == {TierName.major: 17, TierName.cataclysm: 95}
    assert by_id["mira"].cooldowns == {}


async def test_god_state_recent_actions_newest_first_cap_late_lower_seq_and_empty_god(
    tmp_path: Path,
) -> None:
    episode = SimpleNamespace(path=tmp_path)
    log = DecisionLog(episode)
    await log.record(_action(1, "ignis", "spawn", ok=True, year=138, cost=5))
    await log.record(_action(2, "ignis", "paint", ok=True, year=139, cost=5))
    await log.record(_action(3, "other", "cast", ok=True, year=139, cost=50))
    await log.record(_action(4, "ignis", "start_war", ok=False, year=140, cost=0))
    await log.record(_action(10, "ignis", "cast", ok=True, year=142, cost=50))

    registry = _StubRegistry([_identity("ignis"), _identity("mira")])
    ledger = _LedgerWithCooldowns({"ignis": 100, "mira": 100}, {})

    first = await build_god_state(registry, ledger, None, decision_log=log)
    assert isinstance(first.root, GodStateMessage)
    by_id = {god.god_id: god for god in first.root.gods}
    assert [a.model_dump() for a in by_id["ignis"].recent_actions] == [
        {"tool": "cast", "ok": True, "year": 142, "cost": 50},
        {"tool": "start_war", "ok": False, "year": 140, "cost": 0},
        {"tool": "paint", "ok": True, "year": 139, "cost": 5},
    ]
    assert by_id["mira"].recent_actions == []

    # A late lower seq (8 < 10) arriving after seq 10 is still included in the newest 3.
    await log.record(_action(8, "ignis", "bless", ok=True, year=141, cost=10))
    second = await build_god_state(registry, ledger, None, decision_log=log)
    assert isinstance(second.root, GodStateMessage)
    by_id2 = {god.god_id: god for god in second.root.gods}
    assert [a.tool for a in by_id2["ignis"].recent_actions] == ["cast", "bless", "start_war"]


async def test_cooldown_and_action_failure_warnings_are_throttled(
    caplog: pytest.LogCaptureFixture,
) -> None:
    state_module._COOLDOWN_WARNINGS._warned_at.clear()
    state_module._ACTION_WARNINGS._warned_at.clear()

    class _FailingLedger:
        async def balance(self, _god_id: str) -> int:
            return 50

        def cooldowns_left(self, _god_id: str) -> dict[str, int]:
            raise RuntimeError("ledger down")

    class _FailingLog:
        def query(self, **_kwargs: object) -> list[ActionRecord]:
            raise RuntimeError("log down")

    registry = _StubRegistry([_identity("ignis")])
    with caplog.at_level(logging.WARNING):
        await build_god_state(registry, _FailingLedger(), None, decision_log=_FailingLog())
        await build_god_state(registry, _FailingLedger(), None, decision_log=_FailingLog())

    cooldown_warns = [r for r in caplog.records if "cooldowns lookup failed" in r.message]
    action_warns = [r for r in caplog.records if "recent actions lookup failed" in r.message]
    assert len(cooldown_warns) == 1
    assert len(action_warns) == 1


async def test_run_god_state_wires_bridge_per_call_and_decision_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(bridge_module, "GOD_STATE_INTERVAL_S", 0.02)
    episode = SimpleNamespace(path=tmp_path)
    log = DecisionLog(episode)
    await log.record(_action(1, "ignis", "cast", ok=True, year=150, cost=20))

    hub = OverlayHub()
    container = ServiceContainer()
    container.set("god_registry", _StubRegistry([_identity("ignis", patron_kingdom_id=7)]))
    container.set(
        "mana_ledger",
        _LedgerWithCooldowns({"ignis": 120}, {"ignis": {"major": 12}}),
    )
    first_bridge = _CountingBridge({7: "Solis"})
    container.set("bridge_port", first_bridge)
    container.set("decision_log", log)

    task = asyncio.create_task(run_god_state(container, hub, tmp_path))
    try:
        for _ in range(100):
            if hub.last_god_state is not None and hub.last_god_state.gods[0].patron_kingdom_name:
                break
            await asyncio.sleep(0.01)
        assert hub.last_god_state is not None
        god = hub.last_god_state.gods[0]
        assert god.patron_kingdom_name == "Solis"
        assert god.cooldowns == {TierName.major: 12}
        assert [a.tool for a in god.recent_actions] == ["cast"]

        # Replacing bridge_port in the container is seen by the wrapper on future calls.
        second_bridge = _CountingBridge({7: "Solis Reborn"})
        container.set("bridge_port", second_bridge)
        cache = state_module.KingdomNameCache(ttl_s=0.0)
        assert await state_module._cache_for_bridge(first_bridge).aclose() is None  # no-op check
        wrapper = bridge_module._ContainerBridge(container)
        res = await wrapper.call("aigod_meta_get", {"type": "kingdom", "id": 7})
        assert res["name"] == "Solis Reborn"
        assert len(second_bridge.calls) == 1
        await cache.aclose()
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await hub.aclose()


def test_shared_theme_and_bundled_font_are_served(tmp_path: Path) -> None:
    app = Starlette(
        routes=make_routes(
            OverlayHub(),
            static_root=overlay_static_root(),
            episodes_dir=tmp_path / "episodes",
        )
    )
    with TestClient(app) as client:
        theme = client.get("/shared/theme.css")
        font_reg = client.get("/shared/fonts/PixelifySans-Regular.woff2")
        font_bold = client.get("/shared/fonts/PixelifySans-Bold.woff2")
        ofl = client.get("/shared/fonts/OFL.txt")
        index = client.get("/overlay/index.html")
    assert theme.status_code == 200
    assert "--font-pixel" in theme.text
    assert font_reg.status_code == 200
    assert font_reg.content.startswith(b"wOF2")
    assert font_bold.status_code == 200
    assert font_bold.content.startswith(b"wOF2")
    assert ofl.status_code == 200
    assert "SIL Open Font License" in ofl.text
    assert "../shared/theme.css" in index.text
