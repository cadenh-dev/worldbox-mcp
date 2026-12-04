"""`StatsReader.count_log` aggregate counts over the fixture database."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.stats.reader import StatsReader

BUILDER_PATH = Path(__file__).resolve().parents[1] / "fixtures" / "stats" / "build_fixture.py"


def _builder() -> ModuleType:
    spec = importlib.util.spec_from_file_location("stats_fixture_builder", BUILDER_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def reader(fixture_db: Path) -> StatsReader:
    return StatsReader(fixture_db, cache_dir=fixture_db.parent / "copies")


def test_count_log_counts_every_requested_asset(reader: StatsReader) -> None:
    counts = reader.count_log(["kingdom_new", "city_new", "city_destroyed"], 0, 600)
    assert counts == {"kingdom_new": 2, "city_new": 1, "city_destroyed": 0}


def test_count_log_window_is_half_open_on_game_seconds(reader: StatsReader) -> None:
    # Timestamp 600 (year 11, second 0) is the first excluded second.
    assert reader.count_log(["kingdom_killed"], 0, 600) == {"kingdom_killed": 0}
    assert reader.count_log(["kingdom_killed"], 600, 660) == {"kingdom_killed": 1}


def test_count_log_filters_rows_by_kingdom(reader: StatsReader) -> None:
    assets = ["kingdom_new", "city_new", "diplomacy_war_started", "kingdom_destroyed"]
    assert reader.count_log(assets, 0, 660, kingdom_id=1) == {
        "kingdom_new": 1,
        "city_new": 1,
        "diplomacy_war_started": 1,
        "kingdom_destroyed": 0,
    }
    assert reader.count_log(assets, 0, 660, kingdom_id=2) == {
        "kingdom_new": 1,
        "city_new": 0,
        "diplomacy_war_started": 0,
        "kingdom_destroyed": 1,
    }


def test_count_log_counts_the_world_war_assets_in_one_query(tmp_path: Path) -> None:
    """The two war assets the world summary asks for, counted together."""
    rows = (
        ("diplomacy_war_started", 10, 0, "A", "B", -1, 1, None, None),
        ("diplomacy_war_started", 20, 0, "C", "D", -1, 2, None, None),
        ("diplomacy_war_ended", 25, 0, "A", "B", -1, 1, None, None),
        ("diplomacy_war_started", 40, 0, "E", "F", -1, 3, None, None),
    )
    db = _builder().build_fixture_db(tmp_path / "stats.s3db", log_rows=rows)
    war_reader = StatsReader(db, cache_dir=tmp_path / "copies")
    counts = war_reader.count_log(["diplomacy_war_ended", "diplomacy_war_started"], 0, 1800)
    assert counts == {"diplomacy_war_ended": 1, "diplomacy_war_started": 2}


def test_count_log_never_matches_a_row_without_a_kingdom(tmp_path: Path) -> None:
    """A row whose `kingdom_id` is null counts for the world, never a kingdom."""
    rows = (
        ("city_new", 1, 0, "Nowhere", None, -1, None, 1, 2),
        ("diplomacy_war_started", 2, 0, "A", "B", -1, None, None, None),
        ("diplomacy_war_started", 3, 0, "C", "D", -1, 5, None, None),
    )
    db = _builder().build_fixture_db(tmp_path / "stats.s3db", log_rows=rows)
    no_kingdom_reader = StatsReader(db, cache_dir=tmp_path / "copies")
    assets = ["city_new", "diplomacy_war_started"]
    assert no_kingdom_reader.count_log(assets, 0, 180) == {
        "city_new": 1,
        "diplomacy_war_started": 2,
    }
    assert no_kingdom_reader.count_log(assets, 0, 180, kingdom_id=5) == {
        "city_new": 0,
        "diplomacy_war_started": 1,
    }
    assert no_kingdom_reader.count_log(assets, 0, 180, kingdom_id=1) == {
        "city_new": 0,
        "diplomacy_war_started": 0,
    }


def test_count_log_deduplicates_repeated_assets(reader: StatsReader) -> None:
    counts = reader.count_log(["city_new", "city_new"], 0, 660)
    assert counts == {"city_new": 1}


def test_count_log_on_an_empty_log_table(empty_db: Path) -> None:
    empty_reader = StatsReader(empty_db, cache_dir=empty_db.parent / "copies")
    assert empty_reader.count_log(["city_new", "diplomacy_war_started"], 0, 600) == {
        "city_new": 0,
        "diplomacy_war_started": 0,
    }


def test_count_log_rejects_bad_arguments(reader: StatsReader) -> None:
    with pytest.raises(HubError) as info:
        reader.count_log([], 0, 100)
    assert info.value.code == HubErrorCode.BAD_ARGS
    with pytest.raises(HubError) as info:
        reader.count_log("city_new", 0, 100)  # type: ignore[arg-type]
    assert info.value.code == HubErrorCode.BAD_ARGS
    with pytest.raises(HubError) as info:
        reader.count_log([""], 0, 100)
    assert info.value.code == HubErrorCode.BAD_ARGS
    with pytest.raises(HubError) as info:
        reader.count_log([5], 0, 100)  # type: ignore[list-item]
    assert info.value.code == HubErrorCode.BAD_ARGS
    with pytest.raises(HubError) as info:
        reader.count_log(["city_new"], 200, 100)
    assert info.value.code == HubErrorCode.BAD_ARGS
    with pytest.raises(HubError) as info:
        reader.count_log(["city_new"], "0", 100)  # type: ignore[arg-type]
    assert info.value.code == HubErrorCode.BAD_ARGS
    with pytest.raises(HubError) as info:
        reader.count_log(["city_new"], 0, 100, kingdom_id="1")  # type: ignore[arg-type]
    assert info.value.code == HubErrorCode.BAD_ARGS
