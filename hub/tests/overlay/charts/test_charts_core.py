"""Unit tests for `aigod.overlay.charts.core`."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.overlay import ChartMessage
from aigod.overlay.charts.core import (
    SERIES_COLORS,
    build_chart,
    default_title,
    resolve_series_names,
)


class FakeStatsReader:
    """In-memory stub for `StatsReader.series`."""

    def __init__(
        self,
        data: dict[tuple[str, int, str], list[tuple[int, int | float]]] | None = None,
        *,
        error: HubError | None = None,
    ) -> None:
        self._data = data or {}
        self._error = error
        self.calls: list[tuple[str, int, str, int | None, int | None]] = []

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
        self.calls.append((meta, id, field, from_year, to_year))
        if self._error is not None:
            raise self._error
        rows = list(self._data.get((meta, id, field), []))
        if from_year is not None:
            rows = [(year, value) for year, value in rows if year >= from_year]
        if to_year is not None:
            rows = [(year, value) for year, value in rows if year <= to_year]
        return rows


def test_colors_follow_ids_order_not_value_rank_or_id_order() -> None:
    reader = FakeStatsReader(
        {
            ("Kingdom", 1, "population"): [(1, 9000), (10, 9500)],
            ("Kingdom", 2, "population"): [(1, 100), (10, 200)],
            ("Kingdom", 3, "population"): [(1, 500), (10, 800)],
        }
    )
    chart = build_chart(
        reader,
        "Kingdom",
        [3, 1, 2],
        "population",
        None,
        None,
        {1: "Alpha", 2: "Beta", 3: "Gamma"},
    )
    assert isinstance(chart, ChartMessage)
    assert [series.name for series in chart.series] == ["Gamma", "Alpha", "Beta"]
    assert [series.color_hex for series in chart.series] == list(SERIES_COLORS[:3])


def test_empty_series_dropped_preserving_slot_colors() -> None:
    reader = FakeStatsReader(
        {
            ("Kingdom", 1, "deaths"): [],
            ("Kingdom", 2, "deaths"): [(1, 12), (2, 18)],
            ("Kingdom", 3, "deaths"): [(1, 5), (2, 9)],
        }
    )
    chart = build_chart(
        reader,
        "Kingdom",
        [1, 2, 3],
        "deaths",
        None,
        None,
        {1: "One", 2: "Two", 3: "Three"},
    )
    assert [series.name for series in chart.series] == ["Two", "Three"]
    assert [series.color_hex for series in chart.series] == [SERIES_COLORS[1], SERIES_COLORS[2]]


def test_all_empty_series_raises_not_found() -> None:
    reader = FakeStatsReader()
    with pytest.raises(HubError) as exc_info:
        build_chart(reader, "Kingdom", [1, 2], "population", None, None, None)
    assert exc_info.value.code == HubErrorCode.NOT_FOUND
    assert "no stats for that field and span" in exc_info.value.message


@pytest.mark.parametrize(
    "bad_ids",
    [
        [],
        [1, 2, 3, 4, 5, 6],
        [1, 1],
        [2, 1, 2],
        [True],
    ],
)
def test_invalid_ids_raise_bad_args(bad_ids: list[Any]) -> None:
    reader = FakeStatsReader({("Kingdom", 1, "population"): [(1, 100)]})
    with pytest.raises(HubError) as exc_info:
        build_chart(reader, "Kingdom", bad_ids, "population", None, None, None)
    assert exc_info.value.code == HubErrorCode.BAD_ARGS


def test_default_title_formatting() -> None:
    assert default_title("Kingdom", "population") == "Population of kingdoms"
    assert default_title("Kingdom", "wars_started") == "Wars started of kingdoms"
    assert default_title("City", "deaths_total") == "Deaths total of citys"

    reader = FakeStatsReader({("Kingdom", 1, "wars_started"): [(5, 2)]})
    chart = build_chart(reader, "Kingdom", [1], "wars_started", None, None, {1: "Aurelia"})
    assert chart.title == "Wars started of kingdoms"


def test_names_cut_to_24_chars() -> None:
    long_name = "A" * 40
    reader = FakeStatsReader({("Kingdom", 1, "population"): [(1, 50)]})
    chart = build_chart(reader, "Kingdom", [1], "population", None, None, {1: long_name})
    assert chart.series[0].name == "A" * 24
    assert len(chart.series[0].name) == 24


async def test_name_fallback_on_bridge_error_and_concurrent_kingdom_calls() -> None:
    class FailingPartialBridge:
        def __init__(self) -> None:
            self.calls: list[tuple[str, dict[str, Any]]] = []
            self.in_flight = 0
            self.max_in_flight = 0

        async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
            self.calls.append((name, args))
            self.in_flight += 1
            self.max_in_flight = max(self.max_in_flight, self.in_flight)
            try:
                await asyncio.sleep(0.01)
                if args["id"] == 2:
                    raise HubError(HubErrorCode.BAD_ARGS, "kingdom 2 not found")
                if args["id"] == 3:
                    raise HubError(HubErrorCode.BRIDGE_UNAVAILABLE, "bridge down")
                return {"id": args["id"], "name": "Kingdom of Longstone Valley"}
            finally:
                self.in_flight -= 1

        async def health(self) -> dict[str, Any]:
            return {"ok": True}

    bridge = FailingPartialBridge()
    names = await resolve_series_names(bridge, "Kingdom", [1, 2, 3])
    assert bridge.max_in_flight == 3
    assert all(name == "aigod_meta_get" for name, _ in bridge.calls)
    assert names[1] == "Kingdom of Longstone Val"
    assert len(names[1]) == 24
    assert names[2] == "Kingdom 2"
    assert names[3] == "Kingdom 3"

    city_bridge = FailingPartialBridge()
    city_names = await resolve_series_names(city_bridge, "City", [7, 8])
    assert city_bridge.calls == []
    assert city_names == {7: "City 7", 8: "City 8"}


@pytest.mark.parametrize("code", [HubErrorCode.BAD_ARGS, HubErrorCode.NOT_FOUND])
def test_reader_errors_pass_through(code: HubErrorCode) -> None:
    reader = FakeStatsReader(error=HubError(code, "reader failure"))
    with pytest.raises(HubError) as exc_info:
        build_chart(reader, "Kingdom", [1], "population", None, None, None)
    assert exc_info.value.code == code
    assert exc_info.value.message == "reader failure"


def test_series_points_capped_at_200_keeping_newest() -> None:
    many_points = [(year, year * 10) for year in range(1, 301)]
    reader = FakeStatsReader({("Kingdom", 1, "population"): many_points})
    chart = build_chart(reader, "Kingdom", [1], "population", None, None, {1: "Alpha"})
    pts = chart.series[0].points
    assert len(pts) <= 200
    assert pts[-1] == (300, 3000.0)
