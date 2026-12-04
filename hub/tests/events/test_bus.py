"""Publish, predicate subscribe, fan-out, and a full subscriber queue."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

from events_support import MemoryWriter

from aigod.contracts.config import ImportanceConfig
from aigod.contracts.events import Event, EventSource
from aigod.core.episode import Episode, JsonlReader
from aigod.core.testing import FixedClock
from aigod.events.bus import SUBSCRIBER_QUEUE_LIMIT, InMemoryEventBus
from aigod.events.filters import make_filter

WALL = datetime(2026, 12, 4, 12, 0, 0, tzinfo=UTC)
IMPORTANCE = ImportanceConfig(importance={"god_spoke": 35}, attribution={})


def _bus(tmp_path, *, writer=None) -> InMemoryEventBus:
    episode = Episode.create(tmp_path, "live", now=WALL)
    return InMemoryEventBus(
        episode,
        IMPORTANCE,
        clock_of=lambda: FixedClock(WALL, rec=3.0),
        writer=writer,
    )


async def test_subscribe_takes_a_predicate(tmp_path) -> None:
    writer = MemoryWriter()
    bus = _bus(tmp_path, writer=writer)
    seen: list[Event] = []

    async def follow() -> None:
        async for event in bus.subscribe(lambda event: event.type == "city_new"):
            seen.append(event)
            return

    task = asyncio.create_task(follow())
    await _until(lambda: bus._subscribers)
    await bus.publish_hub("king_killed", text="a king died", source=EventSource.hub)
    await bus.publish_hub("city_new", text="a city rose")
    await asyncio.wait_for(task, timeout=2)
    assert [event.type for event in seen] == ["city_new"]
    assert seen[0].seq == 2
    assert writer.models[0].seq == 1


async def test_make_filter_matches_every_constraint(tmp_path) -> None:
    bus = _bus(tmp_path, writer=MemoryWriter())
    predicate = make_filter(
        types=("king_*",),
        min_importance=70,
        kingdom_ids=(1,),
        near=(0, 0, 10),
        sources=(EventSource.hub,),
    )
    seen: list[Event] = []

    async def follow() -> None:
        async for event in bus.subscribe(predicate):
            seen.append(event)
            return

    task = asyncio.create_task(follow())
    await _until(lambda: bus._subscribers)
    await bus.publish_hub(
        "king_killed",
        text="close but quiet",
        importance=10,
        x=0,
        y=0,
        kingdom_ids=[1],
    )
    await bus.publish_hub(
        "king_killed",
        text="right kind, wrong place",
        importance=70,
        x=100,
        y=0,
        kingdom_ids=[1],
    )
    await bus.publish_hub(
        "king_killed",
        text="the match",
        importance=80,
        x=3,
        y=4,
        kingdom_ids=[1],
    )
    await asyncio.wait_for(task, timeout=2)
    assert [event.text for event in seen] == ["the match"]


async def test_two_subscribers_both_receive_the_event(tmp_path) -> None:
    bus = _bus(tmp_path, writer=MemoryWriter())
    first: list[Event] = []
    second: list[Event] = []

    async def collect(bucket: list[Event]) -> None:
        async for event in bus.subscribe():
            bucket.append(event)
            return

    tasks = [asyncio.create_task(collect(first)), asyncio.create_task(collect(second))]
    await _until(lambda: len(bus._subscribers) == 2)
    await bus.publish_hub("god_spoke", text="hello")
    await asyncio.wait(tasks, timeout=2)
    assert first[0].text == "hello"
    assert second[0].text == "hello"
    assert first[0].importance == 35
    assert first[0].rec_time == 3.0


async def test_a_full_queue_drops_the_oldest(tmp_path) -> None:
    bus = _bus(tmp_path, writer=MemoryWriter())
    seen: list[Event] = []
    got_one = asyncio.Event()
    release = asyncio.Event()

    async def follow() -> None:
        async for event in bus.subscribe():
            seen.append(event)
            if not got_one.is_set():
                got_one.set()
                await release.wait()

    task = asyncio.create_task(follow())
    await _until(lambda: bus._subscribers)
    await bus.publish_hub("note", text="first")
    await got_one.wait()
    for index in range(SUBSCRIBER_QUEUE_LIMIT + 1):
        await bus.publish_hub("note", text=f"n{index}")
    assert bus.drops == 1
    release.set()
    await _until(lambda: len(seen) == SUBSCRIBER_QUEUE_LIMIT + 1)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    seqs = [event.seq for event in seen]
    assert seqs[0] == 1
    assert 2 not in seqs
    assert seqs[-1] == SUBSCRIBER_QUEUE_LIMIT + 2


async def test_seq_continues_from_the_log(tmp_path) -> None:
    episode = Episode.create(tmp_path, "live", now=WALL)

    def clock() -> FixedClock:
        return FixedClock(WALL, rec=None)

    first = InMemoryEventBus(episode, IMPORTANCE, clock_of=clock)
    await first.publish_hub("note", text="one")
    second = InMemoryEventBus(episode, IMPORTANCE, clock_of=clock)
    event = await second.publish_hub("note", text="two")
    assert event.seq == 2
    rows = list(JsonlReader(episode.path / "events.jsonl", Event))
    assert [row.seq for row in rows] == [1, 2]
    assert rows[1].text == "two"


async def _until(ready) -> None:
    for _ in range(50):
        if ready():
            return
        await asyncio.sleep(0)
    raise AssertionError("condition was not met")
