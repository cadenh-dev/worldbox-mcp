"""Tests for `aigod.studio.thumbnails.capture`."""

from __future__ import annotations

import io
from typing import Any

import pytest
from fakes.client import FakeBridgeClient
from fakes.fake_bridge import make_app
from fakes.fake_world import FakeWorld
from PIL import Image

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.studio.thumbnails import capture


class _RecordingBridge:
    def __init__(
        self,
        inner: FakeBridgeClient,
        *,
        fail_on: str | set[str] | None = None,
        fail_on_call: set[int] | None = None,
    ) -> None:
        self._inner = inner
        self._fail_on = {fail_on} if isinstance(fail_on, str) else set(fail_on or ())
        self._fail_on_call = set(fail_on_call or ())
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        call_index = len(self.calls)
        self.calls.append((name, dict(args)))
        if name in self._fail_on or call_index in self._fail_on_call:
            raise HubError(HubErrorCode.GAME_REJECTED, f"simulated failure on {name}")
        return await self._inner.call(name, args)

    async def health(self) -> dict[str, Any]:
        return await self._inner.health()


@pytest.mark.asyncio
async def test_capture_atlas_call_order_and_restore(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(capture, "SETTLE_S", 0.0)
    world = FakeWorld(width=64, height=64)
    inner = FakeBridgeClient(make_app(world))
    await inner.call("aigod_ui_set", {"main_hidden": False, "layers": {"cities": True}})
    await inner.call("aigod_camera_move", {"x": 12.5, "y": 24.5, "zoom": 30.0, "duration_s": 0})
    saved_ui = await inner.call("aigod_ui_get", {})
    saved_cam = await inner.call("aigod_camera_get", {})

    bridge = _RecordingBridge(inner)
    png_bytes = await capture.capture_atlas(bridge)

    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    with Image.open(io.BytesIO(png_bytes)) as img:
        assert img.format == "PNG"

    assert bridge.calls == [
        ("aigod_ui_get", {}),
        ("aigod_camera_get", {}),
        ("aigod_ui_set", {"main_hidden": True, "layers": {"kingdoms": True}}),
        ("aigod_camera_fit_world", {"duration_s": 0.5}),
        ("screenshot", {"max_dimension": 0, "format": "png"}),
        ("aigod_ui_set", {"main_hidden": saved_ui["main_hidden"], "layers": saved_ui["layers"]}),
        (
            "aigod_camera_move",
            {"x": saved_cam["x"], "y": saved_cam["y"], "zoom": saved_cam["zoom"], "duration_s": 0},
        ),
    ]
    assert await inner.call("aigod_ui_get", {}) == saved_ui
    restored_cam = await inner.call("aigod_camera_get", {})
    assert restored_cam["x"] == pytest.approx(saved_cam["x"])
    assert restored_cam["y"] == pytest.approx(saved_cam["y"])
    assert restored_cam["zoom"] == pytest.approx(saved_cam["zoom"])


@pytest.mark.asyncio
async def test_capture_highlight_call_order_and_restore(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(capture, "SETTLE_S", 0.0)
    world = FakeWorld(width=64, height=64)
    inner = FakeBridgeClient(make_app(world))
    await inner.call("aigod_ui_set", {"main_hidden": False, "layers": {"kingdoms": True}})
    await inner.call("aigod_camera_move", {"x": 10.0, "y": 15.0, "zoom": 25.0, "duration_s": 0})
    saved_ui = await inner.call("aigod_ui_get", {})
    saved_cam = await inner.call("aigod_camera_get", {})
    all_off = {layer: False for layer in saved_ui["layers"]}

    bridge = _RecordingBridge(inner)
    jpg_bytes = await capture.capture_highlight(bridge, 40, 50)

    with Image.open(io.BytesIO(jpg_bytes)) as img:
        assert img.format == "JPEG"

    assert bridge.calls == [
        ("aigod_ui_get", {}),
        ("aigod_camera_get", {}),
        ("aigod_ui_set", {"main_hidden": True, "layers": all_off}),
        ("aigod_camera_move", {"x": 40, "y": 50, "duration_s": 0}),
        ("screenshot", {"max_dimension": 1920, "format": "jpg"}),
        ("aigod_ui_set", {"main_hidden": saved_ui["main_hidden"], "layers": saved_ui["layers"]}),
        (
            "aigod_camera_move",
            {"x": saved_cam["x"], "y": saved_cam["y"], "zoom": saved_cam["zoom"], "duration_s": 0},
        ),
    ]
    assert await inner.call("aigod_ui_get", {}) == saved_ui
    restored_cam = await inner.call("aigod_camera_get", {})
    assert restored_cam["x"] == pytest.approx(saved_cam["x"])
    assert restored_cam["y"] == pytest.approx(saved_cam["y"])
    assert restored_cam["zoom"] == pytest.approx(saved_cam["zoom"])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "caller",
    [
        capture.capture_atlas,
        lambda bridge: capture.capture_highlight(bridge, 40, 50),
    ],
    ids=["atlas", "highlight"],
)
async def test_capture_restores_ui_and_camera_after_screenshot_error(
    monkeypatch: pytest.MonkeyPatch,
    caller,
) -> None:
    monkeypatch.setattr(capture, "SETTLE_S", 0.0)
    world = FakeWorld(width=64, height=64)
    inner = FakeBridgeClient(make_app(world))
    await inner.call("aigod_ui_set", {"main_hidden": False, "layers": {"religions": True}})
    await inner.call("aigod_camera_move", {"x": 11.0, "y": 22.0, "zoom": 20.0, "duration_s": 0})
    saved_ui = await inner.call("aigod_ui_get", {})
    saved_cam = await inner.call("aigod_camera_get", {})

    bridge = _RecordingBridge(inner, fail_on="screenshot")
    with pytest.raises(HubError) as exc_info:
        await caller(bridge)

    assert exc_info.value.code == HubErrorCode.GAME_REJECTED
    assert [name for name, _ in bridge.calls[-2:]] == ["aigod_ui_set", "aigod_camera_move"]
    assert await inner.call("aigod_ui_get", {}) == saved_ui
    restored_cam = await inner.call("aigod_camera_get", {})
    assert restored_cam["x"] == pytest.approx(saved_cam["x"])
    assert restored_cam["y"] == pytest.approx(saved_cam["y"])
    assert restored_cam["zoom"] == pytest.approx(saved_cam["zoom"])


@pytest.mark.asyncio
async def test_restore_failure_after_screenshot_error_keeps_screenshot_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(capture, "SETTLE_S", 0.0)
    world = FakeWorld(width=64, height=64)
    inner = FakeBridgeClient(make_app(world))

    class _DistinctErrorBridge(_RecordingBridge):
        async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
            call_index = len(self.calls)
            self.calls.append((name, dict(args)))
            if name == "screenshot":
                raise HubError(HubErrorCode.GAME_REJECTED, "screenshot failed")
            if call_index >= 5:
                raise HubError(HubErrorCode.INTERNAL, f"restore failed on {name}")
            return await self._inner.call(name, args)

    bridge = _DistinctErrorBridge(inner)
    with pytest.raises(HubError) as exc_info:
        await capture.capture_atlas(bridge)

    assert exc_info.value.code == HubErrorCode.GAME_REJECTED
    assert "screenshot failed" in str(exc_info.value)
    assert [name for name, _ in bridge.calls[-2:]] == ["aigod_ui_set", "aigod_camera_move"]


@pytest.mark.asyncio
async def test_ui_restore_failure_still_attempts_camera_restore(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(capture, "SETTLE_S", 0.0)
    world = FakeWorld(width=64, height=64)
    inner = FakeBridgeClient(make_app(world))
    await inner.call("aigod_camera_move", {"x": 9.0, "y": 14.0, "zoom": 18.0, "duration_s": 0})
    saved_cam = await inner.call("aigod_camera_get", {})

    # Call index 5 is the restore `aigod_ui_set` after `screenshot` succeeds.
    bridge = _RecordingBridge(inner, fail_on_call={5})
    with pytest.raises(HubError) as exc_info:
        await capture.capture_atlas(bridge)

    assert exc_info.value.code == HubErrorCode.GAME_REJECTED
    assert [name for name, _ in bridge.calls[-2:]] == ["aigod_ui_set", "aigod_camera_move"]
    restored_cam = await inner.call("aigod_camera_get", {})
    assert restored_cam["x"] == pytest.approx(saved_cam["x"])
    assert restored_cam["y"] == pytest.approx(saved_cam["y"])
    assert restored_cam["zoom"] == pytest.approx(saved_cam["zoom"])
