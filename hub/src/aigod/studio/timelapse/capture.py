"""One political-map frame, through the `map` OBS scene when OBS is recording.

`capture_atlas` (p07) changes the game view for about a second: it hides the
main UI, fits the world, turns the kingdoms layer on, takes a full-size PNG
and restores what it changed. While OBS records the episode, that second would
land in the video, so the capture runs behind the `[obs.scenes] map` preset:
switch to it, capture, switch back to the scene that was showing. Without the
preset, or when the switch fails, the decade is skipped and counted instead
of polluting the recording.

A `record_status` failure is deliberately reported as `scene_switch_failed`.
Skipping the capture avoids scene changes that could disturb a running recording.
If OBS is enabled in the hub but OBS itself is stopped, every decade is skipped.

The module is pure in the sense that it takes its collaborators as arguments:
no container, no config, no globals beyond the constants.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Protocol

from aigod.contracts.ports import BridgePort
from aigod.studio.thumbnails.capture import capture_atlas
from aigod.studio.timelapse.frames import (
    DIRECT_MODE,
    MAP_SCENE_MODE,
    SKIP_CAPTURE_FAILED,
    SKIP_RECORDING_WITHOUT_MAP_SCENE,
    SKIP_SCENE_SWITCH_FAILED,
)

logger = logging.getLogger(__name__)


class SceneController(Protocol):
    """The part of p02's `ObsController` the timelapse needs.

    A dict from `record_status` is the CONTRACTS.md section 7 shape; a plain
    fake in the tests returns the same keys.
    """

    async def record_status(self) -> dict[str, Any]:
        """OBS recording state, with `recording` true while the output runs."""
        ...

    async def set_scene(self, name: str) -> None:
        """Switch the program scene; `name` is a preset or a raw scene name."""
        ...

    async def current_scene(self) -> str | None:
        """The scene OBS is showing, or None when it does not say."""
        ...


@dataclass(frozen=True)
class CaptureResult:
    """What one capture attempt produced: a PNG, or the reason it was skipped."""

    png: bytes | None = None
    mode: str | None = None
    skipped: str | None = None
    error: str | None = None


async def capture_frame(
    bridge: BridgePort,
    obs: SceneController | None = None,
    *,
    map_scene: str | None = None,
) -> CaptureResult:
    """Capture one map frame; decide by the OBS state which way to do it.

    `map_scene` is the OBS scene name of the `map` preset. It is None when
    `hub.toml` has no `[obs.scenes] map`, which makes a recording skip the
    decade. Errors are returned, never raised, so one bad decade cannot end
    the timelapse task.
    """
    if obs is None:
        return await _capture_directly(bridge)

    try:
        status = await obs.record_status()
    except Exception as exc:
        # The three skip reasons the log knows are fixed by the WP. An OBS
        # that cannot even report its state is treated like a failed switch:
        # the capture does not run, so the recording is never disturbed.
        return CaptureResult(
            skipped=SKIP_SCENE_SWITCH_FAILED,
            error=f"cannot read the OBS recording state: {exc}",
        )

    if not bool(status.get("recording")):
        return await _capture_directly(bridge)

    if not map_scene:
        return CaptureResult(skipped=SKIP_RECORDING_WITHOUT_MAP_SCENE)

    return await _capture_through_map_scene(bridge, obs, map_scene)


async def _capture_directly(bridge: BridgePort) -> CaptureResult:
    """Capture with no OBS involvement: nothing is recording the view."""
    try:
        return CaptureResult(png=await capture_atlas(bridge), mode=DIRECT_MODE)
    except Exception as exc:
        logger.warning("timelapse capture failed", exc_info=True)
        return CaptureResult(skipped=SKIP_CAPTURE_FAILED, error=str(exc))


async def _capture_through_map_scene(
    bridge: BridgePort,
    obs: SceneController,
    map_scene: str,
) -> CaptureResult:
    """Switch to `map_scene`, capture, and switch back whatever happens."""
    try:
        previous = await obs.current_scene()
    except Exception as exc:
        return CaptureResult(
            skipped=SKIP_SCENE_SWITCH_FAILED,
            error=f"cannot read the current OBS scene: {exc}",
        )

    if not previous:
        return CaptureResult(
            skipped=SKIP_SCENE_SWITCH_FAILED,
            error="OBS did not report the current scene",
        )

    try:
        await obs.set_scene(map_scene)
    except Exception as exc:
        return CaptureResult(
            skipped=SKIP_SCENE_SWITCH_FAILED,
            error=f"cannot switch OBS to scene {map_scene}: {exc}",
        )

    try:
        png = await capture_atlas(bridge)
    except Exception as exc:
        logger.warning("timelapse capture behind the map scene failed", exc_info=True)
        return CaptureResult(skipped=SKIP_CAPTURE_FAILED, error=str(exc))
    finally:
        await _restore_scene(obs, previous)
    return CaptureResult(png=png, mode=MAP_SCENE_MODE)


async def _restore_scene(obs: SceneController, previous: str) -> None:
    """Switch OBS back to `previous`; a failure is logged, never raised."""
    try:
        await obs.set_scene(previous)
    except Exception:
        logger.warning("could not switch OBS back to scene %s", previous, exc_info=True)
