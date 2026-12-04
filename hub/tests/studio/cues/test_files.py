"""atomic_write_text tests: unique temp names, retry, and cleanup."""

from __future__ import annotations

import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from aigod.studio.cues._files import atomic_write_text


def test_replaces_content_and_leaves_no_temp(tmp_path: Path) -> None:
    target = tmp_path / "data.json"
    target.write_text("old\n", encoding="utf-8")
    atomic_write_text(target, "new\n")
    assert target.read_text(encoding="utf-8") == "new\n"
    assert list(tmp_path.glob("*.tmp")) == []


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX replaces files a reader holds open")
def test_replaces_target_a_reader_holds_open(tmp_path: Path) -> None:
    target = tmp_path / "episode.json"
    target.write_text("original\n", encoding="utf-8")
    with target.open("r", encoding="utf-8") as handle:
        atomic_write_text(target, "new\n")
        assert handle.read() == "original\n"
    assert target.read_text(encoding="utf-8") == "new\n"
    assert list(tmp_path.glob("*.tmp")) == []


@pytest.mark.skipif(sys.platform != "win32", reason="Windows sharing violation blocks the replace")
def test_sharing_violation_raises_and_cleans_up(tmp_path: Path) -> None:
    """A reader holding the target makes every replace retry fail on Windows."""
    target = tmp_path / "episode.json"
    target.write_text("original\n", encoding="utf-8")
    with target.open("r", encoding="utf-8") as handle:
        handle.read()
        with pytest.raises(PermissionError):
            atomic_write_text(target, "new\n")
    assert target.read_text(encoding="utf-8") == "original\n"
    assert list(tmp_path.glob("*.tmp")) == []


def test_concurrent_writers_never_share_a_temp_name(tmp_path: Path) -> None:
    target = tmp_path / "episode.json"
    target.write_text("start\n", encoding="utf-8")
    payloads = [f"writer-{index}\n" for index in range(8)]
    barrier = threading.Barrier(8)

    def write(payload: str) -> None:
        barrier.wait(timeout=5.0)
        atomic_write_text(target, payload)

    with ThreadPoolExecutor(max_workers=8) as pool:
        for _ in pool.map(write, payloads):
            pass
    assert target.read_text(encoding="utf-8") in payloads
    assert list(tmp_path.glob("*.tmp")) == []
