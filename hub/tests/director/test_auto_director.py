"""The automatic director: target choice, timing, overrides, cues (E5 p12 item 2)."""

from __future__ import annotations

import asyncio
import contextlib

from support import FakeNow, RecordingBridge, director_action_event, make_event, speech_event

from aigod.contracts.config import ImportanceConfig
from aigod.contracts.studio import Cue, CueKind
from aigod.core.episode import Episode, JsonlReader
from aigod.core.testing import FixedClock
from aigod.director.auto import (
    COOLDOWN_S,
    HUMAN_BACKOFF_S,
    MIN_IMPORTANCE,
    WIDE_AFTER_S,
    AutoDirector,
    wants,
)
from aigod.director.shots import (
    DEFAULT_ZOOM,
    GLIDE_S,
    HOLD_S,
    SPEECH_ZOOM,
    WIDE_ZOOM,
    zoom_for_event,
)
from aigod.events.bus import InMemoryEventBus
from aigod.studio.cues.log import CueLog


def cues(episode: Episode) -> list[Cue]:
    """The cues written so far for the episode."""
    return list(JsonlReader(episode.path / "cues.jsonl", Cue))


def moves(bridge: RecordingBridge) -> list[dict[str, object]]:
    """The `aigod_camera_move` calls in order."""
    return bridge.args_of("aigod_camera_move")


def fits(bridge: RecordingBridge) -> list[dict[str, object]]:
    """The `aigod_camera_fit_world` calls in order."""
    return bridge.args_of("aigod_camera_fit_world")


# --- the bus filter -------------------------------------------------------------------------


def test_wants_takes_important_events_with_a_tile() -> None:
    assert wants(make_event(importance=MIN_IMPORTANCE, x=10, y=10))
    assert not wants(make_event(importance=MIN_IMPORTANCE - 1, x=10, y=10))
    assert not wants(make_event(importance=90, x=None, y=None))


def test_wants_takes_speech_with_a_focus_tile_and_any_god_action() -> None:
    assert wants(speech_event())  # god_spoke scores 35, below the event threshold
    no_focus = make_event(type="god_spoke", x=None, y=None, params={"duration_s": 3.0})
    assert not wants(no_focus)
    assert wants(director_action_event())


def test_zoom_table_covers_event_types_and_families() -> None:
    assert zoom_for_event("king_killed") < zoom_for_event("kingdom_destroyed")
    assert zoom_for_event("worldlog_disaster_meteor") == zoom_for_event("worldlog_disaster_fire")
    assert zoom_for_event("something_new") == DEFAULT_ZOOM


# --- target choice --------------------------------------------------------------------------


async def test_picks_the_highest_importance_target_from_a_scripted_stream(
    director: AutoDirector, bridge_port: RecordingBridge, now: FakeNow
) -> None:
    """A scripted stream: fire at once, then take the best of the cooldown window."""
    await director.handle(make_event(1, importance=90, x=30, y=40))
    now.advance(2)
    await director.handle(make_event(2, importance=65, x=10, y=10))
    now.advance(1)
    await director.handle(make_event(3, importance=95, x=50, y=60))
    assert len(moves(bridge_port)) == 1  # the first event, then the cooldown blocks

    now.advance(COOLDOWN_S - 3)
    await director.tick()

    calls = moves(bridge_port)
    assert len(calls) == 2
    assert calls[1]["x"] == 50
    assert calls[1]["y"] == 60
    assert calls[1]["duration_s"] == GLIDE_S
    assert calls[1]["zoom"] == zoom_for_event("king_killed")


async def test_newest_target_wins_between_events_of_equal_importance(
    director: AutoDirector, bridge_port: RecordingBridge, now: FakeNow
) -> None:
    await director.handle(make_event(1, importance=90, x=30, y=40))
    now.advance(2)
    await director.handle(make_event(2, importance=70, x=10, y=10))
    now.advance(1)
    await director.handle(make_event(3, importance=70, x=12, y=12))

    now.advance(COOLDOWN_S)
    await director.tick()

    calls = moves(bridge_port)
    assert len(calls) == 2
    assert (calls[1]["x"], calls[1]["y"]) == (12, 12)


async def test_event_without_a_tile_is_ignored(
    director: AutoDirector, bridge_port: RecordingBridge
) -> None:
    await director.handle(make_event(1, importance=95, x=None, y=None))
    assert moves(bridge_port) == []


# --- hold and cooldown ----------------------------------------------------------------------


async def test_hold_then_cooldown_before_the_next_move(
    director: AutoDirector, bridge_port: RecordingBridge, now: FakeNow
) -> None:
    """The first move holds 8 s after a 2.5 s glide, but the cooldown is 12 s."""
    await director.handle(make_event(1, importance=90, x=30, y=40))
    assert len(moves(bridge_port)) == 1

    now.advance(5)
    await director.handle(make_event(2, importance=95, x=70, y=70))
    assert len(moves(bridge_port)) == 1  # still inside the hold

    now.advance(5.6)
    await director.tick()
    assert len(moves(bridge_port)) == 1  # the hold is over, the cooldown is not

    now.advance(1.4)
    await director.tick()
    assert len(moves(bridge_port)) == 2
    assert (moves(bridge_port)[1]["x"], moves(bridge_port)[1]["y"]) == (70, 70)


async def test_a_shot_holds_even_when_the_cooldown_is_shorter(
    bridge_port: RecordingBridge, clock: FixedClock, now: FakeNow
) -> None:
    """The 8 s hold after the 2.5 s glide keeps the shot with a 4 s cooldown."""
    director = AutoDirector(bridge_port, clock, now=now, cooldown_s=4.0)
    await director.handle(make_event(1, importance=90, x=30, y=40))

    now.advance(GLIDE_S + HOLD_S - 0.5)  # the glide is over, the hold is not
    await director.handle(make_event(2, importance=95, x=70, y=70))
    await director.tick()
    assert len(moves(bridge_port)) == 1

    now.advance(1)
    await director.tick()
    assert len(moves(bridge_port)) == 2


async def test_stale_targets_are_not_shown_late(
    director: AutoDirector, bridge_port: RecordingBridge, now: FakeNow
) -> None:
    await director.handle(make_event(1, importance=90, x=30, y=40))
    await director.handle(make_event(2, importance=95, x=70, y=70))
    now.advance(16)  # past the candidate lifetime and the cooldown
    await director.tick()
    assert len(moves(bridge_port)) == 1


# --- speech ---------------------------------------------------------------------------------


async def test_speech_with_focus_holds_the_shot_for_the_length_of_the_line(
    director: AutoDirector, bridge_port: RecordingBridge, now: FakeNow
) -> None:
    await director.handle(speech_event(1, x=20, y=25, duration_s=10))
    assert len(moves(bridge_port)) == 1
    assert moves(bridge_port)[0]["zoom"] == SPEECH_ZOOM

    now.advance(2)
    await director.handle(make_event(2, importance=95, x=30, y=40))
    now.advance(3)
    await director.tick()
    assert len(moves(bridge_port)) == 1  # the line still plays

    now.advance(11)
    await director.tick()
    calls = moves(bridge_port)
    assert len(calls) == 2
    assert (calls[1]["x"], calls[1]["y"]) == (30, 40)


async def test_speech_preempts_an_event_shot(
    director: AutoDirector, bridge_port: RecordingBridge, now: FakeNow
) -> None:
    await director.handle(make_event(1, importance=95, x=30, y=40))
    now.advance(3)
    await director.handle(speech_event(2, x=20, y=25, duration_s=4))
    calls = moves(bridge_port)
    assert len(calls) == 2
    assert (calls[1]["x"], calls[1]["y"]) == (20, 25)


# --- overrides ------------------------------------------------------------------------------


async def test_a_director_god_stands_the_automatic_director_down(
    bridge_port: RecordingBridge, clock: FixedClock, now: FakeNow
) -> None:
    director = AutoDirector(
        bridge_port, clock, is_director=lambda god_id: god_id == "chronos", now=now
    )
    await director.handle(director_action_event(1, god_id="chronos"))
    now.advance(5)
    await director.handle(make_event(2, importance=95, x=30, y=40))
    assert moves(bridge_port) == []

    now.advance(121)
    await director.handle(make_event(3, importance=95, x=30, y=40))
    assert len(moves(bridge_port)) == 1


async def test_a_god_who_is_not_the_director_does_not_stand_it_down(
    bridge_port: RecordingBridge, clock: FixedClock, now: FakeNow
) -> None:
    director = AutoDirector(
        bridge_port, clock, is_director=lambda god_id: god_id == "chronos", now=now
    )
    await director.handle(director_action_event(1, god_id="ignis"))
    await director.handle(make_event(2, importance=95, x=30, y=40))
    assert len(moves(bridge_port)) == 1


async def test_moving_camera_backs_off_for_ten_seconds(
    director: AutoDirector, bridge_port: RecordingBridge, now: FakeNow
) -> None:
    await director.handle(make_event(1, importance=90, x=30, y=40))
    now.advance(COOLDOWN_S)
    bridge_port.camera["moving"] = True
    await director.handle(make_event(2, importance=95, x=70, y=70))
    assert len(moves(bridge_port)) == 1

    now.advance(HUMAN_BACKOFF_S - 1)
    bridge_port.camera["moving"] = False
    await director.tick()
    assert len(moves(bridge_port)) == 1

    now.advance(1)
    await director.tick()
    assert len(moves(bridge_port)) == 2


async def test_a_camera_pose_we_did_not_ask_for_backs_off(
    director: AutoDirector, bridge_port: RecordingBridge, now: FakeNow
) -> None:
    await director.handle(make_event(1, importance=90, x=30, y=40))
    now.advance(COOLDOWN_S)
    bridge_port.move_to(70, 70)
    await director.handle(make_event(2, importance=95, x=30, y=40))
    assert len(moves(bridge_port)) == 1  # a human moved it: hands off

    now.advance(HUMAN_BACKOFF_S)
    await director.tick()
    assert len(moves(bridge_port)) == 2


# --- wide shot ------------------------------------------------------------------------------


async def test_returns_to_the_wide_shot_after_thirty_seconds_without_events(
    director: AutoDirector, bridge_port: RecordingBridge, now: FakeNow
) -> None:
    await director.handle(make_event(1, importance=90, x=30, y=40))
    now.advance(WIDE_AFTER_S - 1)
    await director.tick()
    assert fits(bridge_port) == []

    now.advance(1)
    await director.tick()
    assert len(fits(bridge_port)) == 1
    assert fits(bridge_port)[0]["duration_s"] == GLIDE_S

    now.advance(1)
    await director.tick()
    assert len(fits(bridge_port)) == 1  # the wide shot holds


# --- cues -----------------------------------------------------------------------------------


async def test_each_decision_logs_a_camera_cue(
    director: AutoDirector, episode: Episode, now: FakeNow
) -> None:
    await director.handle(make_event(1, importance=90, x=30, y=40))
    now.advance(3)
    await director.handle(speech_event(2, x=20, y=25, duration_s=4))
    now.advance(WIDE_AFTER_S)
    await director.tick()

    written = cues(episode)
    assert [cue.kind for cue in written] == [CueKind.camera, CueKind.camera, CueKind.camera]
    assert [cue.start_rec for cue in written] == [10.0, 10.0, 10.0]
    assert [cue.params["reason"] for cue in written] == ["event", "speech", "wide"]
    assert all(cue.params["source"] == "auto" for cue in written)
    assert (written[0].x, written[0].y) == (30, 40)
    assert written[0].params["event_seq"] == 1
    assert written[2].params["zoom"] == WIDE_ZOOM


async def test_no_cue_is_written_without_a_recording(
    bridge_port: RecordingBridge, clock: FixedClock, episode: Episode, now: FakeNow
) -> None:
    quiet = FixedClock(clock.now_wall(), rec=None)
    director = AutoDirector(bridge_port, quiet, cue_log=CueLog(quiet, episode), now=now)
    await director.handle(make_event(1, importance=90, x=30, y=40))
    assert len(moves(bridge_port)) == 1
    written = (episode.path / "cues.jsonl").read_text(encoding="utf-8").strip()
    assert written == ""


# --- the task -------------------------------------------------------------------------------


async def test_run_consumes_the_bus_and_publishes_no_events(
    bridge_port: RecordingBridge, clock: FixedClock, episode: Episode
) -> None:
    director = AutoDirector(bridge_port, clock, now=lambda: 0.0)
    bus = InMemoryEventBus(
        episode, ImportanceConfig(importance={}, attribution={}), clock_of=lambda: clock
    )
    task = asyncio.create_task(director.run(bus))
    try:
        await asyncio.sleep(0.01)
        await bus.publish(make_event(1, importance=90, x=30, y=40))
        await asyncio.sleep(0.05)
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    assert len(moves(bridge_port)) == 1
    lines = [
        line
        for line in (episode.path / "events.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(lines) == 1  # only the event the test published
