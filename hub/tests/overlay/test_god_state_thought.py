"""Tests for x19 `god_state.thought`, fakehub sample thought, and heads.js safety."""

from __future__ import annotations

import asyncio
import logging
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from aigod.contracts.common import Role
from aigod.contracts.config import ThoughtsConfig
from aigod.contracts.logs import ActionRecord, Via
from aigod.contracts.overlay import GodStateMessage, OverlayMessage, _Thought
from aigod.core.container import ServiceContainer
from aigod.decisions.log import DecisionLog
from aigod.overlay import bridge as bridge_module
from aigod.overlay import fakehub
from aigod.overlay import state as state_module
from aigod.overlay.bridge import run_god_state
from aigod.overlay.paths import overlay_static_root
from aigod.overlay.sink import OverlayHub
from aigod.overlay.state import build_god_state


def _identity(god_id: str, *, role: str = "god") -> SimpleNamespace:
    return SimpleNamespace(
        god_id=god_id,
        role=role,
        name=god_id.title(),
        color_hex="#E8572A" if god_id == "ignis" else "#44AAFF",
        config=SimpleNamespace(mana=SimpleNamespace(max=300 if role == "god" else 0)),
    )


class _StubRegistry:
    def __init__(self, identities: list[SimpleNamespace]) -> None:
        self._items = identities

    def identities(self) -> list[SimpleNamespace]:
        return list(self._items)

    def is_enabled(self, _god_id: str) -> bool:
        return True


class _StubLedger:
    async def balance(self, _god_id: str) -> int:
        return 100


def _action(
    seq: int,
    god_id: str,
    tool: str,
    *,
    role: Role = Role.god,
    ok: bool = True,
    intent: str | None = None,
    year: int | None = 140,
) -> ActionRecord:
    return ActionRecord(
        seq=seq,
        god_id=god_id,
        role=role,
        tool=tool,
        args={},
        intent=intent,
        ok=ok,
        cost=5 if ok else 0,
        mana_after=100,
        year=year,
        wall_time=datetime(2026, 12, 6, 12, 0, seq % 60, tzinfo=UTC),
        latency_ms=10,
        via=Via.mcp,
    )


async def test_god_state_thought_selection_rules(tmp_path: Path) -> None:
    log = DecisionLog(SimpleNamespace(path=tmp_path))
    # Newest ok with intent (seq 2) beats newer record without intent (seq 3),
    # newer failed record with intent (seq 4), and newer blank intent (seq 5).
    await log.record(_action(1, "ignis", "spawn", intent="Earlier thought", year=139))
    await log.record(_action(2, "ignis", "cast", intent="  Burn the eastern bridge.  ", year=141))
    await log.record(_action(3, "ignis", "paint", intent=None, year=142))
    await log.record(_action(4, "ignis", "start_war", ok=False, intent="Failed call", year=143))
    await log.record(_action(5, "ignis", "bless", intent="   \t  ", year=144))

    # Narrator and director get thoughts too; human is not a card.
    await log.record(_action(6, "herald", "speak", role=Role.narrator, intent="Tell the tale."))
    await log.record(_action(7, "director", "camera", role=Role.director, intent="Pan north."))
    await log.record(_action(8, "human", "cast", role=Role.human, intent="Human click."))

    registry = _StubRegistry(
        [
            _identity("ignis", role="god"),
            _identity("mira", role="god"),
            _identity("herald", role="narrator"),
            _identity("director", role="director"),
            _identity("human", role="human"),
        ]
    )
    msg = await build_god_state(registry, _StubLedger(), decision_log=log)
    OverlayMessage.model_validate(msg.model_dump())
    assert isinstance(msg.root, GodStateMessage)

    by_id = {god.god_id: god for god in msg.root.gods}
    assert "human" not in by_id
    assert by_id["ignis"].thought == _Thought(
        seq=2,
        tool="cast",
        text="Burn the eastern bridge.",
        year=141,
    )
    assert by_id["mira"].thought is None
    assert by_id["herald"].thought == _Thought(
        seq=6,
        tool="speak",
        text="Tell the tale.",
        year=140,
    )
    assert by_id["director"].thought == _Thought(
        seq=7,
        tool="camera",
        text="Pan north.",
        year=140,
    )


async def test_god_state_thought_narrator_director_and_no_human(tmp_path: Path) -> None:
    log = DecisionLog(SimpleNamespace(path=tmp_path))
    await log.record(
        _action(1, "herald", "speak", role=Role.narrator, intent="Chronicle the storm.", year=145)
    )
    await log.record(
        _action(2, "director", "camera", role=Role.director, intent="Zoom out to coast.", year=146)
    )
    await log.record(
        _action(3, "human", "cast", role=Role.human, intent="Human blessing.", year=147)
    )

    registry = _StubRegistry(
        [
            _identity("herald", role="narrator"),
            _identity("director", role="director"),
            _identity("human", role="human"),
        ]
    )
    msg = await build_god_state(registry, _StubLedger(), decision_log=log)
    OverlayMessage.model_validate(msg.model_dump())
    assert isinstance(msg.root, GodStateMessage)

    by_id = {god.god_id: god for god in msg.root.gods}
    assert set(by_id) == {"herald", "director"}
    assert by_id["herald"].role == Role.narrator
    assert by_id["herald"].thought == _Thought(
        seq=1,
        tool="speak",
        text="Chronicle the storm.",
        year=145,
    )
    assert by_id["director"].role == Role.director
    assert by_id["director"].thought == _Thought(
        seq=2,
        tool="camera",
        text="Zoom out to coast.",
        year=146,
    )


async def test_god_state_thought_only_looks_at_last_20_records(tmp_path: Path) -> None:
    log = DecisionLog(SimpleNamespace(path=tmp_path))
    await log.record(_action(1, "ignis", "cast", intent="Old forgotten thought"))
    for seq in range(2, 22):
        await log.record(_action(seq, "ignis", "paint", intent=None))

    msg = await build_god_state(
        _StubRegistry([_identity("ignis")]), _StubLedger(), decision_log=log
    )
    assert isinstance(msg.root, GodStateMessage)
    assert msg.root.gods[0].thought is None


async def test_god_state_thought_disabled_by_overlay_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = DecisionLog(SimpleNamespace(path=tmp_path))
    await log.record(_action(1, "ignis", "cast", intent="Visible when enabled."))

    registry = _StubRegistry([_identity("ignis")])
    disabled = await build_god_state(
        registry,
        _StubLedger(),
        decision_log=log,
        include_thoughts=False,
    )
    assert isinstance(disabled.root, GodStateMessage)
    assert disabled.root.gods[0].thought is None

    monkeypatch.setattr(bridge_module, "GOD_STATE_INTERVAL_S", 0.02)
    hub = OverlayHub()
    container = ServiceContainer()
    container.set("god_registry", registry)
    container.set("mana_ledger", _StubLedger())
    container.set("decision_log", log)
    container.set("thoughts_config", ThoughtsConfig(overlay=False))

    task = asyncio.create_task(run_god_state(container, hub, tmp_path))
    try:
        for _ in range(50):
            if hub.last_god_state is not None:
                break
            await asyncio.sleep(0.01)
        assert hub.last_god_state is not None
        assert hub.last_god_state.gods[0].thought is None
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await hub.aclose()


async def test_god_state_thought_lookup_error_returns_null_and_warns_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    state_module._THOUGHT_WARNINGS._warned_at.clear()
    state_module._ACTION_WARNINGS._warned_at.clear()

    class _FailingLog:
        def query(self, **_kwargs: object) -> list[ActionRecord]:
            raise RuntimeError("log offline")

    registry = _StubRegistry([_identity("ignis")])
    with caplog.at_level(logging.WARNING):
        first = await build_god_state(registry, _StubLedger(), decision_log=_FailingLog())
        second = await build_god_state(registry, _StubLedger(), decision_log=_FailingLog())

    assert isinstance(first.root, GodStateMessage)
    assert isinstance(second.root, GodStateMessage)
    assert first.root.gods[0].thought is None
    assert second.root.gods[0].thought is None
    warns = [rec for rec in caplog.records if "thought lookup failed" in rec.message]
    assert len(warns) == 1


def test_fakehub_synthesize_god_state_includes_sample_thought(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    (data_dir / "gods" / "ignis").mkdir(parents=True)
    message = fakehub.synthesize_god_state(
        data_dir,
        schedule=[],
    )
    assert message is None

    # With a replay schedule naming ignis and mira, the first god gets a sample thought.
    from aigod.contracts.overlay import SpeakStartMessage
    from aigod.overlay.replay import Scheduled

    schedule = [
        Scheduled(
            at_s=0.0,
            order=0,
            message=OverlayMessage(
                SpeakStartMessage(
                    type="speak_start",
                    cue_id="c1",
                    god_id="ignis",
                    text="Hello",
                    emotion="neutral",
                    duration_s=1.0,
                )
            ),
        ),
        Scheduled(
            at_s=1.0,
            order=1,
            message=OverlayMessage(
                SpeakStartMessage(
                    type="speak_start",
                    cue_id="c2",
                    god_id="mira",
                    text="World",
                    emotion="neutral",
                    duration_s=1.0,
                )
            ),
        ),
    ]
    synthesized = fakehub.synthesize_god_state(data_dir, schedule)
    assert synthesized is not None
    assert isinstance(synthesized.root, GodStateMessage)
    thoughts = [god.thought for god in synthesized.root.gods if god.thought is not None]
    assert len(thoughts) == 1
    assert thoughts[0].seq >= 1
    assert thoughts[0].text != ""

    without_thought = fakehub.synthesize_god_state(data_dir, schedule, include_thought=False)
    assert without_thought is not None
    assert isinstance(without_thought.root, GodStateMessage)
    assert all(god.thought is None for god in without_thought.root.gods)


def test_heads_js_uses_text_content_only_and_passes_node_check() -> None:
    root = overlay_static_root()
    heads_js = root / "overlay" / "components" / "heads.js"
    thought_seen_js = root / "overlay" / "components" / "thoughtSeen.js"
    ws_js = root / "shared" / "ws.js"

    source = heads_js.read_text(encoding="utf-8")
    assert "innerHTML" not in source
    assert "outerHTML" not in source
    assert "thoughtTextEl.textContent" in source

    thought_seen_source = thought_seen_js.read_text(encoding="utf-8")
    assert "innerHTML" not in thought_seen_source
    assert "outerHTML" not in thought_seen_source

    node = shutil.which("node")
    if node is not None:
        for path in (heads_js, thought_seen_js, ws_js):
            result = subprocess.run([node, "--check", str(path)], capture_output=True, text=True)
            assert result.returncode == 0, result.stderr
