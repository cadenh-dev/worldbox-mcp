"""x10 follow-ups for the h09 subscriptions: the drop count and stored lines.

The drop count belongs to the god's active subscriptions.
`read_recent` must return every record of a CRLF file and of a file whose last
record has no newline (HANDOFF section 9: split on "\\n" only).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from events_support import WALL

from aigod.contracts.config import ImportanceConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Attribution, Event, EventSource
from aigod.core.episode import Episode
from aigod.core.testing import FixedClock
from aigod.events.bus import InMemoryEventBus
from aigod.events.filters import EventFilter
from aigod.events.subscriptions import SubscriptionStore, read_recent

IMPORTANCE = ImportanceConfig(importance={}, attribution={})


async def test_a_mistyped_subscription_id_preserves_drops(tmp_path: Path) -> None:
    episode = Episode.create(tmp_path, "live", now=WALL)
    clock = FixedClock(WALL, rec=None)
    bus = InMemoryEventBus(episode, IMPORTANCE, clock_of=lambda: clock)
    store = SubscriptionStore(bus, buffer_size=2)
    assert store.subscribe("ignis", EventFilter()) == "s1"
    for _ in range(3):
        await bus.publish_hub("city_new", text="a city was founded", importance=25)

    with pytest.raises(HubError) as error:
        await store.wait("ignis", "s9", timeout_s=0, max_count=10)
    assert error.value.code == HubErrorCode.NOT_FOUND

    events, timed_out, dropped = await store.wait("ignis", None, timeout_s=0, max_count=10)
    assert [event.seq for event in events] == [2, 3]
    assert timed_out is False
    assert dropped == 1


@pytest.mark.parametrize("stale_count", [False, True], ids=["unsubscribe", "stale-wait"])
async def test_drops_reset_when_no_subscriptions_remain(tmp_path: Path, stale_count: bool) -> None:
    episode = Episode.create(tmp_path, "live", now=WALL)
    clock = FixedClock(WALL, rec=None)
    bus = InMemoryEventBus(episode, IMPORTANCE, clock_of=lambda: clock)
    store = SubscriptionStore(bus, buffer_size=2)
    subscription_id = store.subscribe("ignis", EventFilter())
    for _ in range(3):
        await bus.publish_hub("city_new", text="a city was founded", importance=25)
    store.unsubscribe("ignis", subscription_id)

    if stale_count:
        # Seed a count left behind by the old unsubscribe behavior.
        store._gods["ignis"].dropped = 1
        with pytest.raises(HubError) as error:
            await store.wait("ignis", subscription_id, timeout_s=0, max_count=10)
        assert error.value.code == HubErrorCode.NOT_FOUND

    subscription_id = store.subscribe("ignis", EventFilter())
    await bus.publish_hub("city_new", text="another city was founded", importance=25)
    events, timed_out, dropped = await store.wait(
        "ignis", subscription_id, timeout_s=0, max_count=10
    )
    assert [event.seq for event in events] == [4]
    assert timed_out is False
    assert dropped == 0


def _line(seq: int, text: str = "a king died") -> str:
    return Event(
        seq=seq,
        type="king_killed",
        source=EventSource.game,
        year=3,
        game_time=1.5,
        wall_time=WALL,
        text=text,
        params={},
        attribution=Attribution.none,
        importance=70,
    ).model_dump_json()


def test_read_recent_handles_crlf_and_a_missing_trailing_newline(tmp_path: Path) -> None:
    crlf = tmp_path / "crlf.jsonl"
    crlf.write_bytes(b"\r\n".join(_line(seq).encode() for seq in (1, 2, 3)) + b"\r\n")
    assert [
        event.seq for event in read_recent(crlf, after_seq=None, limit=10, min_importance=0)
    ] == [1, 2, 3]

    # The last record lost its newline, and the middle one holds a raw U+2028.
    no_newline = tmp_path / "no-newline.jsonl"
    no_newline.write_bytes(
        b"\n".join(
            [
                _line(1).encode(),
                _line(2, text="A king died\u2028The kingdom mourns").encode(),
                _line(3).encode(),
            ]
        )
    )
    rows = read_recent(no_newline, after_seq=None, limit=10, min_importance=0)
    assert [event.seq for event in rows] == [1, 2, 3]
    assert rows[1].text == "A king died\u2028The kingdom mourns"
    assert [
        event.seq for event in read_recent(no_newline, after_seq=1, limit=10, min_importance=0)
    ] == [2, 3]
