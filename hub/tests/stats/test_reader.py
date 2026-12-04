"""StatsReader queries against the synthetic fixture database."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.stats.reader import AUTO_MAX_POINTS, StatsReader
from aigod.stats.snapshot import SnapshotCopier


class _FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def reader(fixture_db: Path) -> StatsReader:
    return StatsReader(fixture_db, cache_dir=fixture_db.parent / "copies")


class CountingCopier(SnapshotCopier):
    """Counts real copies to prove the reader reuses the 5 s snapshot."""

    def __init__(self, cache_dir: Path) -> None:
        super().__init__(clock=_FakeClock(), sleep=lambda _seconds: None, cache_dir=cache_dir)
        self.copies = 0

    def _copy_and_install(self, path, now):  # type: ignore[override]
        self.copies += 1
        return super()._copy_and_install(path, now)


def test_tables_lists_the_fixture_tables(reader: StatsReader) -> None:
    assert reader.tables() == [
        "KingdomYearly1",
        "KingdomYearly10",
        "KingdomYearly5",
        "WarYearly1",
        "WorldLogMessage",
        "WorldYearly1",
    ]


def test_series_explicit_interval(reader: StatsReader) -> None:
    points = reader.series("Kingdom", 1, "population", interval=1)
    assert len(points) == 30
    assert points[0] == (1, 1000)
    assert points[-1] == (30, 1290)


def test_series_auto_picks_the_smallest_fitting_table(reader: StatsReader) -> None:
    points = reader.series("Kingdom", 1, "population")  # 30 rows fit in 200
    assert points == reader.series("Kingdom", 1, "population", interval=1)


def test_series_auto_falls_back_to_a_coarser_table(long_fixture_db: Path) -> None:
    reader = StatsReader(long_fixture_db, cache_dir=long_fixture_db.parent / "copies")
    points = reader.series("Kingdom", 1, "population")
    assert len(points) == 50  # Yearly1 has 250 rows > 200, Yearly5 has 50
    assert points[0] == (1, 1000)
    assert points[1] == (6, 1050)
    assert points[-1] == (246, 3450)


def test_series_caps_an_explicit_interval_at_max_points(long_fixture_db: Path) -> None:
    reader = StatsReader(long_fixture_db, cache_dir=long_fixture_db.parent / "copies")
    points = reader.series("Kingdom", 1, "population", interval=1)  # 250 rows
    assert len(points) <= AUTO_MAX_POINTS  # the cap is enforced in the reader
    years = [year for year, _value in points]
    assert years == sorted(set(years))
    assert points[0] == (1, 1000)
    assert points[-1] == (250, 3490)  # the newest point is always kept


def test_series_max_points_argument(reader: StatsReader) -> None:
    points = reader.series("Kingdom", 1, "population", interval=1, max_points=10)
    assert len(points) == 10
    assert points[0] == (1, 1000)
    assert points[-1] == (30, 1290)
    with pytest.raises(HubError) as info:
        reader.series("Kingdom", 1, "population", max_points=0)
    assert info.value.code == HubErrorCode.BAD_ARGS


def test_series_respects_the_year_span(reader: StatsReader) -> None:
    points = reader.series("Kingdom", 1, "population", from_year=10, to_year=20)
    assert [year for year, _value in points] == list(range(10, 21))
    single = reader.series("Kingdom", 1, "population", from_year=1, to_year=1)
    assert single == [(1, 1000)]


def test_series_world_and_war_metas(reader: StatsReader) -> None:
    world = reader.series("World", 0, "population_civ")
    assert world[0] == (1, 100)
    assert world[29] == (30, 3000)
    war = reader.series("War", 100, "deaths_attackers")
    assert len(war) == 20
    assert war[-1] == (20, 190)


def test_series_meta_names_are_case_insensitive(reader: StatsReader) -> None:
    points = reader.series("kingdom", 1, "population")
    assert points[0] == (1, 1000)


def test_series_accepts_a_numeric_string_interval(reader: StatsReader) -> None:
    points = reader.series("Kingdom", 1, "population", interval="1")
    assert points == reader.series("Kingdom", 1, "population", interval=1)
    with pytest.raises(HubError) as info:
        reader.series("Kingdom", 1, "population", interval="7")
    assert info.value.code == HubErrorCode.BAD_ARGS
    assert "unknown interval 7" in info.value.message


def test_series_unknown_id_returns_no_points(reader: StatsReader) -> None:
    assert reader.series("Kingdom", 999, "population") == []


@pytest.mark.parametrize(
    ("kwargs", "message_part"),
    [
        ({"meta": "Village"}, "unknown meta Village"),
        ({"field": "nonsense"}, "unknown field nonsense"),
        ({"interval": 7}, "unknown interval 7"),
        ({"from_year": 0}, "from_year must be >= 1"),
        ({"from_year": 10, "to_year": 5}, "from_year must be <= to_year"),
        ({"interval": "fast"}, 'interval must be an integer or "auto"'),
    ],
)
def test_series_rejects_bad_arguments(reader: StatsReader, kwargs: dict, message_part: str) -> None:
    base = {"meta": "Kingdom", "id": 1, "field": "population"}
    with pytest.raises(HubError) as info:
        reader.series(**{**base, **kwargs})
    assert info.value.code == HubErrorCode.BAD_ARGS
    assert message_part in info.value.message


def test_series_rejects_non_integer_id(reader: StatsReader) -> None:
    with pytest.raises(HubError) as info:
        reader.series("Kingdom", "1", "population")  # type: ignore[arg-type]
    assert info.value.code == HubErrorCode.BAD_ARGS


def test_latest_returns_the_full_last_row(reader: StatsReader) -> None:
    row = reader.latest("Kingdom", 1)
    assert row["year"] == 30
    assert row["population"] == 1290
    assert row["deaths"] == 29 % 7
    assert row["timestamp"] == 29 * 60
    # The real column names are all there.
    assert row["deaths_divine"] == 0
    assert row["renown"] == 30


def test_latest_of_a_dead_object_keeps_its_last_year(reader: StatsReader) -> None:
    row = reader.latest("Kingdom", 2)
    assert row["year"] == 10
    assert row["population"] == 545


def test_latest_of_an_unknown_id_is_empty(reader: StatsReader) -> None:
    assert reader.latest("Kingdom", 999) == {}


def test_top_ranks_only_alive_objects_by_default(reader: StatsReader) -> None:
    # Kingdom 2 died at year 10, so it has no row at the newest year 30.
    entries = reader.top("Kingdom", "population", n=5)
    assert entries == [{"id": 1, "year": 30, "population": 1290}]
    assert reader.top("Kingdom", "population", n=1) == entries[:1]


def test_top_alive_only_false_ranks_extinct_objects_too(reader: StatsReader) -> None:
    entries = reader.top("Kingdom", "population", n=5, alive_only=False)
    assert entries == [
        {"id": 1, "year": 30, "population": 1290},
        {"id": 2, "year": 10, "population": 545},
    ]


def test_top_rejects_bad_arguments(reader: StatsReader) -> None:
    with pytest.raises(HubError) as info:
        reader.top("Kingdom", "nonsense", n=5)
    assert info.value.code == HubErrorCode.BAD_ARGS
    with pytest.raises(HubError) as info:
        reader.top("Kingdom", "population", n=0)
    assert info.value.code == HubErrorCode.BAD_ARGS
    with pytest.raises(HubError) as info:
        reader.top("Kingdom", "population", n=5, alive_only="yes")  # type: ignore[arg-type]
    assert info.value.code == HubErrorCode.BAD_ARGS


def test_log_messages_after_a_timestamp(reader: StatsReader) -> None:
    messages = reader.log_messages(0)
    assert [message["timestamp"] for message in messages] == [2, 2, 125, 245, 305, 600]
    assert [message["asset_id"] for message in messages][:2] == [
        "kingdom_new",
        "kingdom_new",
    ]
    assert [message["special1"] for message in messages][:2] == ["Alpha", "Beta"]


def test_log_messages_keep_null_places_and_years(reader: StatsReader) -> None:
    messages = reader.log_messages(200)
    assert [message["asset_id"] for message in messages] == [
        "diplomacy_war_started",
        "kingdom_destroyed",
        "kingdom_killed",
    ]
    war_started, destroyed, killed = messages
    assert war_started["x"] is None and war_started["y"] is None
    assert war_started["unit_id"] == -1
    assert war_started["year"] == 5
    assert destroyed["x"] is None
    assert killed["x"] == 12 and killed["y"] == 13
    assert killed["year"] == 11


def test_log_messages_limit(reader: StatsReader) -> None:
    assert len(reader.log_messages(0, limit=3)) == 3
    with pytest.raises(HubError) as info:
        reader.log_messages(0, limit=0)
    assert info.value.code == HubErrorCode.BAD_ARGS


def test_log_messages_pages_a_same_second_burst_without_loss(burst_db: Path) -> None:
    """Five messages in one second, limit 2, paged to the end: all 5 once."""
    reader = StatsReader(burst_db, cache_dir=burst_db.parent / "copies")
    seen: list[tuple[int, int]] = []
    after_timestamp, after_rowid = 0, None
    for _ in range(10):
        page = reader.log_messages(after_timestamp, after_rowid, limit=2)
        if not page:
            break
        for message in page:
            assert isinstance(message["rowid"], int)
            seen.append((message["timestamp"], message["rowid"]))
        last = page[-1]
        after_timestamp, after_rowid = last["timestamp"], last["rowid"]
    assert [timestamp for timestamp, _rowid in seen] == [7] * 5
    assert len({rowid for _timestamp, rowid in seen}) == 5


def test_log_messages_timestamp_cursor_skips_a_same_second_burst(burst_db: Path) -> None:
    """The old timestamp-only cursor is unchanged: it can skip same-second rows."""
    reader = StatsReader(burst_db, cache_dir=burst_db.parent / "copies")
    first_page = reader.log_messages(0, limit=2)
    assert [message["timestamp"] for message in first_page] == [7, 7]
    assert reader.log_messages(7) == []


def test_log_messages_cursor_reset_returns_from_the_start(burst_db: Path) -> None:
    """After a world load the caller resets the cursor and reads from row one."""
    reader = StatsReader(burst_db, cache_dir=burst_db.parent / "copies")
    page = reader.log_messages(0, None, limit=2)
    last = page[-1]
    rest = reader.log_messages(last["timestamp"], last["rowid"], limit=10)
    assert len(rest) == 3
    # Reset: `after_rowid=None` with the old timestamp skips the burst...
    assert reader.log_messages(last["timestamp"], None, limit=10) == []
    # ...and a full reset (timestamp 0, no rowid) returns everything again.
    again = reader.log_messages(0, None, limit=10)
    assert [message["rowid"] for message in again][:2] == [m["rowid"] for m in page]
    assert len(again) == 5


def test_log_messages_rejects_bad_cursor_arguments(reader: StatsReader) -> None:
    with pytest.raises(HubError) as info:
        reader.log_messages(0, after_rowid="one")  # type: ignore[arg-type]
    assert info.value.code == HubErrorCode.BAD_ARGS
    with pytest.raises(HubError) as info:
        reader.log_messages("now")  # type: ignore[arg-type]
    assert info.value.code == HubErrorCode.BAD_ARGS


def test_missing_database_fails_on_use_not_on_construction(tmp_path: Path) -> None:
    missing = tmp_path / "missing.s3db"
    reader = StatsReader(missing)  # no I/O at startup
    with pytest.raises(HubError) as info:
        reader.tables()
    assert info.value.code == HubErrorCode.NOT_FOUND
    assert str(missing) in info.value.message


def test_reader_reuses_the_snapshot_copy(fixture_db: Path) -> None:
    copier = CountingCopier(cache_dir=fixture_db.parent / "copies")
    reader = StatsReader(fixture_db, copier=copier)
    assert reader.tables()
    assert reader.latest("Kingdom", 1)["year"] == 30
    assert copier.copies == 1


def test_empty_tables_return_empty_results(empty_db: Path) -> None:
    reader = StatsReader(empty_db, cache_dir=empty_db.parent / "copies")
    assert reader.series("Kingdom", 1, "population") == []
    assert reader.latest("Kingdom", 1) == {}
    assert reader.top("Kingdom", "population") == []
    assert reader.top("Kingdom", "population", alive_only=False) == []
    assert reader.log_messages(0) == []


def test_paths_with_special_characters_work(tmp_path: Path, fixture_db: Path) -> None:
    parent = tmp_path / "weird #50% dir"
    parent.mkdir()
    db = parent / "stats.s3db"
    shutil.copyfile(fixture_db, db)
    reader = StatsReader(db, cache_dir=parent / "copies")
    assert "KingdomYearly1" in reader.tables()
    assert reader.latest("Kingdom", 1)["year"] == 30
    reader.close()
    assert list((parent / "copies").glob("aigod-stats-*.s3db")) == []


def test_close_sweeps_the_snapshot_copies(fixture_db: Path) -> None:
    reader = StatsReader(fixture_db, cache_dir=fixture_db.parent / "copies")
    assert reader.latest("Kingdom", 1)["year"] == 30
    reader.close()
    reader.close()  # idempotent
    assert list((fixture_db.parent / "copies").glob("aigod-stats-*.s3db")) == []


def test_auto_max_points_constant() -> None:
    assert AUTO_MAX_POINTS == 200


class _GapCopier(SnapshotCopier):
    """Runs a hook right after `snapshot_copy` returns, before the reader opens."""

    def __init__(self, cache_dir: Path, clock: _FakeClock) -> None:
        super().__init__(clock=clock, sleep=lambda _seconds: None, cache_dir=cache_dir)
        self.clock = clock
        self.after_copy: list = []

    def snapshot_copy(self, path):  # type: ignore[override]
        result = super().snapshot_copy(path)
        if self.after_copy:
            self.after_copy.pop(0)(result)
        return result


def test_a_recopy_between_snapshot_copy_and_connect_still_succeeds(fixture_db: Path) -> None:
    clock = _FakeClock()
    copier = _GapCopier(fixture_db.parent / "copies", clock)
    reader = StatsReader(fixture_db, copier=copier)
    assert reader.tables()  # a first copy exists
    clock.now += 5.0  # the next call re-copies and retires the old copy

    def other_thread_recopies(_first_path: Path) -> None:
        clock.now += 5.0  # another thread re-copies inside the gap
        SnapshotCopier.snapshot_copy(copier, fixture_db)

    copier.after_copy.append(other_thread_recopies)
    assert reader.latest("Kingdom", 1)["year"] == 30  # no raw OperationalError
    reader.close()


def test_connect_retries_once_when_the_copy_vanished(fixture_db: Path) -> None:
    clock = _FakeClock()
    copier = _GapCopier(fixture_db.parent / "copies", clock)
    reader = StatsReader(fixture_db, copier=copier)
    copier.after_copy.append(lambda path: path.unlink())  # gone before the open
    assert reader.latest("Kingdom", 1)["year"] == 30  # the retry copies afresh
    reader.close()


def test_connect_failing_twice_is_an_internal_hub_error(fixture_db: Path) -> None:
    clock = _FakeClock()
    copier = _GapCopier(fixture_db.parent / "copies", clock)
    reader = StatsReader(fixture_db, copier=copier)
    copier.after_copy.extend([lambda path: path.unlink(), lambda path: path.unlink()])
    with pytest.raises(HubError) as info:
        reader.tables()
    assert info.value.code == HubErrorCode.INTERNAL
    assert "after 2 tries" in info.value.message
    assert str(fixture_db) in info.value.message
