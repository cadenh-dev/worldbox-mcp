"""Tests for `world_final.json` snapshot and shutdown hook (`l03-wiki-export`)."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fakes.client import FakeBridgeClient
from fakes.fake_bridge import make_app
from fakes.world_fixture import make_world
from wiki_support import make_episode

from aigod.contracts.common import MetaType
from aigod.contracts.config import HubConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.app import discover_service_modules
from aigod.core.config import load_hub_config
from aigod.core.container import ServiceContainer
from aigod.lore.wiki.service import PRIORITY, provide, snapshot_on_shutdown
from aigod.lore.wiki.snapshot import META_TYPE_CAP, take_world_final


class _PagedMetaBridge:
    """Fake bridge serving synthetic paged MetaSummaries, optional failure, and advancing clock."""

    def __init__(
        self,
        *,
        counts: dict[str, int] | None = None,
        fail_types: set[str] | None = None,
        year: int = 42,
        on_call: Any = None,
    ) -> None:
        self.counts = counts or {}
        self.fail_types = fail_types or set()
        self.year = year
        self.on_call = on_call
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((name, dict(args)))
        if self.on_call is not None:
            self.on_call(name, args)
        if name == "aigod_world_time":
            return {"year": self.year, "game_time": 123.0, "age_id": "age_hope", "paused": False}
        if name == "aigod_meta_list":
            meta_type = args["type"]
            if meta_type in self.fail_types:
                raise HubError(HubErrorCode.INTERNAL, f"simulated failure for {meta_type}")
            total = self.counts.get(meta_type, 2)
            offset = int(args.get("offset", 0))
            limit = int(args.get("limit", 100))
            end = min(total, offset + limit)
            items = [
                {
                    "type": meta_type,
                    "id": idx + 1,
                    "name": f"{meta_type.capitalize()} {idx + 1}",
                    "population": 100 + idx,
                    "created_year": 1,
                    "color_hex": "#336699",
                }
                for idx in range(offset, end)
            ]
            return {"items": items, "has_more": end < total}
        raise AssertionError(f"unexpected bridge call: {name}")


async def test_snapshot_pages_all_types_caps_at_500_and_handles_failing_type(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    ep = make_episode(tmp_path)
    bridge = _PagedMetaBridge(
        counts={"kingdom": 150, "city": 650, "religion": 3},
        fail_types={"army"},
        year=88,
    )
    fixed_now = datetime(2026, 12, 5, 1, 2, 3, tzinfo=UTC)

    with caplog.at_level(logging.WARNING):
        out = await take_world_final(bridge, ep, now=fixed_now)

    assert out == ep.path / "world_final.json"
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["taken_wall"] == "2026-12-05T01:02:03Z"
    assert data["year"] == 88
    assert set(data["metas"]) == {m.value for m in MetaType}

    # Kingdom paged 100 + 50; city capped at 500; failing army stored as [].
    assert len(data["metas"]["kingdom"]) == 150
    assert len(data["metas"]["city"]) == META_TYPE_CAP == 500
    assert len(data["metas"]["religion"]) == 3
    assert data["metas"]["army"] == []
    assert "has_more" not in data
    assert "world_final snapshot failed for meta type army" in caplog.text

    # Confirm limit=100 paging was used.
    kingdom_calls = [
        args
        for name, args in bridge.calls
        if name == "aigod_meta_list" and args["type"] == "kingdom"
    ]
    assert kingdom_calls == [
        {"type": "kingdom", "limit": 100, "offset": 0},
        {"type": "kingdom", "limit": 100, "offset": 100},
    ]


async def test_snapshot_with_real_fake_bridge(tmp_path: Path) -> None:
    world = make_world()
    app = make_app(world, token="tok")
    ep = make_episode(tmp_path)
    async with FakeBridgeClient(app, token="tok") as client:
        out = await take_world_final(client, ep)
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["year"] == world.year
    assert len(data["metas"]["kingdom"]) == 4
    assert not list(ep.path.glob("*.tmp"))


async def test_snapshot_all_meta_types_failed_preserves_previous_snapshot(tmp_path: Path) -> None:
    ep = make_episode(tmp_path)
    # Empty results from a working bridge count as successful reads.
    target = await take_world_final(_PagedMetaBridge(counts=dict.fromkeys(MetaType, 0)), ep)
    previous = target.read_bytes()
    bridge = _PagedMetaBridge(fail_types={meta.value for meta in MetaType}, year=99)

    with pytest.raises(HubError) as error:
        await take_world_final(bridge, ep)

    assert error.value.code == HubErrorCode.BRIDGE_UNAVAILABLE
    assert target.read_bytes() == previous
    assert not list(ep.path.glob(".*.tmp"))


async def test_snapshot_atomic_write_preserves_previous_file_on_replace_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ep = make_episode(tmp_path)
    target = ep.path / "world_final.json"
    target.write_text('{"previous": true}\n', encoding="utf-8")
    bridge = _PagedMetaBridge()

    def boom_replace(src: Path, dst: Path) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("aigod.lore.wiki.snapshot.os.replace", boom_replace)
    with pytest.raises(OSError, match="disk full"):
        await take_world_final(bridge, ep)

    assert json.loads(target.read_text(encoding="utf-8")) == {"previous": True}
    assert not list(ep.path.glob(".*.tmp"))


async def test_shutdown_hook_20s_bound_with_patched_clock(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    ep = make_episode(tmp_path)
    fake_now = [0.0]

    def clock() -> float:
        return fake_now[0]

    def advance_clock(_name: str, _args: dict[str, Any]) -> None:
        fake_now[0] += 7.0

    bridge = _PagedMetaBridge(on_call=advance_clock)
    container = ServiceContainer()
    container.set("episode", ep)
    container.set("bridge_port", bridge)

    with caplog.at_level(logging.WARNING):
        result = await snapshot_on_shutdown(container, clock=clock)

    assert result is None
    assert not (ep.path / "world_final.json").exists()
    # Stopped well before fetching all 10 MetaTypes (1 world_time + 2 types = 21s >= 20s).
    assert len(bridge.calls) <= 4
    assert "timed out after 20.0s" in caplog.text


async def test_shutdown_hook_bridge_down_logs_and_writes_no_file(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    ep = make_episode(tmp_path)

    class _DownBridge:
        async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
            raise HubError(HubErrorCode.BRIDGE_UNAVAILABLE, "bridge refused connection")

    container = ServiceContainer()
    container.set("episode", ep)
    container.set("bridge_port", _DownBridge())

    with caplog.at_level(logging.INFO):
        result = await snapshot_on_shutdown(container)

    assert result is None
    assert not (ep.path / "world_final.json").exists()
    assert "skipping world_final snapshot on shutdown" in caplog.text


def test_wiki_service_priority_and_discovery() -> None:
    assert PRIORITY == 80
    names = [mod.__name__ for mod in discover_service_modules()]
    assert "aigod.lore.wiki.service" in names
    container = ServiceContainer()
    config: HubConfig = load_hub_config(Path(__file__).resolve().parents[4] / "config" / "hub.toml")
    provide(container, config)
    assert len(container.shutdown_hooks) == 1
