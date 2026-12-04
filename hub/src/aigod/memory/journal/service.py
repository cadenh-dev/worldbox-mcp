"""Provides `journal_store` and summarizes the current episode on shutdown."""

from __future__ import annotations

import asyncio
import logging

from aigod.contracts.common import Role
from aigod.contracts.config import HubConfig
from aigod.core.container import ServiceContainer
from aigod.memory.journal.store import JournalStore
from aigod.memory.journal.summary import Summarizer, TemplateSummarizer, summarize_episode

logger = logging.getLogger(__name__)

# After characters (25) and before mcp_server (30).
PRIORITY = 26

JOURNAL_ROLES: frozenset[Role] = frozenset({Role.god, Role.narrator, Role.director})
SHUTDOWN_TIMEOUT_S = 10.0


def provide(container: ServiceContainer, config: HubConfig) -> None:
    """Register `journal_store` and the best-effort shutdown summarization hook."""
    store = JournalStore(config.hub.data_dir)
    container.set("journal_store", store)
    container.add_shutdown_hook(lambda: summarize_on_shutdown(container, store))


async def summarize_on_shutdown(
    container: ServiceContainer,
    store: JournalStore,
    *,
    timeout_s: float | None = None,
) -> None:
    """Summarize the active episode for every enabled god, narrator, and director."""
    if not container.contains("episode") or not container.contains("god_registry"):
        return

    effective_timeout = SHUTDOWN_TIMEOUT_S if timeout_s is None else timeout_s
    try:
        episode = container.get("episode")
        registry = container.get("god_registry")
        targets = [
            identity.god_id
            for identity in registry.identities()
            if identity.role in JOURNAL_ROLES and registry.is_enabled(identity.god_id)
        ]
        if not targets:
            return

        summarizer: Summarizer = (
            container.get("journal_summarizer")
            if container.contains("journal_summarizer")
            else TemplateSummarizer()
        )
        await asyncio.wait_for(
            _summarize_targets(episode.path, targets, store, summarizer),
            timeout=effective_timeout,
        )
    except TimeoutError:
        logger.warning("journal shutdown summarization timed out after %.1fs", effective_timeout)
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception("journal shutdown summarization failed")


async def _summarize_targets(
    episode_dir: object,
    targets: list[str],
    store: JournalStore,
    summarizer: Summarizer,
) -> None:
    async def _run_one(god_id: str) -> None:
        try:
            await summarize_episode(str(episode_dir), god_id, store, summarizer=summarizer)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("failed to summarize episode for %s on shutdown", god_id)

    await asyncio.gather(*(_run_one(god_id) for god_id in targets))
