"""Tests for `poll_open`, `poll_close`, and `poll_status` tools, roles, and overlay JS."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from aigod.audience.voting.manager import PollManager
from aigod.contracts.common import Role
from aigod.contracts.config import GodConfig, GodsFile
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.logs import Via
from aigod.contracts.overlay import ClearMessage, OverlayMessage, PollMessage
from aigod.core.config import load_balance, load_importance
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode, JsonlWriter
from aigod.core.testing import FixedClock, make_test_config_dir
from aigod.decisions.log import DecisionLog
from aigod.events.bus import InMemoryEventBus
from aigod.gods.permissions import can_use
from aigod.gods.registry import DASHBOARD_TOKEN_ENV, GodRegistry
from aigod.mana.ledger import ManaLedger
from aigod.mcp_server.pipeline import ToolPipeline
from aigod.tools import load_all

OPEN_ARGS = {
    "question": "What should happen?",
    "options": [
        {"label": "Bless", "tool": "cast", "args": {"power_id": "bless", "x": 10, "y": 10}},
        {"label": "Rain", "tool": "cast", "args": {"power_id": "rain", "x": 12, "y": 12}},
    ],
    "duration_s": 30,
}


def _setup_container(
    tmp_path: Path, bridge: Any, config_dir: Path, *, with_manager: bool = True
) -> tuple[ServiceContainer, GodRegistry, ToolPipeline]:
    cfg_dir = make_test_config_dir(tmp_path)
    balance = load_balance(config_dir / "balance.toml")
    importance = load_importance(cfg_dir / "importance.toml")
    gods = GodsFile(
        god=[
            GodConfig(id="ignis", role=Role.god, token_env="T_GOD", persona="p"),
            GodConfig(id="dir", role=Role.director, token_env="T_DIR", persona="p"),
            GodConfig(id="nar", role=Role.narrator, token_env="T_NAR", persona="p"),
            GodConfig(id="obs", role=Role.observer, token_env="T_OBS", persona="p"),
        ]
    )
    registry = GodRegistry(
        gods,
        environ={
            "T_GOD": "tok-god",
            "T_DIR": "tok-dir",
            "T_NAR": "tok-nar",
            "T_OBS": "tok-obs",
            DASHBOARD_TOKEN_ENV: "tok-human",
        },
    )
    clock = FixedClock(datetime(2026, 12, 5, tzinfo=UTC))
    episode = Episode.create(tmp_path / "episodes", "poll-tools", now=clock.now_wall())
    ep_dir = episode.path
    bus = InMemoryEventBus(episode, importance, clock_of=lambda: clock)
    ledger = ManaLedger(
        balance,
        registry,
        audience_pool=balance.audience,
        writer=JsonlWriter(ep_dir / "mana.jsonl"),
        bus=bus,
        clock=clock,
    )
    container = ServiceContainer()
    container.set("episode", episode)
    container.set("clock", clock)
    container.set("bridge_port", bridge)
    container.set("event_bus", bus)
    container.set("god_registry", registry)
    container.set("tool_registry", load_all())
    container.set("mana_ledger", ledger)
    container.set("decision_log", DecisionLog(episode))
    pipeline = ToolPipeline(container)
    container.set("tool_pipeline", pipeline)
    if with_manager:
        container.set("poll_manager", PollManager(container))
    return container, registry, pipeline


async def test_poll_tools_role_matrix_and_audience_denial(
    tmp_path: Path, bridge: Any, config_dir: Path
) -> None:
    container, registry, pipeline = _setup_container(tmp_path, bridge, config_dir)
    manager: PollManager = container.get("poll_manager")
    try:
        # god, narrator, observer get FORBIDDEN_ROLE for poll_open and poll_close
        for god_id in ("ignis", "nar", "obs"):
            identity = registry.get(god_id)
            for tool, args in (("poll_open", OPEN_ARGS), ("poll_close", {})):
                with pytest.raises(HubError) as exc:
                    await pipeline.call(identity, tool, args, Via.mcp)
                assert exc.value.code is HubErrorCode.FORBIDDEN_ROLE

        # audience identity may call none of the three
        audience = registry.audience_identity()
        for tool, args in (("poll_open", OPEN_ARGS), ("poll_close", {}), ("poll_status", {})):
            spec = container.get("tool_registry").get(tool)
            assert can_use(Role.audience, spec) is False
            with pytest.raises(HubError) as exc:
                await pipeline.call(audience, tool, args, Via.runner)
            assert exc.value.code is HubErrorCode.FORBIDDEN_ROLE

        # director and human can open and close; all configured roles can read poll_status
        director = registry.get("dir")
        human = registry.human_identity()
        assert human is not None

        opened = await pipeline.call(director, "poll_open", OPEN_ARGS, Via.mcp)
        assert opened.data["poll_id"] == "poll-1"

        for identity in (
            registry.get("ignis"),
            director,
            registry.get("nar"),
            registry.get("obs"),
            human,
        ):
            status = await pipeline.call(identity, "poll_status", {}, Via.mcp)
            assert status.data["active"] is True
            assert status.data["poll"]["poll_id"] == "poll-1"

        closed = await pipeline.call(human, "poll_close", {}, Via.dashboard)
        assert closed.data["state"] == "closed"
        status_after = await pipeline.call(director, "poll_status", {}, Via.mcp)
        assert status_after.data["active"] is False
        assert status_after.data["poll"]["poll_id"] == "poll-1"
    finally:
        await manager.aclose()


async def test_poll_tools_return_not_found_when_service_is_absent(
    tmp_path: Path, bridge: Any, config_dir: Path
) -> None:
    _container, registry, pipeline = _setup_container(
        tmp_path, bridge, config_dir, with_manager=False
    )
    director = registry.get("dir")
    for tool, args in (("poll_open", OPEN_ARGS), ("poll_close", {}), ("poll_status", {})):
        with pytest.raises(HubError) as exc:
            await pipeline.call(director, tool, args, Via.mcp)
        assert exc.value.code is HubErrorCode.NOT_FOUND
        assert "polls are not running" in exc.value.message


def test_poll_overlay_contracts_and_js_page_safety(repo_root: Path) -> None:
    poll = OverlayMessage.model_validate(
        {
            "type": "poll",
            "poll_id": "poll-1",
            "question": "Pick one",
            "state": "open",
            "options": [
                {"index": 1, "label": "One", "votes": 2},
                {"index": 2, "label": "Two", "votes": 3},
            ],
            "total_votes": 5,
            "seconds_left": 15.0,
        }
    )
    assert isinstance(poll.root, PollMessage)
    assert OverlayMessage.model_validate_json(poll.model_dump_json()) == poll

    clear = ClearMessage.model_validate_json(json.dumps({"type": "clear", "what": "poll"}))
    assert clear.what.value == "poll"

    poll_js = (repo_root / "overlay" / "overlay" / "components" / "poll.js").read_text(
        encoding="utf-8"
    )
    assert "innerHTML" not in poll_js
    assert "outerHTML" not in poll_js
    assert "insertAdjacentHTML" not in poll_js
    assert "export function mount(" in poll_js
