"""Camera and scene tools for the director role (E5 p12 item 1).

`camera_move`, `camera_follow`, `camera_fit` and `ui_clean` drive g10's camera
commands and g11's UI command (CONTRACTS.md sections 2.9 and 2.10). `set_scene`
switches OBS scenes through the `obs_port` p02 provides here. Roles: director
and human. Every tool logs one `camera` cue when the episode is recording.

A follow clears the game's clean plate, so `camera_follow` reads `main_hidden`
first and re-applies it with `aigod_ui_set` afterwards, as CONTRACTS.md section
2.10 asks. It never writes the game flag directly.
"""

from __future__ import annotations

import logging
from typing import Any

from pydantic import Field, field_validator

from aigod.contracts.common import ContractModel, Role
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.studio import CueKind
from aigod.tools._registry import ToolContext, ToolRegistry, ToolResult, ToolSpec

logger = logging.getLogger(__name__)

CAMERA_ROLES = frozenset({Role.director, Role.human})
CUE_LOG_PORT = "cue_log"
OBS_PORT = "obs_port"
# The automatic director; a director god's camera tools report to it (touch).
DIRECTOR_ACTIVITY_PORT = "director_activity"
# `aigod_camera_move` accepts 0..30 s; the bridge default is 2.0.
MAX_MOVE_DURATION_S = 30.0


class CameraMoveArgs(ContractModel):
    """Arguments of `camera_move`."""

    x: float = Field(allow_inf_nan=False, description="Tile x; an integer is a tile center.")
    y: float = Field(allow_inf_nan=False, description="Tile y; an integer is a tile center.")
    zoom: float | None = Field(
        default=None,
        gt=0,
        allow_inf_nan=False,
        description="Orthographic size; smaller is closer. Kept when omitted.",
    )
    duration_s: float | None = Field(
        default=None,
        ge=0,
        le=MAX_MOVE_DURATION_S,
        allow_inf_nan=False,
        description="Glide time in seconds (0..30). The bridge default is 2.",
    )

    @field_validator("x", "y", "zoom", "duration_s", mode="before")
    @classmethod
    def numbers_are_not_bools(cls, value: object) -> object:
        if isinstance(value, bool):
            raise ValueError("has the wrong type")
        return value


class CameraFollowArgs(ContractModel):
    """Arguments of `camera_follow`."""

    actor_id: int = Field(ge=0, description="Actor id to follow.")
    zoom: float | None = Field(
        default=None,
        gt=0,
        allow_inf_nan=False,
        description="Orthographic size while following; kept when omitted.",
    )

    @field_validator("actor_id", "zoom", mode="before")
    @classmethod
    def numbers_are_not_bools(cls, value: object) -> object:
        if isinstance(value, bool):
            raise ValueError("has the wrong type")
        return value


class NoArgs(ContractModel):
    """These tools take no arguments."""


class UiCleanArgs(ContractModel):
    """Arguments of `ui_clean`."""

    on: bool = Field(description="True hides the main UI (the clean plate); false restores it.")


class SetSceneArgs(ContractModel):
    """Arguments of `set_scene`."""

    name: str = Field(
        min_length=1,
        max_length=128,
        description=(
            'Scene preset from hub.toml `[obs.scenes]` ("main", "map", "credits")'
            " or an OBS scene name."
        ),
    )

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("must not be empty")
        return cleaned


async def camera_move(ctx: ToolContext, args: CameraMoveArgs) -> ToolResult:
    """Glide the camera to a tile, optionally changing the zoom."""
    _note_director(ctx)
    payload: dict[str, Any] = {"x": args.x, "y": args.y}
    if args.zoom is not None:
        payload["zoom"] = args.zoom
    if args.duration_s is not None:
        payload["duration_s"] = args.duration_s
    result = await ctx.bridge.call("aigod_camera_move", payload)
    cue_id = await _log_cue(
        ctx,
        text=f"camera move to ({args.x:g}, {args.y:g})",
        x=round(args.x),
        y=round(args.y),
        params={"tool": "camera_move", **_without_none(zoom=args.zoom, duration_s=args.duration_s)},
    )
    return ToolResult(_with_cue(result, cue_id))


async def camera_follow(ctx: ToolContext, args: CameraFollowArgs) -> ToolResult:
    """Follow an actor; re-apply the clean plate when it was on."""
    _note_director(ctx)
    payload: dict[str, Any] = {"actor_id": args.actor_id}
    if args.zoom is not None:
        payload["zoom"] = args.zoom
    hidden = await _main_hidden(ctx)
    result = await ctx.bridge.call("aigod_camera_follow", payload)
    reapplied = False
    if hidden:
        reapplied = await _restore_clean_plate(ctx)
    cue_id = await _log_cue(
        ctx,
        text=f"follow actor {args.actor_id}",
        params={"tool": "camera_follow", **_without_none(actor_id=args.actor_id, zoom=args.zoom)},
    )
    data = _with_cue(result, cue_id)
    data["main_hidden_reapplied"] = reapplied
    return ToolResult(data)


async def camera_fit(ctx: ToolContext, _args: NoArgs) -> ToolResult:
    """Fit the whole map in view."""
    _note_director(ctx)
    result = await ctx.bridge.call("aigod_camera_fit_world", {})
    cue_id = await _log_cue(ctx, text="camera fit world", params={"tool": "camera_fit"})
    return ToolResult(_with_cue(result, cue_id))


async def ui_clean(ctx: ToolContext, args: UiCleanArgs) -> ToolResult:
    """Hide or restore the main UI for a clean recording plate."""
    _note_director(ctx)
    result = await ctx.bridge.call("aigod_ui_set", {"main_hidden": args.on})
    cue_id = await _log_cue(
        ctx,
        text="clean plate on" if args.on else "clean plate off",
        params={"tool": "ui_clean", "main_hidden": args.on},
    )
    return ToolResult(_with_cue(result, cue_id))


async def set_scene(ctx: ToolContext, args: SetSceneArgs) -> ToolResult:
    """Switch the OBS program scene. Needs `[obs] enabled = true`."""
    _note_director(ctx)
    if not ctx.container.contains(OBS_PORT):
        raise HubError(HubErrorCode.NOT_FOUND, "OBS is not enabled")
    obs = ctx.container.get(OBS_PORT)
    await obs.set_scene(args.name)
    cue_id = await _log_cue(
        ctx,
        text=f"scene {args.name}",
        params={"tool": "set_scene", "scene": args.name},
    )
    return ToolResult(_with_cue({"scene": args.name}, cue_id))


def _note_director(ctx: ToolContext) -> None:
    """Tell the automatic director a director god is at the camera.

    The camera tools are not acting, so the pipeline publishes no `god_action`
    for them: this call is how the automatic director learns to stand down.
    The human is not a director and keeps the short human backoff instead.
    """
    if ctx.god.role != Role.director:
        return
    if not ctx.container.contains(DIRECTOR_ACTIVITY_PORT):
        return
    ctx.container.get(DIRECTOR_ACTIVITY_PORT).touch(ctx.god.god_id)


async def _main_hidden(ctx: ToolContext) -> bool | None:
    """The game's clean-plate flag, or None when the bridge cannot say."""
    try:
        state = await ctx.bridge.call("aigod_ui_get", {})
    except HubError:
        logger.debug("aigod_ui_get failed; skipping the clean-plate restore", exc_info=True)
        return None
    return bool(state.get("main_hidden"))


async def _restore_clean_plate(ctx: ToolContext) -> bool:
    """Re-apply the clean plate through g11's command after a follow."""
    try:
        await ctx.bridge.call("aigod_ui_set", {"main_hidden": True})
    except HubError:
        logger.warning("could not re-apply the clean plate after a follow", exc_info=True)
        return False
    return True


async def _log_cue(
    ctx: ToolContext,
    *,
    text: str,
    params: dict[str, Any],
    x: int | None = None,
    y: int | None = None,
) -> str | None:
    """Log one `camera` cue while recording. Returns its id, or None.

    A cue needs a `rec_time`; outside a recording the camera still moves and
    no cue is written, which is what the other cue writers do (p01 asks for an
    explicit time instead of a made-up one).
    """
    if not ctx.container.contains(CUE_LOG_PORT):
        return None
    cue_log = ctx.container.get(CUE_LOG_PORT)
    if getattr(cue_log, "finished", True):
        return None
    start_rec = ctx.clock.rec_time()
    if start_rec is None:
        return None
    try:
        cue = await cue_log.add(
            CueKind.camera,
            start_rec=start_rec,
            god_id=ctx.god.god_id,
            text=text,
            x=x,
            y=y,
            params=params,
        )
    except HubError:
        # The camera already moved; a failed cue write must not fail the call.
        logger.warning("camera cue was not written for %s", text, exc_info=True)
        return None
    return cue.cue_id


def _with_cue(data: dict[str, Any], cue_id: str | None) -> dict[str, Any]:
    """The bridge result, plus the cue id when one was written."""
    result = dict(data)
    if cue_id is not None:
        result["cue_id"] = cue_id
    return result


def _without_none(**values: Any) -> dict[str, Any]:
    """The cue params without the arguments the caller left out."""
    return {name: value for name, value in values.items() if value is not None}


def register(registry: ToolRegistry) -> None:
    """Register the camera tools for the director and the human."""
    registry.add(
        ToolSpec(
            name="camera_move",
            group="camera",
            description=(
                "Glide the camera to a tile position, optionally changing the zoom"
                " (smaller is closer). Director and human only; costs no mana."
            ),
            params=CameraMoveArgs,
            roles=CAMERA_ROLES,
            acting=False,
            price_key=None,
            handler=camera_move,
        )
    )
    registry.add(
        ToolSpec(
            name="camera_follow",
            group="camera",
            description=(
                "Follow one actor with the camera. Re-applies the clean plate when"
                " it was on. Director and human only; costs no mana."
            ),
            params=CameraFollowArgs,
            roles=CAMERA_ROLES,
            acting=False,
            price_key=None,
            handler=camera_follow,
        )
    )
    registry.add(
        ToolSpec(
            name="camera_fit",
            group="camera",
            description=(
                "Show the whole map (the wide shot). Director and human only; costs no mana."
            ),
            params=NoArgs,
            roles=CAMERA_ROLES,
            acting=False,
            price_key=None,
            handler=camera_fit,
        )
    )
    registry.add(
        ToolSpec(
            name="ui_clean",
            group="camera",
            description=(
                "Hide the game's main UI for a clean recording plate, or restore it."
                " Director and human only; costs no mana."
            ),
            params=UiCleanArgs,
            roles=CAMERA_ROLES,
            acting=False,
            price_key=None,
            handler=ui_clean,
        )
    )
    registry.add(
        ToolSpec(
            name="set_scene",
            group="camera",
            description=(
                "Switch the OBS program scene by preset name from hub.toml"
                " (main, map, credits) or by OBS scene name. Needs OBS enabled."
                " Director and human only; costs no mana."
            ),
            params=SetSceneArgs,
            roles=CAMERA_ROLES,
            acting=False,
            price_key=None,
            handler=set_scene,
        )
    )
