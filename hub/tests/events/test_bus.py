"""Publish, eager subscriptions, a full queue, and a bad predicate."""

from __future__ import annotations

import asyncio
import gc
import logging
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


def _bus(tmp_path, *, writer=None, now=None) -> InMemoryEventBus:
    episode = Episode.create(tmp_path, "live", now=WALL)
    return InMemoryEventBus(
        episode,
        IMPORTANCE,
        clock_of=lambda: FixedClock(WALL, rec=3.0),
        writer=writer,
        now=now,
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


async def test_subscribe_then_publish_then_iterate(tmp_path) -> None:
    """Registration happens in subscribe(), not on the first __anext__."""
    bus = _bus(tmp_path, writer=MemoryWriter())
    sub = bus.subscribe()
    await bus.publish_hub("city_new", text="rose")
    event = await asyncio.wait_for(sub.__anext__(), timeout=1)
    assert event.type == "city_new"
    assert event.text == "rose"
    assert sub.dropped == 0
    await sub.aclose()
    assert bus._subscribers == []
    await sub.aclose()


async def test_async_with_unregisters(tmp_path) -> None:
    bus = _bus(tmp_path, writer=MemoryWriter())
    async with bus.subscribe() as sub:
        await bus.publish_hub("note", text="hi")
        event = await sub.__anext__()
        assert event.text == "hi"
    assert bus._subscribers == []


def test_an_abandoned_subscription_unregisters(tmp_path) -> None:
    bus = _bus(tmp_path, writer=MemoryWriter())
    sub = bus.subscribe()
    assert len(bus._subscribers) == 1
    del sub
    gc.collect()
    assert bus._subscribers == []


async def test_a_raising_predicate_is_skipped(tmp_path, caplog) -> None:
    bus = _bus(tmp_path, writer=MemoryWriter())

    def boom(_event: Event) -> bool:
        raise RuntimeError("nope")

    bad = bus.subscribe(boom)
    good = bus.subscribe()
    with caplog.at_level(logging.ERROR, logger="aigod.events.bus"):
        await bus.publish_hub("note", text="ok")
    event = await good.__anext__()
    assert event.text == "ok"
    assert bad.dropped == 0
    assert any("subscriber predicate failed" in record.message for record in caplog.records)


async def test_god_action_is_remembered_before_fanout(tmp_path) -> None:
    bus = _bus(tmp_path, writer=MemoryWriter())
    seen: list[int] = []

    def spy(event: Event) -> bool:
        if event.type == "god_action":
            seen.append(len(bus._attributor._actions))
        return False

    sub = bus.subscribe(spy)
    await bus.publish_hub(
        "god_action",
        text="acted",
        caused_by="ignis",
        year=3,
        game_time=9.0,
        x=1,
        y=2,
    )
    assert seen == [1]
    await sub.aclose()


async def test_overflow_warning_is_rate_limited(tmp_path, caplog) -> None:
    times = [0.0]
    bus = _bus(tmp_path, writer=MemoryWriter(), now=lambda: times[0])
    sub = bus.subscribe()
    with caplog.at_level(logging.WARNING, logger="aigod.events.bus"):
        for index in range(SUBSCRIBER_QUEUE_LIMIT + 3):
            await bus.publish_hub("note", text=f"n{index}")
        assert sub.dropped == 3
        assert _overflows(caplog) == 1
        times[0] = 30.0
        await bus.publish_hub("note", text="later")
    assert sub.dropped == 4
    assert _overflows(caplog) == 2


def _overflows(caplog) -> int:
    return sum(1 for record in caplog.records if "subscriber queue overflow" in record.message)


async def _until(ready) -> None:
    for _ in range(50):
        if ready():
            return
        await asyncio.sleep(0)
    raise AssertionError("condition was not met")
