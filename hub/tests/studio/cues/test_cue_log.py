"""CueLog tests: ids, close, the closed rewrite, and concurrent adds."""

from __future__ import annotations

import asyncio
import logging
import threading
from datetime import UTC, datetime
from pathlib import Path

import pytest
from cues_support import WALL, FlakyWriter, make_episode_clock

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.studio import Cue, CueKind
from aigod.core.episode import Episode, JsonlReader
from aigod.core.testing import FixedClock
from aigod.studio.cues import CueLog
from aigod.studio.cues import log as cues_log_module


def make_clock(rec: float | None = 0.0) -> FixedClock:
    return FixedClock(datetime(2026, 12, 3, 19, 40, 0, tzinfo=UTC), rec=rec)


def read_cues(path: Path) -> list[Cue]:
    return list(JsonlReader(path, Cue))


async def test_add_assigns_sequential_ids(episode: Episode) -> None:
    log = CueLog(make_clock(10.0), episode)
    first = await log.add(CueKind.speech, text="Hello")
    second = await log.add(CueKind.chapter, text="The war begins")
    third = await log.add(CueKind.marker)
    assert first.cue_id == "c000001"
    assert second.cue_id == "c000002"
    assert third.cue_id == "c000003"
    cues = read_cues(episode.path / "cues.jsonl")
    assert [cue.cue_id for cue in cues] == ["c000001", "c000002", "c000003"]
    assert cues[0].text == "Hello"
    assert cues[0].start_rec == 10.0


async def test_add_passes_fields(episode: Episode) -> None:
    log = CueLog(make_clock(5.0), episode)
    cue = await log.add(
        CueKind.speech,
        god_id="ignis",
        text="Burn",
        emotion="angry",
        audio_path="audio/c000001.wav",
        x=120,
        y=80,
        params={"mood": "fire"},
    )
    assert cue.god_id == "ignis"
    assert cue.emotion == "angry"
    assert cue.audio_path == "audio/c000001.wav"
    assert (cue.x, cue.y) == (120, 80)
    assert cue.params == {"mood": "fire"}
    stored = read_cues(episode.path / "cues.jsonl")[0]
    assert stored == cue


async def test_add_returns_a_copy_of_the_stored_cue(episode: Episode) -> None:
    log = CueLog(make_clock(5.0), episode)
    cue = await log.add(CueKind.speech, text="Burn", params={"mood": "fire"})
    cue.end_rec = 99.0
    cue.params["extra"] = True
    stored = read_cues(episode.path / "cues.jsonl")[0]
    assert stored.end_rec is None
    assert stored.params == {"mood": "fire"}


async def test_add_with_end_rec(episode: Episode) -> None:
    log = CueLog(make_clock(0.0), episode)
    cue = await log.add(CueKind.sfx, start_rec=1.0, end_rec=2.5)
    assert cue.start_rec == 1.0
    assert cue.end_rec == 2.5


async def test_add_rejects_unknown_fields(episode: Episode) -> None:
    log = CueLog(make_clock(0.0), episode)
    with pytest.raises(HubError) as exc:
        await log.add(CueKind.marker, bogus="nope")
    assert exc.value.code == HubErrorCode.BAD_ARGS
    assert (episode.path / "cues.jsonl").read_text(encoding="utf-8") == ""


async def test_add_without_recording_needs_start_rec(episode: Episode) -> None:
    log = CueLog(make_clock(None), episode)
    with pytest.raises(HubError) as exc:
        await log.add(CueKind.marker)
    assert exc.value.code == HubErrorCode.BAD_ARGS
    cue = await log.add(CueKind.marker, start_rec=0.0)
    assert cue.start_rec == 0.0


async def test_close_fills_end_from_clock(episode: Episode) -> None:
    clock = make_clock(10.0)
    log = CueLog(clock, episode)
    cue = await log.add(CueKind.speech, text="Hello")
    clock.advance(3.0)
    closed = await log.close(cue.cue_id)
    assert closed is not cue
    assert closed.end_rec == 13.0
    assert cue.end_rec is None


async def test_close_with_explicit_end(episode: Episode) -> None:
    log = CueLog(make_clock(0.0), episode)
    cue = await log.add(CueKind.speech, text="Hello")
    closed = await log.close(cue.cue_id, end_rec=8.0)
    assert closed.end_rec == 8.0
    stored = read_cues(episode.path / "cues.jsonl")[0]
    assert stored.end_rec is None  # the append-only file keeps the open line


async def test_close_rejects_bad_state(episode: Episode) -> None:
    clock = make_clock(0.0)
    log = CueLog(clock, episode)
    cue = await log.add(CueKind.speech, text="Hello")
    with pytest.raises(HubError) as exc:
        await log.close("c999999")
    assert exc.value.code == HubErrorCode.NOT_FOUND
    await log.close(cue.cue_id, end_rec=5.0)
    with pytest.raises(HubError) as exc:
        await log.close(cue.cue_id, end_rec=6.0)
    assert exc.value.code == HubErrorCode.BAD_ARGS
    other = await log.add(CueKind.speech, text="Later", start_rec=100.0)
    with pytest.raises(HubError) as exc:
        await log.close(other.cue_id, end_rec=50.0)
    assert exc.value.code == HubErrorCode.BAD_ARGS


async def test_finish_closes_open_cues_at_end_time(episode: Episode) -> None:
    clock = make_clock(0.0)
    log = CueLog(clock, episode)
    await log.add(CueKind.speech, text="Open")
    closed_cue = await log.add(CueKind.speech, text="Closed")
    await log.close(closed_cue.cue_id, end_rec=20.0)
    clock.advance(50.0)
    closed_path = await log.finish()
    assert closed_path == episode.path / "cues.closed.jsonl"
    cues = read_cues(closed_path)
    assert [cue.cue_id for cue in cues] == ["c000001", "c000002"]
    assert all(cue.end_rec is not None for cue in cues)
    assert cues[0].end_rec == 50.0
    assert cues[1].end_rec == 20.0


async def test_finish_accepts_explicit_end_rec(episode: Episode) -> None:
    log = CueLog(make_clock(None), episode)
    await log.add(CueKind.speech, text="Open", start_rec=12.0)
    closed_path = await log.finish(end_rec=30.0)
    cues = read_cues(closed_path)
    assert cues[0].end_rec == 30.0


async def test_finish_needs_end_rec_when_not_recording(episode: Episode) -> None:
    log = CueLog(make_clock(None), episode)
    with pytest.raises(HubError) as exc:
        await log.finish()
    assert exc.value.code == HubErrorCode.BAD_ARGS


async def test_finish_empty_log_writes_empty_file(episode: Episode) -> None:
    log = CueLog(make_clock(0.0), episode)
    closed_path = await log.finish(end_rec=0.0)
    assert closed_path.is_file()
    assert closed_path.read_text(encoding="utf-8") == ""


async def test_finish_rejects_further_cues(episode: Episode) -> None:
    log = CueLog(make_clock(0.0), episode)
    cue = await log.add(CueKind.speech, text="Hello")
    await log.finish(end_rec=10.0)
    assert log.finished
    with pytest.raises(HubError) as exc:
        await log.add(CueKind.marker)
    assert exc.value.code == HubErrorCode.BAD_ARGS
    with pytest.raises(HubError):
        await log.close(cue.cue_id, end_rec=11.0)
    with pytest.raises(HubError):
        await log.finish(end_rec=12.0)


async def test_late_add_and_close_during_finish_raise(
    episode: Episode, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A cue that slips past the finished check must not land in one file only."""
    log = CueLog(make_clock(0.0), episode)
    early = await log.add(CueKind.marker, text="Early")
    write_started = threading.Event()
    write_gate = threading.Event()
    real_write = cues_log_module.atomic_write_text

    def gated_write(path: Path, text: str) -> None:
        write_started.set()
        write_gate.wait(timeout=5.0)
        real_write(path, text)

    monkeypatch.setattr(cues_log_module, "atomic_write_text", gated_write)

    finish_task = asyncio.create_task(log.finish(end_rec=10.0))
    for _ in range(500):
        if write_started.is_set():
            break
        await asyncio.sleep(0.01)
    assert write_started.is_set()

    add_task = asyncio.create_task(log.add(CueKind.marker, text="Late"))
    close_task = asyncio.create_task(log.close(early.cue_id, end_rec=9.0))
    await asyncio.sleep(0.05)  # both are now parked on the log lock
    write_gate.set()
    await finish_task

    with pytest.raises(HubError) as add_exc:
        await add_task
    assert add_exc.value.code == HubErrorCode.BAD_ARGS
    with pytest.raises(HubError) as close_exc:
        await close_task
    assert close_exc.value.code == HubErrorCode.BAD_ARGS
    assert [cue.cue_id for cue in read_cues(episode.path / "cues.jsonl")] == ["c000001"]
    assert [cue.cue_id for cue in read_cues(episode.path / "cues.closed.jsonl")] == ["c000001"]


async def test_add_updates_state_only_after_the_write(episode: Episode) -> None:
    """A failed write leaves the id and the cue list untouched (finding 2)."""
    writer = FlakyWriter(episode.path / "cues.jsonl", fail_count=1)
    log = CueLog(make_clock(0.0), episode, writer=writer)
    with pytest.raises(OSError):
        await log.add(CueKind.marker)
    assert (episode.path / "cues.jsonl").read_text(encoding="utf-8") == ""
    retry = await log.add(CueKind.marker)
    assert retry.cue_id == "c000001"
    assert [cue.cue_id for cue in read_cues(episode.path / "cues.jsonl")] == ["c000001"]


async def test_reopened_log_resumes_ids_and_keeps_old_cues(episode: Episode) -> None:
    """A reopened episode continues its ids and keeps its cues (finding 4)."""
    first = CueLog(make_clock(0.0), episode)
    await first.add(CueKind.marker, text="One", start_rec=1.0)
    await first.add(CueKind.marker, text="Two", start_rec=2.0)

    reopened = CueLog(make_clock(0.0), episode)
    third = await reopened.add(CueKind.marker, text="Three", start_rec=3.0)
    assert third.cue_id == "c000003"
    closed_old = await reopened.close("c000001", end_rec=5.0)
    assert closed_old.end_rec == 5.0
    closed_path = await reopened.finish(end_rec=9.0)
    assert [cue.cue_id for cue in read_cues(closed_path)] == [
        "c000001",
        "c000002",
        "c000003",
    ]
    assert [cue.end_rec for cue in read_cues(closed_path)] == [5.0, 9.0, 9.0]
    assert [cue.cue_id for cue in read_cues(episode.path / "cues.jsonl")] == [
        "c000001",
        "c000002",
        "c000003",
    ]


async def test_reopened_log_truncates_a_torn_last_line(
    episode: Episode, caplog: pytest.LogCaptureFixture
) -> None:
    """A torn last line is skipped, logged, and cut from the file (finding 4)."""
    path = episode.path / "cues.jsonl"
    good = Cue(cue_id="c000001", kind=CueKind.marker, start_rec=1.0)
    path.write_text(good.model_dump_json() + "\n" + '{"cue_id": "c0000', encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="aigod.studio.cues.log"):
        log = CueLog(make_clock(0.0), episode)
    assert any("torn" in record.getMessage() for record in caplog.records)

    fresh = await log.add(CueKind.marker, start_rec=2.0)
    assert fresh.cue_id == "c000002"  # the torn fragment consumed no id
    assert path.read_text(encoding="utf-8").endswith("\n")
    assert [cue.cue_id for cue in read_cues(path)] == ["c000001", "c000002"]


async def test_reopened_log_keeps_a_cue_that_only_lacks_its_newline(episode: Episode) -> None:
    path = episode.path / "cues.jsonl"
    good = Cue(cue_id="c000001", kind=CueKind.marker, start_rec=1.0)
    path.write_text(good.model_dump_json() + "\n" + good.model_dump_json(), encoding="utf-8")
    log = CueLog(make_clock(0.0), episode)
    assert path.read_text(encoding="utf-8").endswith("\n")
    fresh = await log.add(CueKind.marker, start_rec=2.0)
    assert fresh.cue_id == "c000002"
    assert [cue.cue_id for cue in read_cues(path)] == ["c000001", "c000001", "c000002"]


async def test_reopened_log_drops_an_unparseable_last_line(
    episode: Episode, caplog: pytest.LogCaptureFixture
) -> None:
    path = episode.path / "cues.jsonl"
    good = Cue(cue_id="c000001", kind=CueKind.marker, start_rec=1.0)
    path.write_text(good.model_dump_json() + "\nnot json at all\n", encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="aigod.studio.cues.log"):
        log = CueLog(make_clock(0.0), episode)
    assert any("unparseable" in record.getMessage() for record in caplog.records)

    fresh = await log.add(CueKind.marker, start_rec=2.0)
    assert fresh.cue_id == "c000002"
    assert [cue.cue_id for cue in read_cues(path)] == ["c000001", "c000002"]


async def test_reopened_log_rejects_corrupt_middle_lines(episode: Episode) -> None:
    path = episode.path / "cues.jsonl"
    good = Cue(cue_id="c000001", kind=CueKind.marker, start_rec=1.0)
    other = Cue(cue_id="c000002", kind=CueKind.marker, start_rec=2.0)
    path.write_text(
        good.model_dump_json() + "\nbroken\n" + other.model_dump_json() + "\n",
        encoding="utf-8",
    )
    with pytest.raises(HubError) as exc:
        CueLog(make_clock(0.0), episode)
    assert exc.value.code == HubErrorCode.INTERNAL


async def test_finish_and_close_fall_back_to_the_final_rec_time(episode: Episode) -> None:
    """After a stop, the stored final time stands in for rec_time (finding 5)."""
    clock, monotonic = make_episode_clock(episode)
    log = CueLog(clock, episode)
    clock.start_recording(WALL)
    open_cue = await log.add(CueKind.speech, text="Open")
    monotonic.advance(12.0)
    clock.pause()
    monotonic.advance(8.0)
    clock.resume()
    end = clock.stop_recording()
    assert end == 12.0  # paused time is excluded

    closed = await log.close(open_cue.cue_id)
    assert closed.end_rec == 12.0
    closed_path = await log.finish()
    cues = read_cues(closed_path)
    assert [cue.end_rec for cue in cues] == [12.0]


async def test_stop_then_finish_with_explicit_end(episode: Episode) -> None:
    """The p02 sequence: end = stop_recording(); finish(end) (finding 5)."""
    clock, monotonic = make_episode_clock(episode)
    log = CueLog(clock, episode)
    clock.start_recording(WALL)
    await log.add(CueKind.speech, text="Open")
    monotonic.advance(30.0)
    end = clock.stop_recording()
    closed_path = await log.finish(end)
    cues = read_cues(closed_path)
    assert cues[0].end_rec == 30.0


async def test_concurrent_adds_keep_unique_ids_and_valid_lines(episode: Episode) -> None:
    log = CueLog(make_clock(0.0), episode)

    async def add_many(worker: int) -> list[str]:
        ids = []
        for index in range(4):
            cue = await log.add(CueKind.marker, text=f"w{worker}-{index}")
            ids.append(cue.cue_id)
            await asyncio.sleep(0)
        return ids

    results = await asyncio.gather(*(add_many(worker) for worker in range(8)))
    ids = [cue_id for worker_ids in results for cue_id in worker_ids]
    expected = [f"c{index:06d}" for index in range(1, 33)]
    assert len(ids) == 32
    assert sorted(ids) == expected
    assert len(set(ids)) == 32
    cues = read_cues(episode.path / "cues.jsonl")
    assert len(cues) == 32
    assert [cue.cue_id for cue in cues] == expected
