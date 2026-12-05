"""The automatic director: target choice, timing, overrides, cues (E5 p12 item 2)."""

from __future__ import annotations

import asyncio
import contextlib
import logging

import pytest
from support import FakeNow, RecordingBridge, make_event, speech_event, spoken_line

from aigod.contracts.config import ImportanceConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.studio import Cue, CueKind
from aigod.core.episode import Episode, JsonlReader
from aigod.core.testing import FixedClock
from aigod.director.auto import (
    COOLDOWN_S,
    DIRECTOR_QUIET_S,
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


def test_wants_takes_every_spoken_line_and_any_god_action() -> None:
    assert wants(speech_event())  # god_spoke scores 35, below the event threshold
    # A line without a tile cannot move the camera, but it shows a director talking.
    assert wants(spoken_line())
    action = make_event(type="god_action", importance=30, x=None, y=None, caused_by="chronos")
    assert wants(action)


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


async def test_recency_is_the_event_seq_not_the_arrival_time(
    director: AutoDirector, bridge_port: RecordingBridge, now: FakeNow
) -> None:
    await director.handle(make_event(1, importance=90, x=30, y=40))
    now.advance(2)
    await director.handle(make_event(9, importance=70, x=10, y=10))
    now.advance(1)
    await director.handle(make_event(5, importance=70, x=12, y=12))  # arrives later, older seq

    now.advance(COOLDOWN_S)
    await director.tick()

    calls = moves(bridge_port)
    assert len(calls) == 2
    assert (calls[1]["x"], calls[1]["y"]) == (10, 10)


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


async def test_a_line_during_a_glide_is_shown_when_the_glide_ends(
    director: AutoDirector, bridge_port: RecordingBridge, now: FakeNow
) -> None:
    await director.handle(make_event(1, importance=95, x=30, y=40))
    now.advance(1)
    await director.handle(speech_event(2, x=20, y=25, duration_s=10))
    assert len(moves(bridge_port)) == 1  # still gliding: the line waits

    now.advance(GLIDE_S - 1 + 0.1)
    await director.tick()
    calls = moves(bridge_port)
    assert len(calls) == 2
    assert (calls[1]["x"], calls[1]["y"]) == (20, 25)
    assert calls[1]["zoom"] == SPEECH_ZOOM

    # The queued line still owns the camera until the line is over (t = 11).
    now.advance(0.3)
    await director.handle(make_event(3, importance=95, x=70, y=70))
    now.advance(5)
    await director.tick()
    assert len(moves(bridge_port)) == 2


async def test_a_queued_line_that_is_over_by_the_end_of_the_glide_is_dropped(
    director: AutoDirector, bridge_port: RecordingBridge, now: FakeNow
) -> None:
    await director.handle(make_event(1, importance=95, x=30, y=40))
    now.advance(1)
    await director.handle(speech_event(2, x=20, y=25, duration_s=1))  # ends at t = 2
    now.advance(GLIDE_S)
    await director.tick()
    assert len(moves(bridge_port)) == 1


async def test_a_queued_line_does_not_get_past_a_human(
    director: AutoDirector, bridge_port: RecordingBridge, now: FakeNow
) -> None:
    await director.handle(make_event(1, importance=95, x=30, y=40))
    now.advance(1)
    await director.handle(speech_event(2, x=20, y=25, duration_s=10))
    now.advance(GLIDE_S)
    bridge_port.move_to(70, 70)  # a human moved the camera during the glide
    await director.tick()
    assert len(moves(bridge_port)) == 1


# --- bridge failures ------------------------------------------------------------------------


async def test_a_failed_move_writes_no_cue_and_starts_no_cooldown(
    director: AutoDirector, bridge_port: RecordingBridge, episode: Episode, now: FakeNow
) -> None:
    bridge_port.fail["aigod_camera_move"] = HubError(HubErrorCode.BRIDGE_UNAVAILABLE, "down")
    await director.handle(make_event(1, importance=90, x=30, y=40))
    assert len(moves(bridge_port)) == 1  # tried
    assert cues(episode) == []

    del bridge_port.fail["aigod_camera_move"]
    now.advance(0.5)  # no glide, hold or cooldown is running: the next tick retries
    await director.tick()
    assert len(moves(bridge_port)) == 2
    assert [cue.params["reason"] for cue in cues(episode)] == ["event"]


async def test_a_failed_move_warns_once_per_outage(
    director: AutoDirector,
    bridge_port: RecordingBridge,
    now: FakeNow,
    caplog: pytest.LogCaptureFixture,
) -> None:
    def warnings() -> int:
        return sum(
            1
            for record in caplog.records
            if record.levelno == logging.WARNING and "camera call failed" in record.getMessage()
        )

    caplog.set_level(logging.DEBUG, logger="aigod.director.auto")
    bridge_port.fail["aigod_camera_move"] = HubError(HubErrorCode.BRIDGE_UNAVAILABLE, "down")
    await director.handle(make_event(1, importance=90, x=30, y=40))
    for _ in range(2):
        now.advance(0.5)
        await director.tick()
    assert len(moves(bridge_port)) == 3
    assert warnings() == 1

    del bridge_port.fail["aigod_camera_move"]
    await director.handle(make_event(2, importance=90, x=50, y=60))
    now.advance(0.5)
    await director.tick()
    assert warnings() == 1

    bridge_port.fail["aigod_camera_move"] = HubError(HubErrorCode.BRIDGE_UNAVAILABLE, "down again")
    now.advance(60)
    await director.handle(make_event(3, importance=90, x=70, y=80))
    now.advance(0.5)
    await director.tick()
    assert warnings() == 2


async def test_a_failed_move_keeps_the_pose_of_the_last_good_move(
    director: AutoDirector, bridge_port: RecordingBridge, now: FakeNow
) -> None:
    await director.handle(make_event(1, importance=90, x=30, y=40))
    now.advance(COOLDOWN_S)
    bridge_port.fail["aigod_camera_move"] = HubError(HubErrorCode.BRIDGE_UNAVAILABLE, "down")
    await director.handle(make_event(2, importance=95, x=70, y=70))
    del bridge_port.fail["aigod_camera_move"]

    # The camera still sits where the first move put it, so it is not a human.
    await director.tick()
    assert [(c["x"], c["y"]) for c in moves(bridge_port)] == [(30, 40), (70, 70), (70, 70)]


async def test_a_failed_wide_shot_is_tried_again_and_a_failed_line_is_not_held(
    director: AutoDirector, bridge_port: RecordingBridge, episode: Episode, now: FakeNow
) -> None:
    await director.handle(make_event(1, importance=90, x=30, y=40))
    now.advance(WIDE_AFTER_S)
    bridge_port.fail["aigod_camera_fit_world"] = HubError(HubErrorCode.BRIDGE_UNAVAILABLE, "down")
    await director.tick()
    assert len(fits(bridge_port)) == 1
    del bridge_port.fail["aigod_camera_fit_world"]
    await director.tick()
    assert len(fits(bridge_port)) == 2
    assert [cue.params["reason"] for cue in cues(episode)] == ["event", "wide"]

    now.advance(COOLDOWN_S + 10)
    bridge_port.fail["aigod_camera_move"] = HubError(HubErrorCode.BRIDGE_UNAVAILABLE, "down")
    await director.handle(speech_event(3, x=20, y=25, duration_s=30))
    del bridge_port.fail["aigod_camera_move"]
    await director.handle(make_event(4, importance=95, x=70, y=70))
    # The line never reached the screen, so it holds nothing: the event may move.
    assert (moves(bridge_port)[-1]["x"], moves(bridge_port)[-1]["y"]) == (70, 70)


# --- overrides ------------------------------------------------------------------------------


async def test_a_director_god_touching_the_camera_stands_the_director_down(
    bridge_port: RecordingBridge, clock: FixedClock, now: FakeNow
) -> None:
    director = AutoDirector(bridge_port, clock, now=now)
    director.touch("chronos")
    now.advance(5)
    await director.handle(make_event(2, importance=95, x=30, y=40))
    assert moves(bridge_port) == []

    now.advance(114)  # 119 s since the touch
    await director.handle(make_event(3, importance=95, x=30, y=40))
    assert moves(bridge_port) == []

    now.advance(2)  # 121 s
    await director.handle(make_event(4, importance=95, x=30, y=40))
    assert len(moves(bridge_port)) == 1


async def test_a_touch_forgets_the_pose_so_the_god_is_not_read_as_a_human(
    director: AutoDirector, bridge_port: RecordingBridge, now: FakeNow
) -> None:
    await director.handle(make_event(1, importance=90, x=30, y=40))
    director.touch("chronos")
    bridge_port.move_to(70, 70)  # the god moved the camera
    now.advance(DIRECTOR_QUIET_S + 1)
    await director.handle(make_event(2, importance=95, x=30, y=40))
    assert len(moves(bridge_port)) == 2  # no extra human backoff after the quiet period


async def test_a_director_god_speaking_stands_the_director_down_with_or_without_a_tile(
    bridge_port: RecordingBridge, clock: FixedClock, now: FakeNow
) -> None:
    director = AutoDirector(
        bridge_port, clock, is_director=lambda god_id: god_id == "chronos", now=now
    )
    await director.handle(spoken_line(1, god_id="chronos"))  # no focus tile
    await director.handle(make_event(2, importance=95, x=30, y=40))
    assert moves(bridge_port) == []

    now.advance(DIRECTOR_QUIET_S + 1)
    await director.handle(spoken_line(3, god_id="chronos", x=20, y=25))  # with a tile
    assert moves(bridge_port) == []  # the line itself does not move the camera either
    now.advance(10)
    await director.handle(make_event(4, importance=95, x=30, y=40))
    assert moves(bridge_port) == []


async def test_a_god_who_is_not_the_director_does_not_stand_it_down(
    bridge_port: RecordingBridge, clock: FixedClock, now: FakeNow
) -> None:
    director = AutoDirector(
        bridge_port, clock, is_director=lambda god_id: god_id == "chronos", now=now
    )
    action = make_event(1, type="god_action", importance=30, x=None, y=None, caused_by="ignis")
    await director.handle(action)
    await director.handle(spoken_line(2, god_id="ignis"))
    await director.handle(make_event(3, importance=95, x=30, y=40))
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
