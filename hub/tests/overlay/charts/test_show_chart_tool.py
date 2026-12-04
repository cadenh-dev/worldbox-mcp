"""Integration and role-permission tests for `show_chart`."""

from __future__ import annotations

import threading
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from aigod.contracts.common import Role
from aigod.contracts.config import GodConfig, GodsFile
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.logs import Via
from aigod.contracts.overlay import ChartMessage, OverlayMessage
from aigod.contracts.studio import CueKind
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode
from aigod.core.testing import FixedClock
from aigod.gods.registry import DASHBOARD_TOKEN_ENV, GodIdentity, GodRegistry
from aigod.mcp_server.pipeline import ToolPipeline
from aigod.studio.cues.log import CueLog
from aigod.tools import ToolContext, ToolRegistry, load_all
from aigod.tools.charts import ShowChartArgs, register, show_chart


class ListOverlaySink:
    """In-memory `OverlaySink` recorder."""

    def __init__(self) -> None:
        self.messages: list[OverlayMessage] = []

    async def send(self, message: OverlayMessage) -> None:
        self.messages.append(message)


class FakeStatsReader:
    """Stats reader stub that records the worker thread id of each call."""

    def __init__(self, data: dict[tuple[str, int, str], list[tuple[int, int | float]]]) -> None:
        self._data = data
        self.thread_ids: list[int] = []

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
        del interval, max_points
        self.thread_ids.append(threading.get_ident())
        rows = list(self._data.get((meta, id, field), []))
        if from_year is not None:
            rows = [(year, value) for year, value in rows if year >= from_year]
        if to_year is not None:
            rows = [(year, value) for year, value in rows if year <= to_year]
        return rows


def _make_ctx(
    tmp_path: Path,
    bridge: Any,
    *,
    reader: Any = None,
    sink: Any = None,
    cue_log: Any = None,
    rec_time: float | None = 12.5,
    role: Role = Role.director,
) -> ToolContext:
    container = ServiceContainer()
    if reader is not None:
        container.set("stats_reader", reader)
    if sink is not None:
        container.set("overlay_sink", sink)
    if cue_log is not None:
        container.set("cue_log", cue_log)
    config = GodConfig(id="director_one", role=role, token_env="O04_TOKEN", persona="director")
    episode = Episode.create(tmp_path / "episodes", "o04-tool")
    clock = FixedClock(datetime(2026, 12, 5), rec=rec_time)
    return ToolContext(
        god=GodIdentity(
            god_id="director_one",
            role=role,
            patron_kingdom_id=None,
            config=config,
        ),
        container=container,
        episode=episode,
        clock=clock,
        bridge=bridge,
    )


def _setup_pipeline(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bridge: Any,
    *,
    reader: Any,
    sink: Any,
    cue_log: Any | None = None,
) -> tuple[ToolPipeline, GodRegistry]:
    gods_file = GodsFile(
        god=[
            GodConfig(id="ignis", role=Role.god, token_env="O04_GOD_TOKEN", persona="trickster"),
            GodConfig(
                id="watcher", role=Role.observer, token_env="O04_OBSERVER_TOKEN", persona="observer"
            ),
            GodConfig(
                id="chronos", role=Role.director, token_env="O04_DIRECTOR_TOKEN", persona="director"
            ),
            GodConfig(
                id="bard", role=Role.narrator, token_env="O04_NARRATOR_TOKEN", persona="narrator"
            ),
        ]
    )
    monkeypatch.setenv("O04_GOD_TOKEN", "tok-god")
    monkeypatch.setenv("O04_OBSERVER_TOKEN", "tok-observer")
    monkeypatch.setenv("O04_DIRECTOR_TOKEN", "tok-director")
    monkeypatch.setenv("O04_NARRATOR_TOKEN", "tok-narrator")
    monkeypatch.setenv(DASHBOARD_TOKEN_ENV, "tok-human")

    god_registry = GodRegistry(gods_file)
    episode = Episode.create(tmp_path / "episodes", "o04-roles")
    clock = FixedClock(datetime(2026, 12, 5), rec=20.0)

    container = ServiceContainer()
    container.set("god_registry", god_registry)
    container.set("tool_registry", load_all())
    container.set("episode", episode)
    container.set("clock", clock)
    container.set("bridge_port", bridge)
    container.set("stats_reader", reader)
    container.set("overlay_sink", sink)
    if cue_log is not None:
        container.set("cue_log", cue_log)

    return ToolPipeline(container), god_registry


def test_registration_metadata() -> None:
    registry = ToolRegistry()
    register(registry)
    spec = registry.get("show_chart")
    assert spec.group == "history"
    assert spec.roles == frozenset({Role.director, Role.narrator, Role.human})
    assert spec.acting is False
    assert spec.price_key is None
    assert load_all().get("show_chart").name == "show_chart"


async def test_show_chart_sends_chart_message_adds_cue_and_returns_summary(
    bridge, fake_world, tmp_path: Path
) -> None:
    kingdom_one = fake_world.kingdoms[0]
    kingdom_two = fake_world.kingdoms[1]
    reader = FakeStatsReader(
        {
            ("Kingdom", kingdom_one.id, "population"): [(1, 100), (5, 160), (10, 210)],
            ("Kingdom", kingdom_two.id, "population"): [(1, 80), (5, 120)],
        }
    )
    sink = ListOverlaySink()
    episode = Episode.create(tmp_path / "episodes", "o04-cues")
    clock = FixedClock(datetime(2026, 12, 5), rec=12.5)
    cue_log = CueLog(clock, episode)

    container = ServiceContainer()
    container.set("stats_reader", reader)
    container.set("overlay_sink", sink)
    container.set("cue_log", cue_log)

    config = GodConfig(id="chronos", role=Role.director, token_env="O04_DIR", persona="director")
    ctx = ToolContext(
        god=GodIdentity(
            god_id="chronos",
            role=Role.director,
            patron_kingdom_id=None,
            config=config,
        ),
        container=container,
        episode=episode,
        clock=clock,
        bridge=bridge,
    )

    loop_thread_id = threading.get_ident()
    result = await show_chart(
        ctx,
        ShowChartArgs(
            meta="Kingdom",
            ids=[kingdom_two.id, kingdom_one.id],
            field="population",
            duration_s=10.0,
        ),
    )

    # StatsReader ran in a worker thread, not on the event loop thread.
    assert reader.thread_ids and all(tid != loop_thread_id for tid in reader.thread_ids)

    # One ChartMessage sent and validated against the OverlayMessage union.
    assert len(sink.messages) == 1
    validated = OverlayMessage.model_validate(sink.messages[0].model_dump(mode="json"))
    chart = validated.root
    assert isinstance(chart, ChartMessage)
    assert chart.chart_id == "chart-1"
    assert chart.title == "Population of kingdoms"
    assert chart.duration_s == 10.0
    assert [series.name for series in chart.series] == [kingdom_two.name, kingdom_one.name]
    assert [series.color_hex for series in chart.series] == ["#3987e5", "#d95926"]

    # One overlay cue written with expected start_rec, end_rec, text, and params.
    cues_text = (episode.path / "cues.jsonl").read_text(encoding="utf-8").strip().splitlines()
    assert len(cues_text) == 1
    from aigod.contracts.studio import Cue

    cue = Cue.model_validate_json(cues_text[0])
    assert cue.kind == CueKind.overlay
    assert cue.start_rec == 12.5
    assert cue.end_rec == 22.5
    assert cue.text == "Population of kingdoms"
    assert cue.params == {
        "chart_id": "chart-1",
        "meta": "Kingdom",
        "field": "population",
        "ids": [kingdom_two.id, kingdom_one.id],
    }

    # Compact summary returned without raw point arrays.
    assert result.data == {
        "chart_id": "chart-1",
        "title": "Population of kingdoms",
        "series": [
            {
                "name": kingdom_two.name,
                "color_hex": "#3987e5",
                "points": 2,
                "first_year": 1,
                "last_year": 5,
            },
            {
                "name": kingdom_one.name,
                "color_hex": "#d95926",
                "points": 3,
                "first_year": 1,
                "last_year": 10,
            },
        ],
    }

    # A second call in the same hub run advances the counter to chart-2.
    second = await show_chart(
        ctx,
        ShowChartArgs(meta="Kingdom", ids=[kingdom_one.id], field="population"),
    )
    assert second.data["chart_id"] == "chart-2"


async def test_missing_stats_reader_raises_not_found(bridge, tmp_path: Path) -> None:
    ctx = _make_ctx(tmp_path, bridge, reader=None, sink=ListOverlaySink())
    with pytest.raises(HubError) as exc_info:
        await show_chart(ctx, ShowChartArgs(meta="Kingdom", ids=[1], field="population"))
    assert exc_info.value.code == HubErrorCode.NOT_FOUND
    assert "stats database not available" in exc_info.value.message


async def test_missing_overlay_sink_raises_not_found(bridge, tmp_path: Path) -> None:
    reader = FakeStatsReader({("Kingdom", 1, "population"): [(1, 50)]})
    ctx = _make_ctx(tmp_path, bridge, reader=reader, sink=None)
    with pytest.raises(HubError) as exc_info:
        await show_chart(ctx, ShowChartArgs(meta="Kingdom", ids=[1], field="population"))
    assert exc_info.value.code == HubErrorCode.NOT_FOUND
    assert "overlay not available" in exc_info.value.message


async def test_show_chart_succeeds_without_cue_log_or_rec_time(
    bridge, fake_world, tmp_path: Path
) -> None:
    kingdom_one = fake_world.kingdoms[0]
    reader = FakeStatsReader({("Kingdom", kingdom_one.id, "population"): [(1, 100)]})
    sink = ListOverlaySink()
    ctx = _make_ctx(tmp_path, bridge, reader=reader, sink=sink, cue_log=None, rec_time=None)
    result = await show_chart(
        ctx, ShowChartArgs(meta="Kingdom", ids=[kingdom_one.id], field="population")
    )
    assert result.data["chart_id"] == "chart-1"
    assert len(sink.messages) == 1

    # With a CueLog present but rec_time=None, show_chart still succeeds without crashing.
    cue_log = CueLog(ctx.clock, ctx.episode)
    ctx.container.set("cue_log", cue_log)
    second = await show_chart(
        ctx, ShowChartArgs(meta="Kingdom", ids=[kingdom_one.id], field="population")
    )
    assert second.data["chart_id"] == "chart-2"
    cues_path = ctx.episode.path / "cues.jsonl"
    assert not cues_path.exists() or cues_path.read_text(encoding="utf-8") == ""


async def test_roles_god_and_observer_refused_and_allowed_roles_succeed(
    bridge, fake_world, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    kingdom_one = fake_world.kingdoms[0]
    reader = FakeStatsReader({("Kingdom", kingdom_one.id, "population"): [(1, 100), (2, 120)]})
    sink = ListOverlaySink()
    pipeline, registry = _setup_pipeline(tmp_path, monkeypatch, bridge, reader=reader, sink=sink)
    payload = {"meta": "Kingdom", "ids": [kingdom_one.id], "field": "population"}

    for denied_id in ("ignis", "watcher"):
        with pytest.raises(HubError) as exc_info:
            await pipeline.call(registry.get(denied_id), "show_chart", payload, Via.mcp)
        assert exc_info.value.code == HubErrorCode.FORBIDDEN_ROLE

    allowed = [
        registry.get("chronos"),
        registry.get("bard"),
        registry.human_identity(),
    ]
    for idx, identity in enumerate(allowed, start=1):
        res = await pipeline.call(identity, "show_chart", payload, Via.mcp)
        assert res.data["chart_id"] == f"chart-{idx}"

    assert len(sink.messages) == 3


@pytest.mark.parametrize(
    "bad_args",
    [
        {"meta": "Kingdom", "ids": [1, 1], "field": "population"},
        {"meta": "Kingdom", "ids": [1, 2, 3, 4, 5, 6], "field": "population"},
        {"meta": "Kingdom", "ids": [1], "field": "population", "duration_s": 2.9},
        {"meta": "Kingdom", "ids": [1], "field": "population", "duration_s": 20.1},
        {"meta": "Kingdom", "ids": [1], "field": "population", "title": "x" * 61},
        {"meta": "Kingdom", "ids": [1], "field": "population", "from_year": 10, "to_year": 5},
    ],
)
async def test_bad_tool_arguments_rejected_by_pipeline(
    bridge,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bad_args: dict[str, Any],
) -> None:
    reader = FakeStatsReader({("Kingdom", 1, "population"): [(1, 100)]})
    sink = ListOverlaySink()
    pipeline, registry = _setup_pipeline(tmp_path, monkeypatch, bridge, reader=reader, sink=sink)
    with pytest.raises(HubError) as exc_info:
        await pipeline.call(registry.get("chronos"), "show_chart", bad_args, Via.mcp)
    assert exc_info.value.code == HubErrorCode.BAD_ARGS
