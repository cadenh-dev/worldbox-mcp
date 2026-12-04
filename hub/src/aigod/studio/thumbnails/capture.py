"""Async bridge capture helpers for episode atlas and highlight screenshots."""

from __future__ import annotations

import asyncio
import base64
import binascii
import logging
from typing import Any

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.ports import BridgePort

logger = logging.getLogger(__name__)

SETTLE_S = 1.0


def _decode_screenshot(result: dict[str, Any]) -> bytes:
    encoded = result.get("base64")
    if not isinstance(encoded, str) or not encoded:
        raise HubError(HubErrorCode.INTERNAL, "bridge screenshot response missing base64 data")
    try:
        return base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HubError(HubErrorCode.INTERNAL, f"invalid bridge screenshot base64: {exc}") from exc


async def _restore_state(
    bridge: BridgePort,
    prev_ui: dict[str, Any],
    prev_cam: dict[str, Any],
    *,
    suppress_errors: bool = False,
) -> None:
    first_error: Exception | None = None
    try:
        await bridge.call(
            "aigod_ui_set",
            {
                "main_hidden": prev_ui["main_hidden"],
                "layers": prev_ui["layers"],
            },
        )
    except Exception as exc:
        if suppress_errors:
            logger.warning("failed to restore UI state: %s", exc, exc_info=True)
        else:
            first_error = exc

    try:
        await bridge.call(
            "aigod_camera_move",
            {
                "x": prev_cam["x"],
                "y": prev_cam["y"],
                "zoom": prev_cam["zoom"],
                "duration_s": 0,
            },
        )
    except Exception as exc:
        if suppress_errors or first_error is not None:
            logger.warning("failed to restore camera state: %s", exc, exc_info=True)
        else:
            first_error = exc

    if first_error is not None:
        raise first_error


async def capture_atlas(bridge: BridgePort) -> bytes:
    """Capture a full-world PNG with the kingdoms layer on and main UI hidden."""
    prev_ui = await bridge.call("aigod_ui_get", {})
    prev_cam = await bridge.call("aigod_camera_get", {})
    captured = False
    try:
        await bridge.call(
            "aigod_ui_set",
            {"main_hidden": True, "layers": {"kingdoms": True}},
        )
        await bridge.call("aigod_camera_fit_world", {"duration_s": 0.5})
        await asyncio.sleep(SETTLE_S)
        shot = await bridge.call("screenshot", {"max_dimension": 0, "format": "png"})
        result = _decode_screenshot(shot)
        captured = True
        return result
    finally:
        await _restore_state(bridge, prev_ui, prev_cam, suppress_errors=not captured)


async def capture_highlight(bridge: BridgePort, x: float, y: float) -> bytes:
    """Capture a 1920px-max JPEG centered on `(x, y)` with UI hidden and map layers off."""
    prev_ui = await bridge.call("aigod_ui_get", {})
    prev_cam = await bridge.call("aigod_camera_get", {})
    all_off = {layer: False for layer in prev_ui.get("layers", {})}
    captured = False
    try:
        await bridge.call(
            "aigod_ui_set",
            {"main_hidden": True, "layers": all_off},
        )
        await bridge.call("aigod_camera_move", {"x": x, "y": y, "duration_s": 0})
        await asyncio.sleep(SETTLE_S)
        shot = await bridge.call("screenshot", {"max_dimension": 1920, "format": "jpg"})
        result = _decode_screenshot(shot)
        captured = True
        return result
    finally:
        await _restore_state(bridge, prev_ui, prev_cam, suppress_errors=not captured)
