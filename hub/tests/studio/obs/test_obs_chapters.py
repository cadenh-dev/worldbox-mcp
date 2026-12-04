"""Chapter markers: written only when OBS supports `CreateRecordChapter`."""

from __future__ import annotations

from typing import Any

import pytest
from fakes.fake_obs import FakeObs

from aigod.contracts.studio import Cue, CueKind
from aigod.core.episode import Episode
from aigod.studio.cues import EpisodeClock
from aigod.studio.obs import ChapterMarkers, ObsController
from aigod.studio.obs.controller import CHAPTER_NAME_MAX


def make(obs: FakeObs, clock: EpisodeClock, episode: Episode, **kwargs: Any) -> ObsController:
    """A controller that records through the fake OBS."""
    return ObsController(obs, clock, episode, **kwargs)


def chapter_cue(text: str | None) -> Cue:
    """A `chapter` cue as p01 writes it."""
    return Cue(cue_id="c000001", kind=CueKind.chapter, start_rec=12.0, text=text)


async def test_mark_chapter_writes_one_marker_when_supported(
    fake_obs: FakeObs, obs_clock: EpisodeClock, episode: Episode
) -> None:
    fake_obs.record_active = True
    controller = make(fake_obs, obs_clock, episode)

    assert await controller.mark_chapter("A war begins") is True

    assert fake_obs.chapters == ["A war begins"]
    assert fake_obs.sent("CreateRecordChapter") == [{"chapterName": "A war begins"}]


async def test_mark_chapter_without_a_name_sends_no_name(
    fake_obs: FakeObs, obs_clock: EpisodeClock, episode: Episode
) -> None:
    fake_obs.record_active = True
    controller = make(fake_obs, obs_clock, episode)

    await controller.mark_chapter()

    assert fake_obs.sent("CreateRecordChapter") == [{}]


async def test_mark_chapter_trims_a_long_name(
    fake_obs: FakeObs, obs_clock: EpisodeClock, episode: Episode
) -> None:
    fake_obs.record_active = True
    controller = make(fake_obs, obs_clock, episode)

    await controller.mark_chapter("x" * 200)

    assert len(fake_obs.chapters[0]) == CHAPTER_NAME_MAX


async def test_mark_chapter_is_a_no_op_before_obs_30_2(
    fake_obs: FakeObs, obs_clock: EpisodeClock, episode: Episode
) -> None:
    fake_obs.version = "30.0.0"
    fake_obs.available_requests = ["GetVersion", "GetRecordStatus"]
    fake_obs.record_active = True
    controller = make(fake_obs, obs_clock, episode)

    assert await controller.mark_chapter("A war begins") is False
    assert await controller.mark_chapter("Another") is False

    assert fake_obs.sent("CreateRecordChapter") == []
    # Support is cached, so the version is asked for once.
    assert fake_obs.request_names.count("GetVersion") == 1


@pytest.mark.parametrize("code", [204, 700])
async def test_an_unsupported_chapter_turns_chapters_off_for_the_episode(
    code: int, fake_obs: FakeObs, obs_clock: EpisodeClock, episode: Episode
) -> None:
    fake_obs.record_active = True
    fake_obs.fail["CreateRecordChapter"] = (code, "OBS cannot add this chapter")
    controller = make(fake_obs, obs_clock, episode)

    assert await controller.mark_chapter("A war begins") is False
    assert await controller.mark_chapter("Another") is False

    assert len(fake_obs.sent("CreateRecordChapter")) == 1


async def test_chapters_remain_available_if_recording_is_not_running(
    fake_obs: FakeObs, obs_clock: EpisodeClock, episode: Episode
) -> None:
    controller = make(fake_obs, obs_clock, episode)

    assert await controller.mark_chapter("Too early") is False

    await controller.start_record()
    assert await controller.mark_chapter("On time") is True
    assert fake_obs.chapters == ["On time"]


async def test_chapter_markers_handles_only_chapter_cues(
    fake_obs: FakeObs, obs_clock: EpisodeClock, episode: Episode
) -> None:
    fake_obs.record_active = True
    markers = ChapterMarkers(make(fake_obs, obs_clock, episode))
    speech = Cue(cue_id="c000002", kind=CueKind.speech, start_rec=3.0, text="Hello")

    assert await markers.handle(speech) is False
    assert fake_obs.requests == []

    assert await markers.handle(chapter_cue("A war begins")) is True
    assert fake_obs.chapters == ["A war begins"]


async def test_chapter_markers_passes_the_cue_text(
    fake_obs: FakeObs, obs_clock: EpisodeClock, episode: Episode
) -> None:
    fake_obs.record_active = True
    markers = ChapterMarkers(make(fake_obs, obs_clock, episode))

    await markers.handle(chapter_cue(None))

    assert fake_obs.sent("CreateRecordChapter") == [{}]
