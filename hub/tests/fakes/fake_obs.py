"""A fake OBS: obs-websocket v5 requests and events, in memory.

`FakeObs` implements `aigod.studio.obs.transport.ObsTransport`, so the OBS
tests run without the `obs` extra and without a real OBS. It answers the
requests the controller sends, records every request, and lets a test decide
when `RecordStateChanged` events arrive: by default `StartRecord` emits
"started" at once, and `emit_started=False` proves the controller's clock
waits for the event instead of the request.

Chapter support follows OBS 30.2: `CreateRecordChapter` is advertised in
`availableRequests` (and answered) only from 30.2 on, and an older OBS rejects
an unknown request with code 204 the way obs-websocket does. A test may also
make any request fail with `fail={request_type: (code, comment)}`.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from aigod.studio.obs.transport import ObsConnectionError, ObsRequestError

# The file OBS writes when a test does not pass one.
DEFAULT_RECORDED_FILE = "recordings/take-0001.mkv"
DEFAULT_SCENES = ("Main", "Map", "Credits")
RECORD_STATE_EVENT = "RecordStateChanged"
RECORD_STARTED = "OBS_WEBSOCKET_OUTPUT_STARTED"
RECORD_STOPPED = "OBS_WEBSOCKET_OUTPUT_STOPPED"

_REQUEST_METHODS: dict[str, str] = {
    "GetVersion": "_get_version",
    "GetRecordStatus": "_get_record_status",
    "StartRecord": "_start_record",
    "StopRecord": "_stop_record",
    "SetCurrentProgramScene": "_set_current_program_scene",
    "GetCurrentProgramScene": "_get_current_program_scene",
    "CreateRecordChapter": "_create_record_chapter",
}


def _requests_for(version: str) -> list[str]:
    """The requests this fake OBS advertises for `version`."""
    base = [
        "GetVersion",
        "GetRecordStatus",
        "StartRecord",
        "StopRecord",
        "SetCurrentProgramScene",
        "GetCurrentProgramScene",
    ]
    if _version_at_least(version, (30, 2, 0)):
        base.append("CreateRecordChapter")
    return base


def _version_at_least(version: str, wanted: tuple[int, ...]) -> bool:
    """True when `version` (for example `30.2.0`) is at least `wanted`."""
    parts: list[int] = []
    for piece in version.split("."):
        digits = "".join(char for char in piece if char.isdigit())
        if digits == "":
            break
        parts.append(int(digits))
    return tuple(parts) >= wanted


class FakeObs:
    """An in-memory OBS. `requests` keeps every call for assertions."""

    def __init__(
        self,
        *,
        recorded_file: str | Path = DEFAULT_RECORDED_FILE,
        scenes: Sequence[str] = DEFAULT_SCENES,
        version: str = "31.0.0",
        available_requests: Sequence[str] | None = None,
        emit_started: bool = True,
        emit_stopped: bool = True,
        stop_returns_path: bool = True,
        fail: Mapping[str, tuple[int, str]] | None = None,
    ) -> None:
        self.recorded_file = str(recorded_file)
        self.scenes = list(scenes)
        self.current_scene = self.scenes[0] if self.scenes else ""
        self.version = version
        if available_requests is None:
            self.available_requests = _requests_for(version)
        else:
            self.available_requests = list(available_requests)
        self.emit_started = emit_started
        self.emit_stopped = emit_stopped
        self.stop_returns_path = stop_returns_path
        self.fail = dict(fail or {})
        self.connected = False
        self.connect_count = 0
        self.close_count = 0
        self.record_active = False
        self.record_paused = False
        self.output_bytes = 0
        self.output_duration_ms = 0
        self.requests: list[tuple[str, dict[str, Any]]] = []
        self.events: list[tuple[str, dict[str, Any]]] = []
        self.chapters: list[str] = []
        self._handler: Callable[[str, dict[str, Any]], None] | None = None

    # -- transport ---------------------------------------------------------

    def connect(self) -> None:
        """Accept the connection."""
        self.connected = True
        self.connect_count += 1

    def close(self) -> None:
        """Drop the connection and count the close."""
        self.drop_connection()
        self.close_count += 1

    def on_event(self, handler: Callable[[str, dict[str, Any]], None]) -> None:
        """Keep `handler` for every event this OBS emits."""
        self._handler = handler

    def request(
        self, request_type: str, request_data: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Answer one obs-websocket request, or raise a transport error."""
        if not self.connected:
            raise ObsConnectionError("OBS socket disconnected")
        data = dict(request_data or {})
        self.requests.append((request_type, data))
        failure = self.fail.get(request_type)
        if failure is not None:
            code, comment = failure
            raise ObsRequestError(request_type, code, comment)
        method = _REQUEST_METHODS.get(request_type)
        if method is None:
            raise ObsRequestError(request_type, 204, f"Unknown request type: {request_type}")
        return getattr(self, method)(data)

    # -- helpers for tests -------------------------------------------------

    def drop_connection(self) -> None:
        """Drop both sockets without informing the controller."""
        self.connected = False

    def emit_event(self, event_name: str, data: dict[str, Any]) -> None:
        """Deliver one event when the event socket is connected."""
        payload = dict(data)
        self.events.append((event_name, payload))
        if self.connected and self._handler is not None:
            self._handler(event_name, payload)

    def sent(self, request_type: str) -> list[dict[str, Any]]:
        """The request data of every `request_type` the controller sent."""
        return [data for name, data in self.requests if name == request_type]

    @property
    def request_names(self) -> list[str]:
        """The request types in the order the controller sent them."""
        return [name for name, _ in self.requests]

    # -- request handlers --------------------------------------------------

    def _get_version(self, data: dict[str, Any]) -> dict[str, Any]:
        return {
            "obsVersion": self.version,
            "obsWebSocketVersion": "5.4.2",
            "availableRequests": list(self.available_requests),
            "supportedImageFormats": ["png"],
            "platform": "windows",
            "rpcVersion": 1,
        }

    def _get_record_status(self, data: dict[str, Any]) -> dict[str, Any]:
        return {
            "outputActive": self.record_active,
            "outputPaused": self.record_paused,
            "outputPath": self.recorded_file if self.record_active else "",
            "outputDuration": self.output_duration_ms,
            "outputBytes": self.output_bytes,
        }

    def _start_record(self, data: dict[str, Any]) -> dict[str, Any]:
        self.record_active = True
        self.record_paused = False
        self.output_duration_ms = 0
        if self.emit_started:
            self.emit_event(
                RECORD_STATE_EVENT,
                {
                    "outputActive": True,
                    "outputPath": self.recorded_file,
                    "outputState": RECORD_STARTED,
                },
            )
        return {}

    def _stop_record(self, data: dict[str, Any]) -> dict[str, Any]:
        self.record_active = False
        self.record_paused = False
        if self.emit_stopped:
            self.emit_event(
                RECORD_STATE_EVENT,
                {
                    "outputActive": False,
                    "outputPath": self.recorded_file,
                    "outputState": RECORD_STOPPED,
                },
            )
        return {"outputPath": self.recorded_file} if self.stop_returns_path else {}

    def _set_current_program_scene(self, data: dict[str, Any]) -> dict[str, Any]:
        name = data.get("sceneName", "")
        if self.scenes and name not in self.scenes:
            raise ObsRequestError("SetCurrentProgramScene", 600, f"No scene named '{name}'")
        self.current_scene = name
        return {"sceneName": name}

    def _get_current_program_scene(self, data: dict[str, Any]) -> dict[str, Any]:
        return {"sceneName": self.current_scene}

    def _create_record_chapter(self, data: dict[str, Any]) -> dict[str, Any]:
        if "CreateRecordChapter" not in self.available_requests:
            raise ObsRequestError(
                "CreateRecordChapter", 204, "Unknown request type: CreateRecordChapter"
            )
        if not self.record_active:
            raise ObsRequestError("CreateRecordChapter", 501, "Recording is not active")
        self.chapters.append(data.get("chapterName", ""))
        return {}
