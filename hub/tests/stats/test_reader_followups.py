"""Stats reader follow-ups of WP h12 (x11 items 3 and 4)."""

from __future__ import annotations

import shutil
from pathlib import Path

from aigod.stats.reader import StatsReader


def test_count_log_without_assets_returns_nothing_and_reads_no_database(tmp_path: Path) -> None:
    """An empty list is 0 for every asset, so the reader never opens the file."""
    reader = StatsReader(tmp_path / "missing.s3db", cache_dir=tmp_path / "copies")

    try:
        assert reader.count_log([], 0, 600) == {}
        assert reader.count_log([], 600, 0) == {}
    finally:
        reader.close()


def test_a_deleted_cache_folder_is_recreated_on_the_next_read(fixture_db: Path) -> None:
    cache_dir = fixture_db.parent / "copies"
    reader = StatsReader(fixture_db, cache_dir=cache_dir)
    try:
        assert reader.count_log(["kingdom_new"], 0, 600) == {"kingdom_new": 2}

        shutil.rmtree(cache_dir)
        assert not cache_dir.exists()

        assert reader.count_log(["kingdom_new"], 0, 600) == {"kingdom_new": 2}
        assert cache_dir.is_dir()
        assert list(cache_dir.glob("aigod-stats-*.s3db"))
    finally:
        reader.close()
