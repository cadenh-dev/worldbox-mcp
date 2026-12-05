"""Tests for `aigod.studio.timelapse.scheduler` (the decade boundary rule)."""

from __future__ import annotations

import pytest

from aigod.studio.timelapse.scheduler import EVERY_YEARS, DecadeScheduler


def test_year_zero_and_negative_years_never_trigger() -> None:
    scheduler = DecadeScheduler()
    assert scheduler.observe(0) is None
    assert scheduler.observe(-7) is None
    # A world whose time cannot be read did not set the baseline either.
    assert scheduler.last_decade is None


def test_the_first_year_only_sets_the_baseline() -> None:
    scheduler = DecadeScheduler()
    assert scheduler.observe(3) is None
    assert scheduler.last_decade == 0
    # The same decade keeps quiet, however many events arrive.
    assert scheduler.observe(4) is None
    assert scheduler.observe(9) is None


def test_a_capture_when_the_decade_grows() -> None:
    scheduler = DecadeScheduler()
    assert scheduler.observe(1) is None
    assert scheduler.observe(10) == 10
    scheduler.commit(10)
    assert scheduler.observe(11) is None
    assert scheduler.observe(19) is None
    assert scheduler.observe(20) == 20
    scheduler.commit(20)
    assert scheduler.observe(30) == 30


def test_a_jump_over_decades_triggers_one_capture() -> None:
    scheduler = DecadeScheduler()
    assert scheduler.observe(1) is None
    # Decade 1 and 2 never saw an event; decade 3 still captures once.
    assert scheduler.observe(35) == 30
    scheduler.commit(30)
    assert scheduler.observe(36) is None
    assert scheduler.observe(40) == 40


def test_a_year_that_goes_down_never_triggers() -> None:
    scheduler = DecadeScheduler()
    assert scheduler.observe(25) is None
    # A reloaded world reads a smaller year; that is not a new decade.
    assert scheduler.observe(5) is None
    assert scheduler.observe(25) is None


def test_observe_does_not_commit_so_a_blocked_capture_retries() -> None:
    scheduler = DecadeScheduler()
    assert scheduler.observe(2) is None
    assert scheduler.observe(12) == 10
    # No `commit`: the next event in the same decade still reports the capture.
    assert scheduler.observe(12) == 10
    assert scheduler.observe(15) == 10
    scheduler.commit(10)
    assert scheduler.observe(15) is None


def test_commit_ignores_an_unknown_year_and_older_decades() -> None:
    scheduler = DecadeScheduler()
    assert scheduler.observe(2) is None
    assert scheduler.observe(12) == 10
    # Committing an unknown year changes nothing.
    scheduler.commit(0)
    assert scheduler.last_decade == 0
    scheduler.commit(10)
    assert scheduler.last_decade == 1
    # An older decade never moves the baseline back.
    scheduler.commit(5)
    assert scheduler.last_decade == 1


def test_every_years_is_adjustable() -> None:
    scheduler = DecadeScheduler(every_years=25)
    assert scheduler.observe(3) is None
    assert scheduler.observe(24) is None
    assert scheduler.observe(26) == 25


def test_every_years_must_be_positive() -> None:
    with pytest.raises(ValueError):
        DecadeScheduler(every_years=0)


def test_the_default_decade_is_ten_years() -> None:
    assert EVERY_YEARS == 10
    assert DecadeScheduler().every_years == 10
