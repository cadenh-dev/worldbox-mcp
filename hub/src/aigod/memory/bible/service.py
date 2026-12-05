"""Provides `bible_store` and appends important events to the bible's `history.md`."""

from __future__ import annotations

import asyncio
import logging
import re

from aigod.contracts.config import HubConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode
from aigod.memory.bible.store import BibleStore, clean_lore_text

logger = logging.getLogger(__name__)

# After the journal (26) and before the MCP server (30).
PRIORITY = 27

HISTORY_SECTION = "history"
MIN_IMPORTANCE = 80
MAX_LINES_PER_EPISODE = 200

_EPISODE_HEADING_RE = re.compile(r"^## Episode (\S+)$")


def provide(container: ServiceContainer, config: HubConfig) -> None:
    """Register `bible_store` and the history event-logger background task."""
    store = BibleStore(config.hub.data_dir)
    container.set("bible_store", store)

    async def bible_history() -> None:
        await run_bible_history(container)

    container.add_task(bible_history)


async def run_bible_history(container: ServiceContainer) -> None:
    """Follow `event_bus` and log important events when the ports exist."""
    if not container.contains("event_bus") or not container.contains("episode"):
        return
    if not container.contains("bible_store"):
        return
    try:
        await follow_important_events(
            container.get("event_bus"),
            container.get("bible_store"),
            container.get("episode"),
        )
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception("bible history logger stopped")


async def follow_important_events(
    bus: object,
    store: BibleStore,
    episode: Episode,
    *,
    min_importance: int = MIN_IMPORTANCE,
    max_lines_per_episode: int = MAX_LINES_PER_EPISODE,
) -> None:
    """Append each event with `importance >= min_importance` to `history.md`.

    Lines look like `- Y<year>: <text>` under a `## Episode <episode_id>` heading
    written once per episode. Dedupe by `seq` within the episode; written lines are
    rebuilt from the episode's section first, so a restart does not duplicate them.
    At most `max_lines_per_episode` lines per episode; past the cap, or when the
    section is full, the logger stops and logs once.
    """
    episode_id = episode.record.episode_id
    written_lines, line_count = _scan_episode_section(store, episode_id)
    seen_seqs: set[int] = set()

    subscribe = getattr(bus, "subscribe", None)
    if not callable(subscribe):
        return
    stream = subscribe(lambda event: getattr(event, "importance", 0) >= min_importance)
    stopped = False
    try:
        async for event in stream:
            if stopped:
                continue
            seq = getattr(event, "seq", None)
            text = str(getattr(event, "text", "")).strip()
            if not text:
                continue
            if seq is not None and seq in seen_seqs:
                continue
            line = f"- Y{getattr(event, 'year', 0)}: {clean_lore_text(text)}"
            if line in written_lines:
                if seq is not None:
                    seen_seqs.add(seq)
                continue
            if line_count >= max_lines_per_episode:
                logger.warning(
                    "bible history: episode %s reached the %d-line cap; stopping",
                    episode_id,
                    max_lines_per_episode,
                )
                stopped = True
                continue
            try:
                await store.append_history_line(episode_id, line)
            except HubError as exc:
                if exc.code == HubErrorCode.BAD_ARGS:
                    logger.warning(
                        "bible history: %s; stopping the logger for episode %s",
                        exc.message,
                        episode_id,
                    )
                    stopped = True
                    continue
                raise
            written_lines.add(line)
            if seq is not None:
                seen_seqs.add(seq)
            line_count += 1
    finally:
        aclose = getattr(stream, "aclose", None)
        if callable(aclose):
            await aclose()


def _scan_episode_section(store: BibleStore, episode_id: str) -> tuple[set[str], int]:
    """Return `(written bullet lines, their count)` from the episode's section.

    A seq counts as seen when its rendered line is already present, because events
    are immutable per seq within an episode.
    """
    content = store.read_section(HISTORY_SECTION)
    in_section = False
    bullets: list[str] = []
    for raw_line in content.split("\n"):
        stripped = raw_line.rstrip("\r").strip()
        heading = _EPISODE_HEADING_RE.fullmatch(stripped)
        if heading is not None:
            in_section = heading.group(1) == episode_id
            continue
        if in_section and stripped.startswith("- "):
            bullets.append(stripped)
    return set(bullets), len(bullets)
