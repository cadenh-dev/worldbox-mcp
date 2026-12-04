"""Tests for `aigod.memory.journal.service` and shutdown summarization."""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
from journal_support import make_episode, make_hub_config

import aigod.memory.journal.service as journal_service
from aigod.contracts.config import GodsFile
from aigod.core.app import build_app, discover_service_modules
from aigod.core.container import ServiceContainer
from aigod.core.testing import write_test_importance
from aigod.gods.registry import GodRegistry
from aigod.memory.journal import EpisodeFacts, JournalStore
from aigod.memory.journal.service import PRIORITY, provide


def _god_registry(monkeypatch: pytest.MonkeyPatch) -> GodRegistry:
    for idx in range(1, 6):
        monkeypatch.setenv(f"C05_S_{idx}", f"tok-{idx}")
    monkeypatch.delenv("C05_S_DISABLED", raising=False)
    gods = GodsFile.model_validate(
        {
            "god": [
                {"id": "ignis", "role": "god", "token_env": "C05_S_1", "persona": "p"},
                {"id": "narr", "role": "narrator", "token_env": "C05_S_2", "persona": "p"},
                {"id": "dir", "role": "director", "token_env": "C05_S_3", "persona": "p"},
                {"id": "watcher", "role": "observer", "token_env": "C05_S_4", "persona": "p"},
                {"id": "stopped", "role": "god", "token_env": "C05_S_5", "persona": "p"},
                {"id": "dormant", "role": "god", "token_env": "C05_S_DISABLED", "persona": "p"},
            ]
        }
    )
    registry = GodRegistry(gods)
    registry.disable("stopped")
    return registry


def test_journal_service_priority_and_discovery() -> None:
    from aigod.mcp_server import service as mcp_service
    from aigod.studio.characters import service as char_service

    assert char_service.PRIORITY < PRIORITY < mcp_service.PRIORITY
    names = [mod.__name__ for mod in discover_service_modules()]
    assert "aigod.memory.journal.service" in names


async def test_shutdown_hook_summarizes_enabled_roles_and_swallows_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = make_hub_config(tmp_path)
    episode = make_episode(
        Path(config.hub.episodes_dir),
        "shutdown-ep",
        datetime(2026, 12, 4, 10, 0, 0, tzinfo=UTC),
    )

    container = ServiceContainer()
    container.set("episode", episode)
    container.set("god_registry", _god_registry(monkeypatch))

    class FlakySummarizer:
        async def summarize(self, god_id: str, facts: EpisodeFacts) -> str:
            if god_id == "narr":
                raise RuntimeError("summarizer boom")
            return f"- Summarized {god_id} for {facts.episode_id}"

    container.set("journal_summarizer", FlakySummarizer())
    provide(container, config)

    store = container.get("journal_store")
    assert isinstance(store, JournalStore)
    assert len(container.shutdown_hooks) == 1

    await container.shutdown_hooks[0]()

    # Enabled god, narrator, director all got summary.md (narrator fell back to template).
    assert "Summarized ignis" in store.summary_text("ignis")
    assert "- A quiet age." in store.summary_text("narr")
    assert "Summarized dir" in store.summary_text("dir")

    # Observer, kill-switched, and tokenless gods did not.
    assert store.summary_text("watcher") == ""
    assert store.summary_text("stopped") == ""
    assert store.summary_text("dormant") == ""


async def test_shutdown_hook_respects_timeout_and_runs_in_app_lifespan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = make_hub_config(tmp_path)
    episode = make_episode(
        Path(config.hub.episodes_dir),
        "timeout-ep",
        datetime(2026, 12, 4, 11, 0, 0, tzinfo=UTC),
    )

    container = ServiceContainer()
    container.set("episode", episode)
    container.set("god_registry", _god_registry(monkeypatch))

    class SlowSummarizer:
        async def summarize(self, god_id: str, facts: EpisodeFacts) -> str:
            if god_id == "ignis":
                await asyncio.sleep(2.0)
                return "- Late"
            return f"- Fast {god_id} for {facts.episode_id}"

    monkeypatch.setattr(journal_service, "SHUTDOWN_TIMEOUT_S", 0.05)
    container.set("journal_summarizer", SlowSummarizer())
    provide(container, config)
    store = container.get("journal_store")
    assert isinstance(store, JournalStore)

    started = time.monotonic()
    await container.shutdown_hooks[0]()
    elapsed = time.monotonic() - started

    assert elapsed < 0.5
    assert store.summary_text("ignis") == ""

    # Also verify end-to-end Starlette lifespan integration with build_app.
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    (cfg_dir / "gods.toml").write_text(
        '[[god]]\nid = "ignis"\nrole = "god"\ntoken_env = "C05_APP_IGNIS"\npersona = "p"\n',
        encoding="utf-8",
    )
    write_test_importance(cfg_dir)
    monkeypatch.setenv("C05_APP_IGNIS", "tok-app-ignis")

    app = build_app(config, episode_slug="lifespan-ep", config_dir=cfg_dir)
    async with app.http.router.lifespan_context(app.http):
        pass
    app_store: JournalStore = app.container.get("journal_store")
    assert "## Episode " in app_store.summary_text("ignis")
