"""Shared test helpers for `tests/memory/journal/`."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aigod.contracts.common import Role
from aigod.contracts.config import HubConfig
from aigod.contracts.events import Attribution, Event, EventSource
from aigod.contracts.logs import ActionRecord, Via
from aigod.core.episode import Episode


def make_hub_config(tmp_path: Path) -> HubConfig:
    """Build a minimal `HubConfig` pointing to temp directories under `tmp_path`."""
    return HubConfig.model_validate(
        {
            "hub": {
                "host": "127.0.0.1",
                "port": 8730,
                "episodes_dir": str(tmp_path / "episodes"),
                "data_dir": str(tmp_path / "data"),
            },
            "bridge": {"url": "http://127.0.0.1:8723", "token_env": "WORLDBOX_MCP_TOKEN"},
            "game": {"dir": str(tmp_path / "game"), "stats_db": str(tmp_path / "stats.s3db")},
            "events": {"poll_interval_s": 1.0},
            "snapshots": {"every_years": 25, "keep": 12, "pre_destructive": True},
            "obs": {"enabled": False, "url": "ws://127.0.0.1:4455", "password_env": "OBS_PASSWORD"},
            "tts": {"engine": "null", "live_playback": False},
            "images": {"backend": "local_file"},
        }
    )


def make_episode(
    episodes_dir: Path,
    slug: str,
    started_wall: datetime,
) -> Episode:
    """Create a deterministic episode folder at `started_wall`."""
    return Episode.create(episodes_dir, slug, now=started_wall)


def make_action(
    seq: int,
    god_id: str,
    tool: str,
    *,
    ok: bool = True,
    cost: int = 0,
    role: Role = Role.god,
    wall_time: datetime | None = None,
) -> ActionRecord:
    """Build an `ActionRecord` for synthetic `decisions.jsonl` fixtures."""
    return ActionRecord(
        seq=seq,
        god_id=god_id,
        role=role,
        tool=tool,
        args={},
        ok=ok,
        error_code=None if ok else "GAME_REJECTED",
        cost=cost,
        mana_after=100,
        year=10,
        wall_time=wall_time or datetime(2026, 12, 1, 0, 0, seq, tzinfo=UTC),
        rec_time=None,
        latency_ms=5,
        via=Via.mcp,
    )


def make_event(
    seq: int,
    event_type: str,
    text: str,
    *,
    year: int = 10,
    importance: int = 50,
    caused_by: str | None = None,
    params: dict[str, Any] | None = None,
    source: EventSource = EventSource.game,
    wall_time: datetime | None = None,
) -> Event:
    """Build an `Event` for synthetic `events.jsonl` fixtures."""
    return Event(
        seq=seq,
        type=event_type,
        source=source,
        year=year,
        game_time=float(year * 10),
        wall_time=wall_time or datetime(2026, 12, 1, 0, 0, seq, tzinfo=UTC),
        rec_time=None,
        text=text,
        params=params or {},
        caused_by=caused_by,
        attribution=Attribution.direct if caused_by else Attribution.none,
        importance=importance,
    )


class FakeEventBus:
    """Minimal `EventBus` test double recording published events."""

    def __init__(self, initial_events: list[Event] | None = None) -> None:
        self.events: list[Event] = list(initial_events or [])

    async def publish(self, event: Event) -> None:
        self.events.append(event)

    def subscribe(self, filter: Callable[[Event], bool] | None = None) -> AsyncIterator[Event]:
        return self._empty(filter)

    async def _empty(self, _filter: Any) -> AsyncIterator[Event]:
        if False:
            yield  # pragma: no cover


class RecordingBridge:
    """BridgePort double that fails if called unexpectedly."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((name, args))
        raise AssertionError(f"bridge should not be called: {name}")

    async def health(self) -> dict[str, Any]:
        return {"ok": True}
