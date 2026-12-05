"""Tests for `aigod.studio.timelapse.capture`: the four capture modes."""

from __future__ import annotations

import pytest
from fakes.client import FakeBridgeClient
from timelapse_support import PNG_MAGIC, FakeObsController, FlakyBridge

from aigod.studio.timelapse.capture import capture_frame
from aigod.studio.timelapse.frames import (
    DIRECT_MODE,
    MAP_SCENE_MODE,
    SKIP_CAPTURE_FAILED,
    SKIP_RECORDING_WITHOUT_MAP_SCENE,
    SKIP_SCENE_SWITCH_FAILED,
)


@pytest.mark.asyncio
async def test_without_obs_the_capture_runs_directly(bridge: FakeBridgeClient) -> None:
    result = await capture_frame(bridge)
    assert result.mode == DIRECT_MODE
    assert result.skipped is None
    assert result.png is not None and result.png.startswith(PNG_MAGIC)


@pytest.mark.asyncio
async def test_obs_not_recording_captures_directly(bridge: FakeBridgeClient) -> None:
    controller = FakeObsController(recording=False, scene="Main")
    result = await capture_frame(bridge, controller, map_scene="Map")
    assert result.mode == DIRECT_MODE
    assert controller.status_calls == 1
    # No scene was touched: nothing is recording the view.
    assert controller.set_calls == []


@pytest.mark.asyncio
async def test_recording_switches_to_the_map_scene_and_back(bridge: FakeBridgeClient) -> None:
    controller = FakeObsController(recording=True, scene="Main")
    result = await capture_frame(bridge, controller, map_scene="Map")
    assert result.mode == MAP_SCENE_MODE
    assert result.skipped is None
    assert result.png is not None and result.png.startswith(PNG_MAGIC)
    assert controller.set_calls == ["Map", "Main"]
    assert controller.scene == "Main"


@pytest.mark.asyncio
async def test_a_failed_capture_still_switches_the_scene_back(
    bridge: FakeBridgeClient,
) -> None:
    controller = FakeObsController(recording=True, scene="Main")
    failing = FlakyBridge(bridge, fail_on="screenshot")

    result = await capture_frame(failing, controller, map_scene="Map")

    assert result.skipped == SKIP_CAPTURE_FAILED
    assert result.png is None
    assert result.error is not None and "screenshot" in result.error
    assert controller.set_calls == ["Map", "Main"]
    assert controller.scene == "Main"


@pytest.mark.asyncio
async def test_recording_without_a_map_preset_skips_the_decade(
    bridge: FakeBridgeClient,
) -> None:
    controller = FakeObsController(recording=True, scene="Main")
    result = await capture_frame(bridge, controller, map_scene=None)
    assert result.skipped == SKIP_RECORDING_WITHOUT_MAP_SCENE
    assert result.png is None
    assert result.mode is None
    assert controller.set_calls == []


@pytest.mark.asyncio
async def test_a_failed_scene_switch_skips_without_capturing(bridge: FakeBridgeClient) -> None:
    controller = FakeObsController(recording=True, scene="Main", fail_set_scene="Map")

    result = await capture_frame(bridge, controller, map_scene="Map")

    assert result.skipped == SKIP_SCENE_SWITCH_FAILED
    assert result.png is None
    assert result.error is not None and "Map" in result.error
    # The switch failed, so the scene never moved and is not switched back.
    assert controller.set_calls == ["Map"]
    assert controller.scene == "Main"


@pytest.mark.asyncio
async def test_an_unreadable_current_scene_skips(bridge: FakeBridgeClient) -> None:
    controller = FakeObsController(recording=True, current_scene_error="OBS went away")
    result = await capture_frame(bridge, controller, map_scene="Map")
    assert result.skipped == SKIP_SCENE_SWITCH_FAILED
    assert result.error is not None and "OBS went away" in result.error
    assert controller.set_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("scene", [None, ""])
async def test_a_missing_current_scene_skips(bridge: FakeBridgeClient, scene: str | None) -> None:
    controller = FakeObsController(recording=True, scene=scene)

    result = await capture_frame(bridge, controller, map_scene="Map")

    assert result.skipped == SKIP_SCENE_SWITCH_FAILED
    assert result.error == "OBS did not report the current scene"
    assert result.png is None
    assert controller.set_calls == []


@pytest.mark.asyncio
async def test_an_unreadable_record_status_skips(bridge: FakeBridgeClient) -> None:
    controller = FakeObsController(status_error="socket closed")
    result = await capture_frame(bridge, controller, map_scene="Map")
    assert result.skipped == SKIP_SCENE_SWITCH_FAILED
    assert result.error is not None and "socket closed" in result.error
    assert controller.set_calls == []


@pytest.mark.asyncio
async def test_a_failed_restore_keeps_the_captured_frame(bridge: FakeBridgeClient) -> None:
    controller = FakeObsController(recording=True, scene="Main", fail_set_scene="Main")
    result = await capture_frame(bridge, controller, map_scene="Map")
    # The frame exists and is used; only the switch back failed.
    assert result.mode == MAP_SCENE_MODE
    assert result.png is not None
    assert controller.set_calls == ["Map", "Main"]
