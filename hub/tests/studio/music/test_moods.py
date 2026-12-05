"""Mood machine tests: WP p08 acceptance (mood rules, holds, hysteresis, stingers)."""

from __future__ import annotations

from music_support import make_event

from aigod.studio.music.moods import (
    BASS_DROP,
    CHOIR,
    WAR_HORN,
    Change,
    Mood,
    MoodMachine,
    Stinger,
)


def test_starts_in_peace_and_ignores_unimportant_events() -> None:
    machine = MoodMachine(0.0)
    assert machine.mood == Mood.peace
    assert machine.feed(make_event(1, "city_new", importance=25, rec_time=5.0), 5.0) == []
    assert machine.tick(100.0) == []
    assert machine.mood == Mood.peace


def test_war_count_up_and_down_never_below_zero() -> None:
    machine = MoodMachine(0.0)
    out = machine.feed(make_event(1, "diplomacy_war_started", importance=65, rec_time=0.0), 0.0)
    assert out == [Change(Mood.war, 0.0, 1), Stinger(WAR_HORN, 0.0, 1)]
    assert machine.mood == Mood.war

    # War ends at 10 s: peace is lower priority and the mood is younger than 30 s.
    out = machine.feed(make_event(2, "diplomacy_war_ended", importance=40, rec_time=10.0), 10.0)
    assert out == []
    assert machine.mood == Mood.war
    assert machine.tick(35.0) == [Change(Mood.peace, 35.0, None)]

    # A war end with no active war never goes below zero.
    machine = MoodMachine(0.0)
    out = machine.feed(make_event(1, "diplomacy_war_ended", importance=40, rec_time=0.0), 0.0)
    assert out == []
    assert machine.mood == Mood.peace


def test_total_war_started_counts_and_horns_too() -> None:
    machine = MoodMachine(0.0)
    out = machine.feed(make_event(1, "total_war_started", importance=80, rec_time=0.0), 0.0)
    assert out == [Change(Mood.war, 0.0, 1), Stinger(WAR_HORN, 0.0, 1)]
    out = machine.feed(make_event(2, "diplomacy_war_ended", importance=40, rec_time=10.0), 10.0)
    assert out == []  # one war left of the two starts
    assert machine.mood == Mood.war
    machine.feed(make_event(3, "diplomacy_war_ended", importance=40, rec_time=11.0), 11.0)
    assert machine.tick(45.0) == [Change(Mood.peace, 45.0, None)]


def test_tension_window_sums_importance_over_90s() -> None:
    machine = MoodMachine(0.0)
    machine.feed(make_event(1, "king_killed", importance=70, rec_time=0.0), 0.0)
    machine.feed(make_event(2, "king_killed", importance=70, rec_time=10.0), 10.0)
    assert machine.mood == Mood.peace  # 140 < 150
    out = machine.feed(make_event(3, "king_killed", importance=70, rec_time=20.0), 20.0)
    assert out == [Change(Mood.tension, 20.0, 3)]
    # Events older than 90 s leave the window: at 111 s all three are gone.
    assert machine.tick(111.0) == [Change(Mood.peace, 111.0, None)]


def test_tension_window_edge_is_inclusive_at_90s() -> None:
    machine = MoodMachine(0.0)
    machine.feed(make_event(1, "king_killed", importance=75, rec_time=0.0), 0.0)
    # At rec 90 the event at rec 0 is still inside the window: 75 + 75 = 150.
    out = machine.feed(make_event(2, "king_killed", importance=75, rec_time=90.0), 90.0)
    assert out == [Change(Mood.tension, 90.0, 2)]
    # At rec 91 it is gone, the sum drops to 75, but hysteresis blocks for 30 s.
    assert machine.tick(91.0) == []
    assert machine.tick(120.0) == [Change(Mood.peace, 120.0, None)]


def test_disaster_hold_60s_and_all_three_sources() -> None:
    machine = MoodMachine(0.0)
    out = machine.feed(make_event(1, "worldlog_disaster_meteor", importance=60, rec_time=0.0), 0.0)
    assert out == [Change(Mood.disaster, 0.0, 1)]  # importance < 80: no bass_drop
    assert machine.tick(59.0) == []  # still held
    assert machine.tick(60.0) == [Change(Mood.peace, 60.0, None)]

    machine = MoodMachine(0.0)
    out = machine.feed(make_event(1, "kingdom_destroyed", importance=90, rec_time=0.0), 0.0)
    assert out == [Change(Mood.disaster, 0.0, 1), Stinger(BASS_DROP, 0.0, 1)]

    machine = MoodMachine(0.0)
    out = machine.feed(
        make_event(1, "god_action", importance=50, rec_time=0.0, params={"category": "disaster"}),
        0.0,
    )
    assert out == [Change(Mood.disaster, 0.0, 1)]
    machine = MoodMachine(0.0)
    out = machine.feed(
        make_event(1, "god_action", importance=50, rec_time=0.0, params={"category": "blessing"}),
        0.0,
    )
    assert out == []
    assert machine.mood == Mood.peace


def test_wonder_hold_45s_and_sources() -> None:
    machine = MoodMachine(0.0)
    out = machine.feed(make_event(1, "age_changed", importance=50, rec_time=0.0), 0.0)
    assert out == [Change(Mood.wonder, 0.0, 1), Stinger(CHOIR, 0.0, 1)]
    assert machine.tick(44.0) == []
    assert machine.tick(45.0) == [Change(Mood.peace, 45.0, None)]

    machine = MoodMachine(0.0)
    assert machine.feed(make_event(1, "kingdom_new", importance=55, rec_time=0.0), 0.0) == [
        Change(Mood.wonder, 0.0, 1)
    ]  # no stinger for kingdom_new
    out = machine.feed(make_event(2, "prophecy_resolved", importance=75, rec_time=10.0), 10.0)
    assert out == [Stinger(CHOIR, 10.0, 2)]  # first choir; wonder refreshed, no mood change
    assert (
        machine.feed(make_event(3, "prophecy_resolved", importance=75, rec_time=15.0), 15.0) == []
    )  # choir gap 15 - 10 < 20 s
    out = machine.feed(make_event(4, "prophecy_resolved", importance=75, rec_time=30.0), 30.0)
    assert out == [Stinger(CHOIR, 30.0, 4)]


def test_ending_is_final() -> None:
    machine = MoodMachine(0.0)
    out = machine.feed(make_event(1, "episode_ended", importance=100, rec_time=0.0), 0.0)
    assert out == [Change(Mood.ending, 0.0, 1)]
    out = machine.feed(make_event(2, "diplomacy_war_started", importance=65, rec_time=10.0), 10.0)
    assert out == [Stinger(WAR_HORN, 10.0, 2)]  # stingers still fire, the mood never changes
    assert machine.tick(1000.0) == []
    assert machine.mood == Mood.ending


def test_priority_order_wonder_over_war_disaster_over_all() -> None:
    machine = MoodMachine(0.0)
    machine.feed(make_event(1, "diplomacy_war_started", importance=65, rec_time=0.0), 0.0)
    assert machine.mood == Mood.war
    # wonder outranks war: immediate change even though war is younger than 30 s.
    out = machine.feed(make_event(2, "age_changed", importance=50, rec_time=5.0), 5.0)
    assert out == [Change(Mood.wonder, 5.0, 2), Stinger(CHOIR, 5.0, 2)]
    # The wonder hold ends at 50; war is lower priority, but 45 s >= 30 s hysteresis.
    assert machine.tick(50.0) == [Change(Mood.war, 50.0, None)]
    # disaster outranks war: immediate.
    out = machine.feed(make_event(3, "kingdom_destroyed", importance=90, rec_time=60.0), 60.0)
    assert out == [Change(Mood.disaster, 60.0, 3), Stinger(BASS_DROP, 60.0, 3)]
    # A war while disaster is held changes nothing (disaster still the target).
    out = machine.feed(make_event(4, "total_war_started", importance=80, rec_time=70.0), 70.0)
    assert out == [Stinger(WAR_HORN, 70.0, 4)]
    # ending outranks everything.
    out = machine.feed(make_event(5, "episode_ended", importance=100, rec_time=130.0), 130.0)
    assert out == [Change(Mood.ending, 130.0, 5)]


def test_hysteresis_blocks_a_lower_mood_until_30s() -> None:
    machine = MoodMachine(0.0)
    machine.feed(make_event(1, "diplomacy_war_started", importance=65, rec_time=0.0), 0.0)
    machine.feed(make_event(2, "diplomacy_war_ended", importance=40, rec_time=29.0), 29.0)
    assert machine.tick(29.0) == []  # 29 s < 30 s
    assert machine.tick(30.0) == [Change(Mood.peace, 30.0, None)]  # exactly 30 s is allowed


def test_stinger_gap_is_20s_per_stinger() -> None:
    machine = MoodMachine(0.0)
    out = machine.feed(make_event(1, "diplomacy_war_started", importance=65, rec_time=0.0), 0.0)
    assert Stinger(WAR_HORN, 0.0, 1) in out
    out = machine.feed(make_event(2, "total_war_started", importance=80, rec_time=10.0), 10.0)
    assert out == []
    out = machine.feed(make_event(3, "total_war_started", importance=80, rec_time=20.0), 20.0)
    assert out == [Stinger(WAR_HORN, 20.0, 3)]

    # bass_drop: kingdom_destroyed always, worldlog_disaster_* only at importance >= 80.
    machine = MoodMachine(0.0)
    out = machine.feed(make_event(1, "kingdom_destroyed", importance=90, rec_time=0.0), 0.0)
    assert Stinger(BASS_DROP, 0.0, 1) in out
    assert (
        machine.feed(make_event(2, "worldlog_disaster_meteor", importance=90, rec_time=5.0), 5.0)
        == []
    )  # gap
    assert (
        machine.feed(make_event(3, "worldlog_disaster_flood", importance=60, rec_time=22.0), 22.0)
        == []
    )  # importance < 80
    out = machine.feed(
        make_event(4, "worldlog_disaster_volcano", importance=90, rec_time=25.0), 25.0
    )
    assert out == [Stinger(BASS_DROP, 25.0, 4)]
