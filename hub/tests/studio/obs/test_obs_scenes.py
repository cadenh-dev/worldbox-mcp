"""Scene presets: `[obs.scenes]` mapping and a raw OBS scene name."""

from __future__ import annotations

from pathlib import Path

import pytest
from fakes.fake_obs import FakeObs
from pydantic import ValidationError

from aigod.contracts.config import ObsConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.episode import Episode
from aigod.studio.cues import EpisodeClock
from aigod.studio.obs import ObsController, resolve_scene
from aigod.studio.obs.transport import ObsTransport

PRESETS = {"main": "Main", "map": "Map", "credits": "Credits"}


def test_scene_config_rejects_empty_keys_and_values() -> None:
    fixture = (
        Path(__file__).resolve().parents[2]
        / "fixtures/contracts/invalid/obs/ObsConfig__empty_scenes.json"
    )
    with pytest.raises(ValidationError) as caught:
        ObsConfig.model_validate_json(fixture.read_text(encoding="utf-8"))
    assert {(error["loc"], error["type"]) for error in caught.value.errors()} == {
        (("scenes", "", "[key]"), "string_too_short"),
        (("scenes", "map"), "string_too_short"),
    }


def test_resolve_scene_maps_a_preset_to_its_obs_name() -> None:
    assert resolve_scene(PRESETS, "map") == "Map"


def test_resolve_scene_keeps_a_raw_scene_name() -> None:
    assert resolve_scene(PRESETS, "Intro Card") == "Intro Card"


def test_resolve_scene_without_presets_keeps_every_name() -> None:
    assert resolve_scene({}, "Main") == "Main"


def test_resolve_scene_rejects_an_empty_name() -> None:
    with pytest.raises(HubError) as caught:
        resolve_scene(PRESETS, "")

    assert caught.value.code is HubErrorCode.BAD_ARGS


def test_last_key_wins_when_a_scene_name_matches_a_preset() -> None:
    assert resolve_scene({"Main": "Studio"}, "Main") == "Studio"


def test_fake_obs_can_stand_in_for_the_transport(fake_obs: FakeObs) -> None:
    assert isinstance(fake_obs, ObsTransport)


async def test_set_scene_switches_to_a_preset(
    fake_obs: FakeObs, obs_clock: EpisodeClock, episode: Episode
) -> None:
    controller = ObsController(fake_obs, obs_clock, episode, scenes=PRESETS)

    await controller.set_scene("map")

    assert fake_obs.sent("SetCurrentProgramScene") == [{"sceneName": "Map"}]
    assert await controller.current_scene() == "Map"


async def test_set_scene_accepts_a_raw_scene_name(
    fake_obs: FakeObs, obs_clock: EpisodeClock, episode: Episode
) -> None:
    controller = ObsController(fake_obs, obs_clock, episode, scenes=PRESETS)

    await controller.set_scene("Credits")

    assert fake_obs.sent("SetCurrentProgramScene") == [{"sceneName": "Credits"}]


async def test_set_scene_uses_the_scene_name_when_obs_has_no_presets(
    fake_obs: FakeObs, obs_clock: EpisodeClock, episode: Episode
) -> None:
    controller = ObsController(fake_obs, obs_clock, episode)

    await controller.set_scene("Map")

    assert fake_obs.sent("SetCurrentProgramScene") == [{"sceneName": "Map"}]


async def test_set_scene_rejects_an_empty_name_before_talking_to_obs(
    fake_obs: FakeObs, obs_clock: EpisodeClock, episode: Episode
) -> None:
    controller = ObsController(fake_obs, obs_clock, episode, scenes=PRESETS)

    with pytest.raises(HubError) as caught:
        await controller.set_scene("")

    assert caught.value.code is HubErrorCode.BAD_ARGS
    assert fake_obs.requests == []


async def test_an_unknown_scene_is_not_found_with_the_obs_comment(
    fake_obs: FakeObs, obs_clock: EpisodeClock, episode: Episode
) -> None:
    controller = ObsController(fake_obs, obs_clock, episode, scenes=PRESETS)

    with pytest.raises(HubError) as caught:
        await controller.set_scene("nope")

    assert caught.value.code is HubErrorCode.NOT_FOUND
    assert "No scene named 'nope'" in caught.value.message


async def test_other_scene_errors_are_internal(
    fake_obs: FakeObs, obs_clock: EpisodeClock, episode: Episode
) -> None:
    fake_obs.fail["SetCurrentProgramScene"] = (700, "Scene switch failed")
    controller = ObsController(fake_obs, obs_clock, episode)

    with pytest.raises(HubError) as caught:
        await controller.set_scene("Main")

    assert caught.value.code is HubErrorCode.INTERNAL
