"""In-game thought bubbles service: mirrors acting-tool intents to `aigod_marker_show`."""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
import time
from collections import deque
from collections.abc import Callable, Collection, Mapping, Sequence
from typing import Any

from pydantic import ValidationError

from aigod.contracts.common import Role
from aigod.contracts.config import HubConfig
from aigod.contracts.errors import HubError
from aigod.contracts.events import Event, HubEventType
from aigod.contracts.logs import ActionRecord
from aigod.contracts.ports import BridgePort, EventBus
from aigod.core.container import ServiceContainer

logger = logging.getLogger(__name__)

# Runs after speech (35) and news (40).
PRIORITY = 45

THOUGHT_QUERY_LIMIT = 128
MAX_HANDLED_SEQS = 256
BUBBLE_MAX_TEXT = 120
DEFAULT_SPEAKER_COLOR = "#FFFFFF"
_WARN_THROTTLE_S = 60.0


class _WarningThrottle:
    """Log once per failure streak, and at most once per `interval_s` during a streak."""

    def __init__(
        self,
        interval_s: float = _WARN_THROTTLE_S,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._interval_s = interval_s
        self._monotonic = monotonic
        self._warned_at: dict[object, float] = {}

    def warn(self, key: object, message: str, *args: object) -> None:
        now = self._monotonic()
        last = self._warned_at.get(key)
        if last is not None and (now - last) < self._interval_s:
            return
        if len(self._warned_at) >= 256 and key not in self._warned_at:
            self._warned_at.clear()
        self._warned_at[key] = now
        logger.warning(message, *args)

    def clear(self, key: object) -> None:
        self._warned_at.pop(key, None)


def trim_bubble_text(intent: str, max_len: int = BUBBLE_MAX_TEXT) -> str:
    """Trim `intent` to at most `max_len` characters, ending with `…` when cut."""
    cleaned = intent.strip()
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[: max_len - 1] + "…"


def is_enabled_god(registry: Any, god_id: str | None) -> bool:
    """Return True when `god_id` is an enabled identity with `role == god`."""
    if not isinstance(god_id, str) or not god_id:
        return False
    try:
        if not registry.is_enabled(god_id):
            return False
        identity = registry.get(god_id)
    except HubError:
        return False
    role = getattr(identity, "role", None)
    value = role.value if isinstance(role, Role) else role
    return value == Role.god.value


def _coerce_action_record(row: object) -> ActionRecord | None:
    if isinstance(row, ActionRecord):
        return row
    if isinstance(row, Mapping):
        try:
            return ActionRecord.model_validate(row)
        except ValidationError:
            return None
    return None


def _highest_seq(decision_log: Any) -> int:
    try:
        rows = decision_log.query(limit=1)
    except Exception:
        logger.warning("thought startup query failed; starting from seq 0")
        return 0
    if not isinstance(rows, Sequence) or isinstance(rows, str | bytes):
        return 0
    highest = 0
    for row in rows:
        record = _coerce_action_record(row)
        if record is not None:
            highest = max(highest, record.seq)
    return highest


def pick_thought_record(
    rows: Sequence[object],
    *,
    god_id: str,
    tool: str,
    args: Mapping[str, Any],
    after_seq: int = 0,
    handled_seqs: Collection[int] = (),
) -> ActionRecord | None:
    """Return oldest `ok` record matching `god_id`, `tool`, and `args`."""
    expected_args = dict(args)
    parsed: list[ActionRecord] = []
    for row in rows:
        record = _coerce_action_record(row)
        if record is not None and record.god_id == god_id:
            parsed.append(record)
    parsed.sort(key=lambda item: item.seq)
    for item in parsed:
        if item.seq <= after_seq or item.seq in handled_seqs:
            continue
        if not item.ok or item.tool != tool or item.args != expected_args:
            continue
        return item
    return None


class ThoughtsService:
    """Subscribes to `god_action` events and displays thought bubbles via `aigod_marker_show`."""

    def __init__(
        self,
        *,
        event_bus: EventBus,
        decision_log: Any,
        bridge: BridgePort,
        god_registry: Any,
        character_store: Any | None = None,
        bubble_duration_s: float = 6.0,
        min_interval_s: float = 8.0,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._event_bus = event_bus
        self._decision_log = decision_log
        self._bridge = bridge
        self._god_registry = god_registry
        self._character_store = character_store
        self._bubble_duration_s = float(bubble_duration_s)
        self._min_interval_s = float(min_interval_s)
        self._monotonic = monotonic

        self._start_seq: int = _highest_seq(decision_log)
        self._handled_seqs: dict[str, set[int]] = {}
        self._handled_order: dict[str, deque[int]] = {}
        self._last_bubble_at: dict[str, float] = {}
        self._disabled = False
        self._warn = _WarningThrottle(monotonic=monotonic)

    @property
    def disabled(self) -> bool:
        """True once `UNKNOWN_COMMAND` disables bubbles for the session."""
        return self._disabled

    async def run(self) -> None:
        """Follow matching `god_action` events until shutdown or disabled."""
        subscription = self._event_bus.subscribe(self._matches_event)
        if hasattr(subscription, "aclose"):
            async with contextlib.aclosing(subscription) as stream:
                async for event in stream:
                    await self._handle_event(event)
                    if self._disabled:
                        break
        else:
            try:
                async for event in subscription:
                    await self._handle_event(event)
                    if self._disabled:
                        break
            finally:
                await _close_subscription(subscription)

    def _matches_event(self, event: object) -> bool:
        return (
            isinstance(event, Event)
            and event.type == HubEventType.god_action
            and is_enabled_god(self._god_registry, event.caused_by)
        )

    async def _handle_event(self, event: object) -> None:
        if self._disabled or not self._matches_event(event):
            return
        assert isinstance(event, Event)
        god_id = event.caused_by
        assert isinstance(god_id, str)
        if not _is_int(event.x) or not _is_int(event.y):
            return
        if not isinstance(event.params, Mapping):
            return
        tool = event.params.get("tool")
        raw_args = event.params.get("args")
        if not isinstance(tool, str) or not tool or not isinstance(raw_args, Mapping):
            return

        try:
            rows = self._decision_log.query(
                god_id=god_id,
                after_seq=self._start_seq,
                limit=THOUGHT_QUERY_LIMIT,
            )
        except Exception:
            self._warn.warn(("query", god_id), "thought query failed for %s", god_id)
            return
        self._warn.clear(("query", god_id))
        if not isinstance(rows, Sequence) or isinstance(rows, str | bytes):
            return

        record = pick_thought_record(
            rows,
            god_id=god_id,
            tool=tool,
            args=raw_args,
            after_seq=self._start_seq,
            handled_seqs=self._handled_seqs.get(god_id, ()),
        )
        if record is None:
            return
        self._mark_handled(god_id, record.seq)

        if not isinstance(record.intent, str) or record.intent.strip() == "":
            return

        now = self._monotonic()
        last_at = self._last_bubble_at.get(god_id)
        if last_at is not None and (now - last_at) < self._min_interval_s:
            return

        assert isinstance(record.intent, str)
        text = trim_bubble_text(record.intent)
        color_hex = self._speaker_color(god_id)

        try:
            await self._bridge.call(
                "aigod_marker_show",
                {
                    "kind": "bubble",
                    "x": event.x,
                    "y": event.y,
                    "text": text,
                    "color_hex": color_hex,
                    "duration_s": self._bubble_duration_s,
                    "god_id": god_id,
                },
            )
        except asyncio.CancelledError:
            raise
        except HubError as exc:
            if exc.detail.get("bridge_code") == "UNKNOWN_COMMAND":
                self._disabled = True
                logger.info("aigod_marker_show not supported by bridge; disabling thought bubbles")
                return
            self._warn.warn("marker", "aigod_marker_show failed for %s: %s", god_id, exc)
            return
        except Exception as exc:
            self._warn.warn(
                "marker_unexpected",
                "thought bubble failed for %s (%s)",
                god_id,
                type(exc).__name__,
            )
            return

        self._warn.clear("marker")
        self._warn.clear("marker_unexpected")
        self._last_bubble_at[god_id] = now

    def _mark_handled(self, god_id: str, seq: int) -> None:
        seen = self._handled_seqs.setdefault(god_id, set())
        if seq in seen:
            return
        order = self._handled_order.setdefault(god_id, deque())
        while len(order) >= MAX_HANDLED_SEQS:
            seen.discard(order.popleft())
        order.append(seq)
        seen.add(seq)

    def _speaker_color(self, god_id: str) -> str:
        store = self._character_store
        if store is None:
            return DEFAULT_SPEAKER_COLOR
        try:
            sheet = store.get(god_id)
        except HubError:
            self._warn.warn(
                ("sheet", god_id), "invalid character sheet for %s; using default color", god_id
            )
            return DEFAULT_SPEAKER_COLOR
        if sheet is not None and isinstance(getattr(sheet, "color_hex", None), str):
            return sheet.color_hex
        return DEFAULT_SPEAKER_COLOR


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


async def _close_subscription(subscription: object) -> None:
    close = getattr(subscription, "close", None)
    if callable(close):
        result = close()
        if inspect.isawaitable(result):
            await result


def provide(container: ServiceContainer, config: HubConfig) -> None:
    """Store `thoughts_config` and start thought bubbles when `[thoughts] bubbles = true`."""
    container.set("thoughts_config", config.thoughts)
    if not config.thoughts.bubbles:
        return

    async def follow_thoughts() -> None:
        missing: list[str] = []
        for port in ("event_bus", "decision_log", "bridge_port", "god_registry"):
            if not container.contains(port):
                missing.append(port)
        if missing:
            logger.info("thoughts service inactive: missing %s", ", ".join(missing))
            return

        character_store = (
            container.get("character_store") if container.contains("character_store") else None
        )
        service = ThoughtsService(
            event_bus=container.get("event_bus"),
            decision_log=container.get("decision_log"),
            bridge=container.get("bridge_port"),
            god_registry=container.get("god_registry"),
            character_store=character_store,
            bubble_duration_s=config.thoughts.bubble_duration_s,
            min_interval_s=config.thoughts.min_interval_s,
        )
        await service.run()

    container.add_task(follow_thoughts)
