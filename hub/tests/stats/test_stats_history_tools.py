"""The history tools `stats_series` and `history_summary` over the fixture DB."""

from __future__ import annotations

import importlib.util
import threading
from datetime import datetime
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from aigod.contracts.common import Role
from aigod.contracts.config import GodConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode
from aigod.core.testing import FixedClock
from aigod.gods.registry import GodIdentity
from aigod.stats.reader import StatsReader
from aigod.tools._registry import ToolContext, ToolRegistry
from aigod.tools.history import (
    HistorySummaryArgs,
    StatsSeriesArgs,
    history_summary,
    register,
    stats_series,
)

BUILDER_PATH = Path(__file__).resolve().parents[1] / "fixtures" / "stats" / "build_fixture.py"

# Log rows for a fixture with every counted event type present. Years are
# inside the 50-year summary window (the fixture covers 30 years) except
# where a test says otherwise.
RICH_LOG_ROWS = (
    ("kingdom_new", 1, 2, "Alpha", None, -1, 1, 10, 20),
    ("city_new", 3, 5, "Alpha", "Oldtown", -1, 1, 30, 40),
    ("diplomacy_war_started", 5, 5, "Alpha", "Beta", -1, 1, None, None),
    ("diplomacy_war_ended", 12, 9, "Alpha", "Beta", -1, 1, None, None),
    ("city_destroyed", 20, 3, "Alpha", "Oldtown", -1, 1, 40, 50),
    ("diplomacy_war_started", 25, 5, "Beta", "Gamma", -1, 3, None, None),
)


def _builder() -> ModuleType:
    spec = importlib.util.spec_from_file_location("stats_fixture_builder", BUILDER_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def make_ctx(reader: Any, bridge, tmp_path: Path) -> ToolContext:
    """A tool context whose container holds exactly the `stats_reader` port."""
    container = ServiceContainer()
    if reader is not None:
        container.set("stats_reader", reader)
    config = GodConfig(id="watcher", role=Role.observer, token_env="H12_TOKEN", persona="watcher")
    return ToolContext(
        god=GodIdentity(
            god_id="watcher", role=Role.observer, patron_kingdom_id=None, config=config
        ),
        container=container,
        episode=Episode.create(tmp_path / "episodes", "h12-tools"),
        clock=FixedClock(datetime(2026, 12, 5)),
        bridge=bridge,
    )


def test_registration_metadata() -> None:
    registry = ToolRegistry()
    register(registry)
    for name in ("stats_series", "history_summary"):
        spec = registry.get(name)
        assert spec.group == "history"
        assert spec.roles is None
        assert spec.acting is False
        assert spec.price_key is None
        assert spec.description


async def test_stats_series_shape(bridge, fixture_db: Path, tmp_path: Path) -> None:
    ctx = make_ctx(StatsReader(fixture_db), bridge, tmp_path)
    result = await stats_series(ctx, StatsSeriesArgs(meta="Kingdom", id=1, field="population"))
    assert result.images == []
    assert result.data == {
        "meta": "Kingdom",
        "id": 1,
        "field": "population",
        "interval": 1,
        "points": [[year, 1000 + 10 * (year - 1)] for year in range(1, 31)],
    }


async def test_stats_series_single_point_has_no_interval(
    bridge, fixture_db: Path, tmp_path: Path
) -> None:
    ctx = make_ctx(StatsReader(fixture_db), bridge, tmp_path)
    result = await stats_series(
        ctx, StatsSeriesArgs(meta="Kingdom", id=1, field="population", from_year=4, to_year=4)
    )
    assert result.data["interval"] is None
    assert result.data["points"] == [[4, 1030]]


async def test_stats_series_auto_interval_reads_the_five_year_table(
    bridge, long_fixture_db: Path, tmp_path: Path
) -> None:
    ctx = make_ctx(StatsReader(long_fixture_db), bridge, tmp_path)
    result = await stats_series(ctx, StatsSeriesArgs(meta="Kingdom", id=1, field="population"))
    assert result.data["interval"] == 5
    assert len(result.data["points"]) == 50
    assert result.data["points"][0] == [1, 1000]
    assert result.data["points"][-1] == [246, 3450]


async def test_stats_series_caps_at_200_points(bridge, tmp_path: Path) -> None:
    huge_db = _builder().build_fixture_db(tmp_path / "stats.s3db", years=4000)
    ctx = make_ctx(StatsReader(huge_db), bridge, tmp_path)
    result = await stats_series(ctx, StatsSeriesArgs(meta="Kingdom", id=1, field="population"))
    points = result.data["points"]
    assert len(points) == 200
    assert result.data["interval"] == 20
    assert points[0] == [1, 1000]
    assert points[-1] == [3991, 40900]


async def test_stats_series_year_filtering(bridge, fixture_db: Path, tmp_path: Path) -> None:
    ctx = make_ctx(StatsReader(fixture_db), bridge, tmp_path)
    result = await stats_series(
        ctx,
        StatsSeriesArgs(meta="Kingdom", id=1, field="population", from_year=5, to_year=10),
    )
    assert result.data["points"] == [[year, 1000 + 10 * (year - 1)] for year in range(5, 11)]
    open_ended = await stats_series(
        ctx, StatsSeriesArgs(meta="Kingdom", id=1, field="renown", to_year=3)
    )
    assert open_ended.data["points"] == [[1, 1], [2, 2], [3, 3]]


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"meta": "Village", "id": 1, "field": "population"}, "unknown meta Village"),
        (
            {"meta": "Kingdom", "id": 1, "field": "wizards"},
            "unknown field wizards in KingdomYearly1",
        ),
        ({"meta": "Kingdom", "id": 999, "field": "population"}, "kingdom 999 not found"),
        (
            {"meta": "Kingdom", "id": 1, "field": "population", "from_year": 0},
            "from_year must be >= 1",
        ),
        (
            {"meta": "Kingdom", "id": 1, "field": "population", "from_year": 10, "to_year": 5},
            "from_year must be <= to_year",
        ),
    ],
)
async def test_stats_series_rejects_bad_arguments(
    bridge, fixture_db: Path, tmp_path: Path, kwargs: dict, message: str
) -> None:
    ctx = make_ctx(StatsReader(fixture_db), bridge, tmp_path)
    with pytest.raises(HubError) as info:
        await stats_series(ctx, StatsSeriesArgs(**kwargs))
    assert info.value.code == HubErrorCode.BAD_ARGS
    assert message in info.value.message


async def test_history_summary_world(bridge, fixture_db: Path, tmp_path: Path) -> None:
    ctx = make_ctx(StatsReader(fixture_db), bridge, tmp_path)
    result = await history_summary(ctx, HistorySummaryArgs())
    assert result.images == []
    assert result.data == {
        "kingdom_id": None,
        "from_year": 1,
        "to_year": 30,
        "population": {"start": 100, "end": 3000, "change": 2900},
        "wars_started": 1,
        "wars_ended": 0,
        "cities_created": 435,
        "cities_destroyed": 210,
    }


async def test_history_summary_world_counts_log_events(bridge, tmp_path: Path) -> None:
    """World war counts follow the log; city counts stay on WorldYearly1."""
    log_db = _builder().build_fixture_db(tmp_path / "stats.s3db", log_rows=RICH_LOG_ROWS)
    ctx = make_ctx(StatsReader(log_db), bridge, tmp_path)
    result = await history_summary(ctx, HistorySummaryArgs())
    assert result.data["wars_started"] == 2
    assert result.data["wars_ended"] == 1
    assert result.data["cities_created"] == 435
    assert result.data["cities_destroyed"] == 210


async def test_history_summary_kingdom(bridge, tmp_path: Path) -> None:
    log_db = _builder().build_fixture_db(tmp_path / "stats.s3db", log_rows=RICH_LOG_ROWS)
    ctx = make_ctx(StatsReader(log_db), bridge, tmp_path)
    result = await history_summary(ctx, HistorySummaryArgs(kingdom_id=1))
    assert result.data == {
        "kingdom_id": 1,
        "from_year": 1,
        "to_year": 30,
        "population": {"start": 1000, "end": 1290, "change": 290},
        "wars_started": 1,
        "wars_ended": 1,
        "cities_created": 1,
        "cities_destroyed": 1,
    }


async def test_history_summary_kingdom_without_log_events(
    bridge, fixture_db: Path, tmp_path: Path
) -> None:
    ctx = make_ctx(StatsReader(fixture_db), bridge, tmp_path)
    result = await history_summary(ctx, HistorySummaryArgs(kingdom_id=2))
    assert result.data == {
        "kingdom_id": 2,
        "from_year": 1,
        "to_year": 30,
        "population": {"start": 500, "end": 545, "change": 45},
        "wars_started": 0,
        "wars_ended": 0,
        "cities_created": 0,
        "cities_destroyed": 0,
    }


async def test_history_summary_sticks_to_the_last_50_years(
    bridge, long_fixture_db: Path, tmp_path: Path
) -> None:
    ctx = make_ctx(StatsReader(long_fixture_db), bridge, tmp_path)
    world = await history_summary(ctx, HistorySummaryArgs())
    assert (world.data["from_year"], world.data["to_year"]) == (201, 250)
    assert world.data["population"] == {"start": 20100, "end": 25000, "change": 4900}
    # The default log rows are all older than year 201, so no war counts.
    assert world.data["wars_started"] == 0
    assert world.data["wars_ended"] == 0
    assert world.data["cities_created"] == 11225
    assert world.data["cities_destroyed"] == 10775

    kingdom = await history_summary(ctx, HistorySummaryArgs(kingdom_id=1))
    assert kingdom.data["population"] == {"start": 3000, "end": 3490, "change": 490}
    assert kingdom.data["wars_started"] == 0
    assert kingdom.data["cities_created"] == 0


async def test_history_summary_dead_kingdom_outside_the_window(
    bridge, long_fixture_db: Path, tmp_path: Path
) -> None:
    ctx = make_ctx(StatsReader(long_fixture_db), bridge, tmp_path)
    result = await history_summary(ctx, HistorySummaryArgs(kingdom_id=2))
    assert result.data["from_year"] == 201
    assert result.data["population"] is None
    assert result.data["wars_started"] == 0


async def test_history_summary_unknown_kingdom(bridge, fixture_db: Path, tmp_path: Path) -> None:
    ctx = make_ctx(StatsReader(fixture_db), bridge, tmp_path)
    with pytest.raises(HubError) as info:
        await history_summary(ctx, HistorySummaryArgs(kingdom_id=999))
    assert info.value.code == HubErrorCode.BAD_ARGS
    assert info.value.message == "kingdom 999 not found"


async def test_history_summary_empty_database(bridge, empty_db: Path, tmp_path: Path) -> None:
    ctx = make_ctx(StatsReader(empty_db), bridge, tmp_path)
    result = await history_summary(ctx, HistorySummaryArgs())
    assert result.data == {
        "kingdom_id": None,
        "from_year": None,
        "to_year": None,
        "population": None,
        "wars_started": None,
        "wars_ended": None,
        "cities_created": None,
        "cities_destroyed": None,
    }


async def test_missing_stats_reader_port_is_not_found(bridge, tmp_path: Path) -> None:
    ctx = make_ctx(None, bridge, tmp_path)
    for call, args in (
        (stats_series, StatsSeriesArgs(meta="Kingdom", id=1, field="population")),
        (history_summary, HistorySummaryArgs()),
    ):
        with pytest.raises(HubError) as info:
            await call(ctx, args)
        assert info.value.code == HubErrorCode.NOT_FOUND
        assert info.value.message == "stats database not available"


class RecordingReader:
    """Wraps a reader and records the thread and name of every call."""

    def __init__(self, delegate: StatsReader) -> None:
        self._delegate = delegate
        self.threads: list[int] = []
        self.calls: list[str] = []

    def series(self, *args: Any, **kwargs: Any):
        self.threads.append(threading.get_ident())
        self.calls.append("series")
        return self._delegate.series(*args, **kwargs)

    def latest(self, *args: Any, **kwargs: Any):
        self.threads.append(threading.get_ident())
        self.calls.append("latest")
        return self._delegate.latest(*args, **kwargs)

    def count_log(self, *args: Any, **kwargs: Any):
        self.threads.append(threading.get_ident())
        self.calls.append("count_log")
        return self._delegate.count_log(*args, **kwargs)


async def test_history_summary_counts_the_log_in_one_query(bridge, tmp_path: Path) -> None:
    """Each summary branch counts the log with a single aggregate query."""
    log_db = _builder().build_fixture_db(tmp_path / "stats.s3db", log_rows=RICH_LOG_ROWS)
    reader = RecordingReader(StatsReader(log_db))
    ctx = make_ctx(reader, bridge, tmp_path)

    await history_summary(ctx, HistorySummaryArgs())
    assert reader.calls.count("count_log") == 1

    await history_summary(ctx, HistorySummaryArgs(kingdom_id=1))
    assert reader.calls.count("count_log") == 2


async def test_reader_calls_run_in_a_worker_thread(
    bridge, fixture_db: Path, tmp_path: Path
) -> None:
    reader = RecordingReader(StatsReader(fixture_db))
    ctx = make_ctx(reader, bridge, tmp_path)
    loop_thread = threading.get_ident()

    await stats_series(ctx, StatsSeriesArgs(meta="Kingdom", id=1, field="population"))
    await history_summary(ctx, HistorySummaryArgs(kingdom_id=1))

    assert reader.threads
    assert all(thread != loop_thread for thread in reader.threads)
