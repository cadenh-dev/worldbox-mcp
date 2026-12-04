from pathlib import Path

import pytest

from aigod.contracts.bridge import EventsPage, RawEvent
from aigod.contracts.errors import HubError

COMMAND = "aigod_events_since"


async def test_filtered_pages_without_world(bridge, fake_world):
    fake_world.world_loaded = False
    cursor = fake_world.event_ring[-1].seq
    for asset in ["other", "war", "war", "other"]:
        fake_world.add_event(asset)
    first = await bridge.call(COMMAND, {"cursor": float(cursor), "limit": 1.0, "types": ["war"]})
    page = EventsPage.model_validate(first)
    assert [event.seq for event in page.events] == [cursor + 2]
    assert page.next_cursor == cursor + 2 and page.dropped == 0
    assert set(first["events"][0]) == set(RawEvent.model_fields)
    assert first["events"][0]["unit_id"] is None
    second = await bridge.call(COMMAND, {"cursor": page.next_cursor, "types": ["war"]})
    assert [event["seq"] for event in second["events"]] == [cursor + 3]
    assert second["next_cursor"] == cursor + 4
    assert await bridge.call(COMMAND, {"types": []}) == {
        "events": [],
        "next_cursor": cursor + 4,
        "dropped": 0,
    }


async def test_overflow_and_default_limit(bridge, fake_world):
    for _ in range(5003):
        last = fake_world.add_event("test")
    page = EventsPage.model_validate(await bridge.call(COMMAND))
    assert page.dropped == last.seq - 5000
    assert [event.seq for event in page.events] == list(range(page.dropped + 1, page.dropped + 201))
    assert page.next_cursor == page.events[-1].seq


@pytest.mark.parametrize(
    "args",
    [
        {"limit": 0},
        {"limit": 1001},
        {"limit": 1.5},
        {"cursor": -1},
        {"cursor": "2"},
        {"types": "war"},
        {"types": [3]},
        {"unknown": True},
    ],
)
async def test_invalid_args(bridge, args):
    with pytest.raises(HubError) as caught:
        await bridge.call(COMMAND, args)
    assert caught.value.detail["bridge_code"] == "BAD_ARGS"


async def test_cursor_above_newest(bridge, fake_world):
    cursor = fake_world.add_event("test").seq + 10
    assert await bridge.call(COMMAND, {"cursor": cursor}) == {
        "events": [],
        "next_cursor": cursor,
        "dropped": 0,
    }


@pytest.mark.parametrize("confirm_timing", [True, False])
async def test_livecheck_observes_war_during_prompt(
    bridge, fake_world, confirm_timing, monkeypatch
):
    import threading

    monkeypatch.syspath_prepend(str(Path(__file__).parents[1]))
    from livecheck.checks import g01_chronicle as check

    war_visible = threading.Event()
    first_poll = threading.Event()
    observed = threading.Event()
    load_requested = False
    load_pings = 0

    class ScriptedBridge:
        async def call(self, command, args):
            nonlocal load_pings
            if command == "aigod_ping":
                if load_requested:
                    load_pings += 1
                return {"world_loaded": load_pings >= 2}
            if args.get("types") == [check.WAR]:
                first_poll.set()
                if war_visible.is_set():
                    fake_world.add_event(check.WAR)
                    observed.set()
            return await bridge.call(command, args)

    def ask(prompt):
        nonlocal load_requested
        if prompt.startswith("Start a war"):
            assert first_poll.is_set()
            war_visible.set()
            return observed.wait(3)
        if prompt.startswith("First positive poll"):
            return confirm_timing
        if prompt.startswith("Load one save"):
            load_requested = True
            fake_world.add_event(check.LOAD)
        return True

    war, load = await check.run(ScriptedBridge(), ask)
    assert war[:2] == (check.WAR, confirm_timing)
    assert load[:2] == (check.LOAD, True)
    assert load_pings == 2
