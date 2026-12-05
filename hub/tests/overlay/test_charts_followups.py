"""Follow-up tests for `show_chart` (cue log failure safety and field validation order)."""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from aigod.contracts.common import Role
from aigod.contracts.config import GodConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.overlay import ChartMessage, OverlayMessage
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode
from aigod.core.testing import FixedClock
from aigod.gods.registry import GodIdentity
from aigod.tools import ToolContext
from aigod.tools.charts import ShowChartArgs, show_chart


class _RecordingSink:
    def __init__(self) -> None:
        self.messages: list[OverlayMessage] = []

    async def send(self, message: OverlayMessage) -> None:
        self.messages.append(message)


class _CountingBridge:
    def __init__(self, names: dict[int, str] | None = None) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self._names = names or {}

    async def call(self, command: str, params: dict[str, Any] | None = None) -> Any:
        payload = dict(params or {})
        self.calls.append((command, payload))
        if command == "aigod_meta_get":
            entity_id = payload.get("id")
            if isinstance(entity_id, int) and entity_id in self._names:
                return {"id": entity_id, "name": self._names[entity_id]}
        raise HubError(HubErrorCode.NOT_FOUND, "unknown entity")


class _StubStatsReader:
    def __init__(self, data: dict[tuple[str, int, str], list[tuple[int, int | float]]]) -> None:
        self._data = data

    def series(
        self,
        meta: str,
        id: int,
        field: str,
        interval: int | str = "auto",
        from_year: int | None = None,
        to_year: int | None = None,
        max_points: int = 200,
    ) -> list[tuple[int, int | float]]:
        del interval, from_year, to_year, max_points
        if field == "bad_field":
            raise HubError(HubErrorCode.BAD_ARGS, f"unknown field: {field}")
        return list(self._data.get((meta, id, field), []))


class _FailingCueLog:
    finished = False

    async def add(self, *args: Any, **kwargs: Any) -> None:
        del args, kwargs
        raise RuntimeError("disk full")


def _make_ctx(
    tmp_path: Path,
    bridge: Any,
    *,
    reader: Any,
    sink: Any,
    cue_log: Any = None,
) -> ToolContext:
    container = ServiceContainer()
    container.set("stats_reader", reader)
    container.set("overlay_sink", sink)
    if cue_log is not None:
        container.set("cue_log", cue_log)
    config = GodConfig(id="director_one", role=Role.director, token_env="X13_TOKEN", persona="dir")
    episode = Episode.create(tmp_path / "episodes", "x13-charts")
    return ToolContext(
        god=GodIdentity(
            god_id="director_one",
            role=Role.director,
            patron_kingdom_id=None,
            config=config,
        ),
        container=container,
        episode=episode,
        clock=FixedClock(datetime(2026, 12, 5), rec=15.0),
        bridge=bridge,
    )


async def test_failing_cue_log_still_returns_chart_result(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    reader = _StubStatsReader({("Kingdom", 1, "population"): [(1, 10), (2, 20)]})
    sink = _RecordingSink()
    bridge = _CountingBridge({1: "Avalon"})
    ctx = _make_ctx(tmp_path, bridge, reader=reader, sink=sink, cue_log=_FailingCueLog())

    with caplog.at_level(logging.ERROR, logger="aigod.tools.charts"):
        result = await show_chart(
            ctx,
            ShowChartArgs(meta="Kingdom", ids=[1], field="population"),
        )

    assert len(sink.messages) == 1
    assert isinstance(sink.messages[0].root, ChartMessage)
    assert result.data["chart_id"] == "chart-1"
    assert result.data["series"][0]["name"] == "Avalon"
    assert any("cue" in rec.message.lower() for rec in caplog.records)


async def test_bad_field_makes_no_name_lookups(tmp_path: Path) -> None:
    reader = _StubStatsReader({("Kingdom", 1, "population"): [(1, 10)]})
    sink = _RecordingSink()
    bridge = _CountingBridge({1: "Avalon"})
    ctx = _make_ctx(tmp_path, bridge, reader=reader, sink=sink)

    with pytest.raises(HubError) as exc_info:
        await show_chart(
            ctx,
            ShowChartArgs(meta="Kingdom", ids=[1, 2], field="bad_field"),
        )

    assert exc_info.value.code == HubErrorCode.BAD_ARGS
    assert bridge.calls == []
    assert sink.messages == []
