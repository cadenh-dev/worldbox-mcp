"""Tests for o08 god_state fields (patron kingdom, cooldowns, recent actions) and static assets."""

from __future__ import annotations

import asyncio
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
from aigod.overlay.bridge import run_god_state
from aigod.overlay.paths import overlay_static_root
from aigod.overlay.routes import make_routes
from aigod.overlay.sink import OverlayHub
from aigod.overlay.state import (
    KingdomNameCache,
    RecentActionsBuffer,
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
    def __init__(self, items: list[dict[str, object]], *, fail: bool = False) -> None:
        self.items = items
        self.fail = fail
        self.calls: list[tuple[str, dict[str, object]]] = []

    async def call(self, name: str, args: dict[str, object]) -> dict[str, object]:
        self.calls.append((name, dict(args)))
        if self.fail:
            raise RuntimeError("bridge unavailable")
        return {"items": list(self.items), "has_more": False}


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


async def test_kingdom_name_cache_limits_bridge_reads_per_interval() -> None:
    now = 10.0
    cache = KingdomNameCache(ttl_s=2.0, monotonic=lambda: now)
    bridge = _CountingBridge([{"id": 1, "name": "Aletalda"}, {"id": 2, "name": "Vaelorin"}])
    registry = _StubRegistry(
        [
            _identity("ignis", patron_kingdom_id=1),
            _identity("mira", patron_kingdom_id=2),
        ]
    )
    ledger = _LedgerWithCooldowns({"ignis": 100, "mira": 200}, {})

    first = await build_god_state(registry, ledger, None, bridge=bridge, kingdom_cache=cache)
    assert isinstance(first.root, GodStateMessage)
    assert [g.patron_kingdom_name for g in first.root.gods] == ["Aletalda", "Vaelorin"]
    assert len(bridge.calls) == 1
    assert bridge.calls[0][0] == "aigod_meta_list"

    # Second call within the same 2s interval uses cached names with zero bridge calls.
    now = 11.5
    second = await build_god_state(registry, ledger, None, bridge=bridge, kingdom_cache=cache)
    assert isinstance(second.root, GodStateMessage)
    assert [g.patron_kingdom_name for g in second.root.gods] == ["Aletalda", "Vaelorin"]
    assert len(bridge.calls) == 1

    # Next interval refreshes once.
    now = 12.1
    bridge.items = [{"id": 1, "name": "New Aletalda"}]
    third = await build_god_state(registry, ledger, None, bridge=bridge, kingdom_cache=cache)
    assert isinstance(third.root, GodStateMessage)
    assert [g.patron_kingdom_name for g in third.root.gods] == ["New Aletalda", None]
    assert len(bridge.calls) == 2

    # Bridge failure clears stale names gracefully and still respects interval throttling.
    now = 14.5
    bridge.fail = True
    fourth = await build_god_state(registry, ledger, None, bridge=bridge, kingdom_cache=cache)
    assert isinstance(fourth.root, GodStateMessage)
    assert [g.patron_kingdom_name for g in fourth.root.gods] == [None, None]
    assert len(bridge.calls) == 3

    now = 15.0
    await build_god_state(registry, ledger, None, bridge=bridge, kingdom_cache=cache)
    assert len(bridge.calls) == 3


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


async def test_god_state_recent_actions_newest_first_cap_and_empty_god(tmp_path: Path) -> None:
    episode = SimpleNamespace(path=tmp_path)
    log = DecisionLog(episode)
    await log.record(_action(1, "ignis", "spawn", ok=True, year=138, cost=5))
    await log.record(_action(2, "ignis", "paint", ok=True, year=139, cost=5))
    await log.record(_action(3, "other", "cast", ok=True, year=139, cost=50))
    await log.record(_action(4, "ignis", "start_war", ok=False, year=140, cost=0))
    await log.record(_action(5, "ignis", "cast", ok=True, year=141, cost=50))

    registry = _StubRegistry([_identity("ignis"), _identity("mira")])
    ledger = _LedgerWithCooldowns({"ignis": 100, "mira": 100}, {})
    buffer = RecentActionsBuffer()

    first = await build_god_state(registry, ledger, None, decision_log=log, action_buffer=buffer)
    assert isinstance(first.root, GodStateMessage)
    by_id = {god.god_id: god for god in first.root.gods}
    assert [a.model_dump() for a in by_id["ignis"].recent_actions] == [
        {"tool": "cast", "ok": True, "year": 141, "cost": 50},
        {"tool": "start_war", "ok": False, "year": 140, "cost": 0},
        {"tool": "paint", "ok": True, "year": 139, "cost": 5},
    ]
    assert by_id["mira"].recent_actions == []

    # Incremental update picks up only seq > 5 without scanning earlier records.
    await log.record(_action(6, "ignis", "rename", ok=True, year=142, cost=5))
    seen_after_seqs: list[int | None] = []
    orig_query = log.query

    def spy_query(god_id=None, after_seq=None, limit=50):
        seen_after_seqs.append(after_seq)
        return orig_query(god_id=god_id, after_seq=after_seq, limit=limit)

    log.query = spy_query  # type: ignore[method-assign]
    second = await build_god_state(registry, ledger, None, decision_log=log, action_buffer=buffer)
    assert isinstance(second.root, GodStateMessage)
    by_id2 = {god.god_id: god for god in second.root.gods}
    assert seen_after_seqs == [5, None]
    assert [a.tool for a in by_id2["ignis"].recent_actions] == ["rename", "cast", "start_war"]


async def test_run_god_state_wires_bridge_and_decision_log(tmp_path: Path) -> None:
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
    container.set("bridge_port", _CountingBridge([{"id": 7, "name": "Solis"}]))
    container.set("decision_log", log)

    task = asyncio.create_task(run_god_state(container, hub, tmp_path))
    try:
        for _ in range(50):
            if hub.last_god_state is not None:
                break
            await asyncio.sleep(0.02)
        assert hub.last_god_state is not None
        god = hub.last_god_state.gods[0]
        assert god.patron_kingdom_name == "Solis"
        assert god.cooldowns == {TierName.major: 12}
        assert [a.tool for a in god.recent_actions] == ["cast"]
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
