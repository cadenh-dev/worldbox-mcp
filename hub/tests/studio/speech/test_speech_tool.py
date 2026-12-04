"""Tests for the `speak` tool, role permissions, service wiring, and pipeline validation."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fakes.client import FakeBridgeClient
from speech_support import FakeOverlaySink, FakeSpeechEventBus, SpyTtsEngine, make_speech_hub_config

from aigod.contracts.common import Role
from aigod.contracts.config import GodConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.overlay import SpeakEndMessage, SpeakStartMessage
from aigod.core.app import build_app
from aigod.core.testing import TEST_DASHBOARD_TOKEN_ENV, FixedClock, write_test_importance
from aigod.gods.registry import GodIdentity, GodRegistry
from aigod.mcp_server.pipeline import ToolPipeline
from aigod.tools import load_all
from aigod.tools.speech import speak


def _build_registry_with_all_roles(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> GodRegistry:
    cfg = tmp_path / "gods.toml"
    cfg.write_text(
        "\n".join(
            [
                '[[god]]\nid = "ignis"\nrole = "god"\ntoken_env = "T_GOD"\npersona = "fire"',
                '[[god]]\nid = "scribe"\nrole = "narrator"\ntoken_env = "T_NAR"\npersona = "lore"',
                '[[god]]\nid = "cam"\nrole = "director"\ntoken_env = "T_DIR"\npersona = "film"',
                '[[god]]\nid = "obs"\nrole = "observer"\ntoken_env = "T_OBS"\npersona = "watch"',
            ]
        ),
        encoding="utf-8",
    )
    for key, val in (
        ("T_GOD", "tok-g"),
        ("T_NAR", "tok-n"),
        ("T_DIR", "tok-d"),
        ("T_OBS", "tok-o"),
        (TEST_DASHBOARD_TOKEN_ENV, "tok-h"),
    ):
        monkeypatch.setenv(key, val)
    from aigod.core.config import load_gods

    return GodRegistry(load_gods(cfg))


def test_load_all_registers_speak_for_allowed_roles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool_reg = load_all()
    spec = tool_reg.get("speak")
    assert spec.group == "speech"
    assert spec.acting is False
    assert spec.price_key is None
    assert spec.handler is speak

    god_reg = _build_registry_with_all_roles(tmp_path, monkeypatch)
    for gid in ("ignis", "scribe", "cam"):
        assert "speak" in {s.name for s in tool_reg.list_for(god_reg.get(gid))}
    assert "speak" in {s.name for s in tool_reg.list_for(god_reg.human_identity())}
    assert "speak" not in {s.name for s in tool_reg.list_for(god_reg.get("obs"))}


async def test_speak_tool_through_pipeline_and_service_wiring(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bridge: FakeBridgeClient,
) -> None:
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir()
    write_test_importance(cfg_dir)
    (cfg_dir / "gods.toml").write_text(
        "\n".join(
            [
                '[[god]]\nid = "ignis"\nrole = "god"\ntoken_env = "SP_GOD"\npersona = "fire"',
                '[[god]]\nid = "scribe"\nrole = "narrator"\ntoken_env = "SP_NAR"\npersona = "lore"',
                '[[god]]\nid = "cam"\nrole = "director"\ntoken_env = "SP_DIR"\npersona = "film"',
                '[[god]]\nid = "obs"\nrole = "observer"\ntoken_env = "SP_OBS"\npersona = "watch"',
            ]
        ),
        encoding="utf-8",
    )
    for key, val in (
        ("SP_GOD", "t-god"),
        ("SP_NAR", "t-nar"),
        ("SP_DIR", "t-dir"),
        ("SP_OBS", "t-obs"),
        (TEST_DASHBOARD_TOKEN_ENV, "t-human"),
    ):
        monkeypatch.setenv(key, val)

    app = build_app(
        make_speech_hub_config(tmp_path, tts_engine="null"),
        episode_slug="tool-test",
        config_dir=cfg_dir,
    )
    app.container.set("bridge_port", bridge)
    overlay = FakeOverlaySink()
    bus = FakeSpeechEventBus()
    app.container.set("overlay_sink", overlay)
    app.container.set("event_bus", bus)
    clock = FixedClock(datetime(2026, 12, 4, 12, 0, 0, tzinfo=UTC), rec=5.0)
    app.container.set("clock", clock)

    # Swap in a spy TTS engine on speech_queue so tests do not wait for real audio time.
    spy_engine = SpyTtsEngine(tmp_path / "spy_tts", duration_s=0.3)
    from aigod.studio.speech import SpeechQueue

    async def fast_sleep(_s: float) -> None:
        await asyncio.sleep(0)

    queue = SpeechQueue(
        engine=spy_engine,
        clock=clock,
        episode=app.container.get("episode"),
        engine_name="null",
        container=app.container,
        sleep=fast_sleep,
    )
    app.container.set("speech_queue", queue)

    # Wire a fake mana ledger to verify `speak` is free and never touches mana.
    class FailOnSpendLedger:
        def price(self, *_a: Any, **_kw: Any) -> int:
            raise AssertionError("speak must not query mana price")

        async def reserve(self, *_a: Any, **_kw: Any) -> str:
            raise AssertionError("speak must not reserve mana")

    app.container.set("mana_ledger", FailOnSpendLedger())

    god_reg: GodRegistry = app.container.get("god_registry")
    pipeline: ToolPipeline = app.container.get("tool_pipeline")

    # > 280 chars rejected by SpeechRequest before synthesis or rate limiting.
    with pytest.raises(HubError) as bad_exc:
        await pipeline.call(god_reg.get("ignis"), "speak", {"text": "x" * 281}, via="mcp")
    assert bad_exc.value.code == HubErrorCode.BAD_ARGS
    assert spy_engine.synth_calls == []

    # Observer is denied.
    with pytest.raises(HubError) as forbid_exc:
        await pipeline.call(god_reg.get("obs"), "speak", {"text": "Cannot speak."}, via="mcp")
    assert forbid_exc.value.code == HubErrorCode.FORBIDDEN_ROLE

    worker = asyncio.create_task(queue.run())
    try:
        r_god = await pipeline.call(
            god_reg.get("ignis"),
            "speak",
            {"text": "**Behold** the mountain!", "emotion": "angry"},
            via="mcp",
        )
        assert r_god.data["queued"] is True
        assert r_god.data["text"] == "Behold the mountain!"

        await pipeline.call(god_reg.get("scribe"), "speak", {"text": "A tale begins."}, via="mcp")
        await pipeline.call(god_reg.get("cam"), "speak", {"text": "Panning north."}, via="mcp")
        await pipeline.call(
            god_reg.human_identity(), "speak", {"text": "Human here."}, via="dashboard"
        )
        await queue.drain()
    finally:
        worker.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await worker
        await bridge.aclose()

    assert len(spy_engine.synth_calls) == 4
    assert [type(m.root) for m in overlay.messages] == [
        SpeakStartMessage,
        SpeakEndMessage,
        SpeakStartMessage,
        SpeakEndMessage,
        SpeakStartMessage,
        SpeakEndMessage,
        SpeakStartMessage,
        SpeakEndMessage,
    ]
    assert len(bus.events) == 4


def test_speech_service_registers_null_tts_engine_and_speech_queue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir()
    write_test_importance(cfg_dir)
    (cfg_dir / "gods.toml").write_text(
        '[[god]]\nid = "ignis"\nrole = "god"\ntoken_env = "SP_S_GOD"\npersona = "fire"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("SP_S_GOD", "t-s-god")
    monkeypatch.setenv(TEST_DASHBOARD_TOKEN_ENV, "t-s-human")

    app = build_app(
        make_speech_hub_config(tmp_path, tts_engine="null"),
        episode_slug="svc",
        config_dir=cfg_dir,
    )
    assert app.container.contains("tts_engine")
    assert app.container.contains("speech_queue")
    assert app.container.get("tts_engine").engine_name == "null"


async def test_speak_raises_internal_when_queue_missing(tmp_path: Path) -> None:
    from aigod.contracts.studio import SpeechRequest
    from aigod.core.container import ServiceContainer
    from aigod.core.episode import Episode
    from aigod.tools._registry import ToolContext

    episode = Episode.create(tmp_path / "episodes", "missing-q")
    clock = FixedClock(datetime(2026, 12, 4, 12, 0, 0, tzinfo=UTC), rec=0.0)
    identity = GodIdentity(
        god_id="ignis",
        role=Role.god,
        patron_kingdom_id=None,
        config=GodConfig(id="ignis", role=Role.god, token_env="X", persona="fire"),
    )
    ctx = ToolContext(
        god=identity,
        container=ServiceContainer(),
        episode=episode,
        clock=clock,
        bridge=None,  # type: ignore[arg-type]
    )
    with pytest.raises(HubError) as exc:
        await speak(ctx, SpeechRequest(text="Hello"))
    assert exc.value.code == HubErrorCode.INTERNAL


async def test_hub_warmup_failure_logs_once_and_rejects_speak_calls(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir()
    write_test_importance(cfg_dir)
    (cfg_dir / "gods.toml").write_text(
        '[[god]]\nid = "ignis"\nrole = "god"\ntoken_env = "SP_W_GOD"\npersona = "fire"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("SP_W_GOD", "t-w-god")
    monkeypatch.setenv(TEST_DASHBOARD_TOKEN_ENV, "t-w-human")

    failing_engine = SpyTtsEngine(
        tmp_path / "tts_fail",
        engine_name="piper",
        warmup_error=HubError(HubErrorCode.INTERNAL, "missing\nmodel\tweights"),
    )
    monkeypatch.setattr(
        "aigod.studio.speech.service.create_tts_engine",
        lambda *_args, **_kwargs: failing_engine,
    )

    caplog.set_level(logging.ERROR)
    app = build_app(
        make_speech_hub_config(tmp_path, tts_engine="piper"),
        episode_slug="warmup-fail",
        config_dir=cfg_dir,
    )
    god_reg: GodRegistry = app.container.get("god_registry")
    pipeline: ToolPipeline = app.container.get("tool_pipeline")
    queue = app.container.get("speech_queue")

    async with app.http.router.lifespan_context(app.http):
        for _ in range(10):
            await asyncio.sleep(0)
            if failing_engine.warmup_calls >= 1:
                break
        assert failing_engine.warmup_calls == 1
        assert queue.warmed_up is False
        assert queue.pending == 0

        with pytest.raises(HubError) as exc:
            await pipeline.call(god_reg.get("ignis"), "speak", {"text": "Hello?"}, via="mcp")
        assert exc.value.code == HubErrorCode.INTERNAL
        assert exc.value.message == "TTS unavailable: missing model weights"
        assert queue.pending == 0

    tts_errors = [
        record
        for record in caplog.records
        if record.levelno == logging.ERROR and "TTS warmup failed" in record.getMessage()
    ]
    assert len(tts_errors) == 1
    assert not any("background task crashed" in r.getMessage() for r in caplog.records)


async def test_speech_service_registers_aclose_shutdown_hook(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from aigod.contracts.studio import SpeechRequest

    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir()
    write_test_importance(cfg_dir)
    (cfg_dir / "gods.toml").write_text(
        '[[god]]\nid = "ignis"\nrole = "god"\ntoken_env = "SP_C_GOD"\npersona = "fire"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("SP_C_GOD", "t-c-god")
    monkeypatch.setenv(TEST_DASHBOARD_TOKEN_ENV, "t-c-human")

    app = build_app(
        make_speech_hub_config(tmp_path, tts_engine="null"),
        episode_slug="shutdown-hook",
        config_dir=cfg_dir,
    )
    queue = app.container.get("speech_queue")
    assert queue.aclose in app.container.shutdown_hooks

    async with app.http.router.lifespan_context(app.http):
        for _ in range(10):
            await asyncio.sleep(0)
            if queue.warmed_up:
                break
        assert queue.warmed_up is True

    with pytest.raises(HubError) as exc:
        await queue.enqueue("ignis", SpeechRequest(text="After shutdown."))
    assert exc.value.code == HubErrorCode.INTERNAL
