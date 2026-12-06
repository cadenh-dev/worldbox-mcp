"""The runner event filter lets human speech through and keeps god speech out (x14)."""

from __future__ import annotations

from datetime import UTC, datetime

from aigod.contracts.events import Attribution, Event, EventSource, HubEventType
from aigod.runner.loop import RunnerEventFilter


def _god_spoke(caused_by: str, importance: int) -> Event:
    return Event(
        seq=1,
        type=HubEventType.god_spoke,
        source=EventSource.hub,
        year=0,
        game_time=0.0,
        wall_time=datetime(2026, 12, 4, 10, 0, 0, tzinfo=UTC),
        text=f"{caused_by}: line",
        params={"text": "line"},
        caused_by=caused_by,
        attribution=Attribution.direct,
        importance=importance,
    )


def test_runner_hears_human_speech_45_and_not_god_speech_35() -> None:
    human_line = _god_spoke("human", 45)
    god_line = _god_spoke("ignis", 35)

    assert RunnerEventFilter().matches(human_line) is True
    assert RunnerEventFilter().matches(god_line) is False
