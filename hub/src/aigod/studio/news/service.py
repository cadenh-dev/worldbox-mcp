"""News segment service: triggers a periodic WorldBox Nightly News bulletin."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections import deque
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

from aigod.contracts.common import Emotion, Role
from aigod.contracts.config import HubConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Event
from aigod.contracts.overlay import OverlayMessage, TitleCardMessage, TitleStyle
from aigod.contracts.ports import Clock, EventBus, OverlaySink
from aigod.contracts.studio import SpeechRequest
from aigod.core.container import ServiceContainer
from aigod.studio.news.bulletin import NewsWriter, build_bulletin_lines, pick_headlines

logger = logging.getLogger(__name__)

# Runs after speech (35).
PRIORITY = 40

NEWS_EVERY_YEARS = 10
MIN_GAP_S = 120.0
MAX_BUFFER_EVENTS = 500
TITLE_CARD_DURATION_S = 4.0
MAX_ENQUEUE_RETRIES = 3
DEFAULT_RATE_LIMIT_S = 8.0


def _find_narrator_id(container: ServiceContainer) -> str | None:
    if not container.contains("god_registry"):
        return None
    registry = container.get("god_registry")
    for identity in registry.identities():
        if getattr(identity, "role", None) == Role.narrator and registry.is_enabled(
            identity.god_id
        ):
            return identity.god_id
    return None


class NewsService:
    """Consumes hub events and queues a narrator news bulletin every 10 in-game years."""

    def __init__(
        self,
        *,
        event_bus: EventBus,
        speech_queue: Any,
        clock: Clock,
        narrator_id: str,
        overlay_sink: OverlaySink | None = None,
        writer: NewsWriter | None = None,
        rate_limit_s: float = DEFAULT_RATE_LIMIT_S,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._event_bus = event_bus
        self._speech_queue = speech_queue
        self._clock = clock
        self._narrator_id = narrator_id
        self._overlay_sink = overlay_sink
        self._writer = writer
        self._rate_limit_s = float(rate_limit_s)
        self._sleep = sleep

        self._buffer: deque[Event] = deque(maxlen=MAX_BUFFER_EVENTS)
        self._last_decade: int | None = None
        self._last_bulletin_at: datetime | None = None
        self._bulletin_task: asyncio.Task[None] | None = None

    @property
    def buffer_size(self) -> int:
        """Current number of buffered events awaiting the next bulletin."""
        return len(self._buffer)

    async def run(self) -> None:
        """Follow the event bus until it closes or this task is cancelled."""
        subscription = self._event_bus.subscribe()
        cancelled = False
        try:
            if hasattr(subscription, "aclose"):
                async with contextlib.aclosing(subscription) as stream:
                    async for event in stream:
                        self._on_event(event)
            else:
                async for event in subscription:
                    self._on_event(event)
        except asyncio.CancelledError:
            cancelled = True
            raise
        finally:
            if self._bulletin_task is not None:
                if cancelled and not self._bulletin_task.done():
                    self._bulletin_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await self._bulletin_task

    def _on_event(self, event: Event) -> None:
        self._buffer.append(event)
        if event.year <= 0:
            return

        decade = event.year // NEWS_EVERY_YEARS
        if self._last_decade is None:
            self._last_decade = decade
            return

        if decade <= self._last_decade:
            return

        if self._bulletin_task is not None and not self._bulletin_task.done():
            return

        now = self._clock.now_wall()
        if (
            self._last_bulletin_at is not None
            and (now - self._last_bulletin_at).total_seconds() < MIN_GAP_S
        ):
            return

        headlines = pick_headlines(self._buffer)
        if not headlines:
            return

        boundary_year = decade * NEWS_EVERY_YEARS
        self._buffer.clear()
        self._last_decade = decade
        self._last_bulletin_at = now
        self._bulletin_task = asyncio.create_task(self._deliver_bulletin(boundary_year, headlines))

    async def _deliver_bulletin(self, boundary_year: int, headlines: list[Event]) -> None:
        lines = build_bulletin_lines(boundary_year, headlines, writer=self._writer)
        if not lines:
            return

        if self._overlay_sink is not None:
            card = OverlayMessage(
                TitleCardMessage(
                    type="title_card",
                    title="WorldBox Nightly News",
                    subtitle=f"Year {boundary_year}",
                    duration_s=TITLE_CARD_DURATION_S,
                    style=TitleStyle.chapter,
                )
            )
            try:
                await self._overlay_sink.send(card)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("news title_card send failed")

        for line in lines:
            if not await self._enqueue_with_retry(line):
                return

    async def _enqueue_with_retry(self, text: str) -> bool:
        request = SpeechRequest(text=text, emotion=Emotion.neutral)
        for attempt in range(MAX_ENQUEUE_RETRIES + 1):
            try:
                await self._speech_queue.enqueue(self._narrator_id, request)
                return True
            except asyncio.CancelledError:
                raise
            except HubError as exc:
                if exc.code == HubErrorCode.RATE_LIMITED and attempt < MAX_ENQUEUE_RETRIES:
                    await self._sleep(self._rate_limit_wait_s(exc))
                    continue
                logger.warning("news speech enqueue stopped: %s", exc)
                return False
            except Exception:
                logger.exception("news speech enqueue failed")
                return False
        return False

    def _rate_limit_wait_s(self, exc: HubError) -> float:
        retry_after = exc.detail.get("retry_after_s")
        if isinstance(retry_after, (int, float)) and not isinstance(retry_after, bool):
            if retry_after > 0:
                return float(retry_after)
        value = getattr(self._speech_queue, "rate_limit_s", None)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
            return float(value)
        # A queue that is not a `SpeechQueue` (a test double) may only carry the old name.
        value = getattr(self._speech_queue, "_rate_limit_s", None)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
            return float(value)
        return self._rate_limit_s


def provide(container: ServiceContainer, config: HubConfig) -> None:
    """Schedule the news segment task when event bus, speech queue, and narrator exist."""
    del config

    async def follow_news() -> None:
        missing: list[str] = []
        if not container.contains("event_bus"):
            missing.append("event_bus")
        if not container.contains("speech_queue"):
            missing.append("speech_queue")
        if not container.contains("clock"):
            missing.append("clock")
        narrator_id = _find_narrator_id(container)
        if narrator_id is None:
            missing.append("narrator")

        if missing:
            logger.info("news service inactive: missing %s", ", ".join(missing))
            return

        overlay_sink = container.get("overlay_sink") if container.contains("overlay_sink") else None
        service = NewsService(
            event_bus=container.get("event_bus"),
            speech_queue=container.get("speech_queue"),
            clock=container.get("clock"),
            narrator_id=narrator_id,
            overlay_sink=overlay_sink,
        )
        await service.run()

    container.add_task(follow_news)
