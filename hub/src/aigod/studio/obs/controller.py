"""OBS control for one episode: recording, the clock, scenes, chapters, recovery.

`ObsController` implements `ObsPort` (CONTRACTS.md section 7) on top of any
`ObsTransport`; the real one talks obs-websocket v5 through `obsws-python`.

The recording clock is driven by OBS, not by the request. `start_record()`
asks OBS to start and then waits for the `RecordStateChanged` "started" event;
only that event calls `clock.start_recording(now)`. When OBS was already
recording before the request (started by hand, for example), the clock is
anchored at the moment the hub sees it, which is the best start time OBS
offers.

Restart rule (E5 p02, "From p01"). A hub that starts again and finds
`recording.started_wall` in `episode.json` with no `recording.file` knows a
recording was started and never stopped. `recover()` asks OBS:

* OBS is still recording: the clock is rebuilt from `recording.started_wall`,
  so `rec_time()` continues where the old process left it.
* OBS is not recording: the recording is marked interrupted with
  `episode.json state["recording_interrupted"] = true`, and the clock stays off.

`recording.file` is only ever written by `stop_record()`, from the path OBS
reports; recovery never invents one. `stop_record()` also rebuilds the clock
from `started_wall` when it runs in a fresh process, so the end time of a
recording that survived a restart is still the real one.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from aigod.contracts.config import HubConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.ports import Clock
from aigod.core.episode import Episode
from aigod.studio.obs.client import ObsWebsocketClient
from aigod.studio.obs.scenes import resolve_scene
from aigod.studio.obs.transport import (
    ObsConnectionError,
    ObsRequestError,
    ObsTransport,
)

if TYPE_CHECKING:
    from aigod.studio.cues.log import CueLog

logger = logging.getLogger(__name__)

RECORD_STATE_EVENT = "RecordStateChanged"
RECORD_STARTED = "OBS_WEBSOCKET_OUTPUT_STARTED"
RECORD_STOPPED = "OBS_WEBSOCKET_OUTPUT_STOPPED"
CREATE_CHAPTER = "CreateRecordChapter"
CHAPTER_VERSION = (30, 2, 0)
CHAPTER_NAME_MAX = 64
# How long to wait for OBS to report a record-state change.
DEFAULT_TIMEOUT_S = 10.0


class RecordingClock(Clock, Protocol):
    """The part of `EpisodeClock` that OBS control drives.

    `Clock` gives `now_wall` and `rec_time`; a recording clock also starts and
    stops, and `stop_recording` returns the final `rec_time`.
    """

    def start_recording(self, at_wall: datetime) -> None: ...

    def stop_recording(self) -> float: ...


class ObsController:
    """`ObsPort` over one OBS instance, for one episode.

    `cue_log` is optional. When it is given, `stop_record()` finishes it with
    the final `rec_time` (the p01 contract: `end = clock.stop_recording()`,
    then `cue_log.finish(end)`).
    """

    def __init__(
        self,
        transport: ObsTransport,
        clock: RecordingClock,
        episode: Episode,
        *,
        scenes: Mapping[str, str] | None = None,
        cue_log: CueLog | None = None,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        chapters: bool | None = None,
    ) -> None:
        self._transport = transport
        self._clock = clock
        self._episode = episode
        self._scenes = dict(scenes or {})
        self._cue_log = cue_log
        self._timeout_s = timeout_s
        self._chapters = chapters
        self._loop: asyncio.AbstractEventLoop | None = None
        self._connected = False
        self._listening = False
        self._started: asyncio.Future[None] | None = None
        self._stopped: asyncio.Future[dict[str, Any]] | None = None
        self._start_failure: HubError | None = None
        self._last_output_path: str | None = None

    async def connect(self) -> None:
        """Connect to OBS and start delivering events. Safe to call twice."""
        if self._connected:
            return
        self._loop = asyncio.get_running_loop()
        if not self._listening:
            self._transport.on_event(self._on_event)
            self._listening = True
        try:
            await asyncio.to_thread(self._transport.connect)
        except ObsConnectionError as exc:
            raise HubError(HubErrorCode.INTERNAL, f"cannot reach OBS: {exc}") from None
        self._connected = True

    async def close(self) -> None:
        """Disconnect. Events that are still in flight are ignored."""
        self._connected = False
        if not self._listening:
            return
        try:
            await asyncio.to_thread(self._transport.close)
        except ObsConnectionError as exc:
            logger.warning("OBS did not close cleanly: %s", exc)
        self._listening = False

    async def start_record(self) -> None:
        """Ask OBS to record; the clock starts when OBS reports it started."""
        await self.connect()
        status = await self.record_status()
        if status["recording"]:
            self._start_clock()
            return
        started = self._fresh_future()
        self._started = started
        self._start_failure = None
        try:
            await self._request("StartRecord")
            await asyncio.wait_for(asyncio.shield(started), self._timeout_s)
        except TimeoutError:
            raise HubError(
                HubErrorCode.INTERNAL,
                f"OBS did not report recording started within {self._timeout_s:g} s",
            ) from None
        finally:
            self._started = None
        failure = self._start_failure
        self._start_failure = None
        if failure is not None:
            raise failure

    async def stop_record(self) -> Path:
        """Stop recording, store the file in `episode.json`, return the path."""
        await self.connect()
        # A stop in a fresh process has no armed clock: rebuild it first, so
        # the end time is measured from the real recording start.
        await self._arm_clock_from_episode()
        stopped = self._fresh_future()
        self._stopped = stopped
        try:
            response = await self._request("StopRecord")
            output = _text_field(response, "outputPath", "output_path")
            if output is None:
                output = self._last_output_path
            if output is None:
                output = await self._await_stopped_path(stopped)
        finally:
            self._stopped = None
        if output is None:
            raise HubError(HubErrorCode.INTERNAL, "OBS did not report the recording file path")
        path = Path(output)
        await asyncio.to_thread(self._store_file, path)
        end = self._stop_clock()
        if end is not None:
            await self._finish_cue_log(end)
        return path

    async def set_scene(self, name: str) -> None:
        """Switch the program scene. `name` is a preset name or a scene name."""
        scene = resolve_scene(self._scenes, name)
        await self.connect()
        await self._request("SetCurrentProgramScene", {"sceneName": scene})

    async def current_scene(self) -> str | None:
        """The name of the scene OBS is showing, or None if it does not say."""
        await self.connect()
        response = await self._request("GetCurrentProgramScene")
        return _text_field(
            response,
            "sceneName",
            "scene_name",
            "currentProgramSceneName",
            "current_program_scene_name",
        )

    async def record_status(self) -> dict[str, Any]:
        """OBS recording state: active, paused, file, duration, chapter support."""
        await self.connect()
        response = await self._request("GetRecordStatus")
        duration_ms = _number_field(response, "outputDuration", "output_duration")
        return {
            "recording": bool(_field(response, "outputActive", "output_active")),
            "paused": bool(_field(response, "outputPaused", "output_paused")),
            "output_path": _text_field(response, "outputPath", "output_path"),
            "output_duration_s": duration_ms / 1000.0 if duration_ms is not None else None,
            "chapters": await self.supports_chapters(),
        }

    async def supports_chapters(self) -> bool:
        """True when OBS can write chapters (OBS 30.2+, Hybrid MP4 recording)."""
        if self._chapters is not None:
            return self._chapters
        response = await self._request("GetVersion")
        available = _field(response, "availableRequests", "available_requests")
        if isinstance(available, list):
            self._chapters = CREATE_CHAPTER in available
            return self._chapters
        version = _text_field(response, "obsVersion", "obs_version")
        self._chapters = _version_at_least(version, CHAPTER_VERSION)
        return self._chapters

    async def mark_chapter(self, name: str | None = None) -> bool:
        """Write one chapter marker. False when OBS cannot take one.

        A refusal (an old OBS, or a record format without chapters) turns
        chapters off for the rest of the episode; the cue log still has them.
        """
        await self.connect()
        if not await self.supports_chapters():
            return False
        request_data = {"chapterName": name[:CHAPTER_NAME_MAX]} if name else {}
        try:
            await self._send(CREATE_CHAPTER, request_data)
        except ObsRequestError as exc:
            self._chapters = False
            logger.info("OBS refused a chapter marker; chapters off for this episode: %s", exc)
            return False
        except ObsConnectionError as exc:
            raise HubError(HubErrorCode.INTERNAL, f"cannot reach OBS: {exc}") from None
        return True

    async def recover(self) -> dict[str, Any]:
        """Apply the restart rule from the module docstring.

        Returns what happened: `action` is `none`, `rebuilt` or `interrupted`,
        with the persisted `started_wall` and the resulting `rec_time`.
        """
        started = self._episode.record.recording.started_wall
        stored = self._episode.record.recording.file
        if started is None or stored is not None:
            return {
                "action": "none",
                "reason": "no unfinished recording in episode.json",
                "started_wall": None if started is None else started.isoformat(),
            }
        status = await self.record_status()
        if not status["recording"]:
            await asyncio.to_thread(self._mark_interrupted)
            return {
                "action": "interrupted",
                "started_wall": started.isoformat(),
                "rec_time": self._clock.rec_time(),
            }
        self._start_clock(at=started)
        return {
            "action": "rebuilt",
            "started_wall": started.isoformat(),
            "rec_time": self._clock.rec_time(),
        }

    async def _request(
        self, request_type: str, request_data: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Send a request and map a transport failure to `HubError`."""
        try:
            return await self._send(request_type, request_data)
        except ObsConnectionError as exc:
            raise HubError(HubErrorCode.INTERNAL, f"cannot reach OBS: {exc}") from None
        except ObsRequestError as exc:
            raise HubError(HubErrorCode.INTERNAL, str(exc)) from None

    async def _send(
        self, request_type: str, request_data: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """The blocking transport call, in a worker thread."""
        return await asyncio.to_thread(self._transport.request, request_type, request_data)

    def _on_event(self, name: str, data: dict[str, Any]) -> None:
        """Transport callback. Runs on an unknown thread; hops to the loop."""
        if name != RECORD_STATE_EVENT:
            return
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        loop.call_soon_threadsafe(self._dispatch_record_state, dict(data))

    def _dispatch_record_state(self, data: dict[str, Any]) -> None:
        """Apply one `RecordStateChanged` payload on the hub's event loop."""
        state = _field(data, "outputState", "output_state")
        if state == RECORD_STARTED:
            self._on_started(data)
        elif state == RECORD_STOPPED:
            self._on_stopped(data)

    def _on_started(self, data: dict[str, Any]) -> None:
        """OBS is recording: start the clock, then release `start_record`."""
        output = _text_field(data, "outputPath", "output_path")
        if output is not None:
            self._last_output_path = output
        try:
            self._start_clock()
        except HubError as exc:
            self._start_failure = exc
        self._resolve(self._started, None)

    def _on_stopped(self, data: dict[str, Any]) -> None:
        """OBS stopped: keep the path for `stop_record`, then release it."""
        output = _text_field(data, "outputPath", "output_path")
        if output is not None:
            self._last_output_path = output
        self._resolve(self._stopped, data)

    def _start_clock(self, *, at: datetime | None = None) -> None:
        """Arm the clock unless it is already running."""
        if self._clock.rec_time() is not None:
            return
        self._clock.start_recording(self._clock.now_wall() if at is None else at)

    def _stop_clock(self) -> float | None:
        """Stop the clock and return the final `rec_time`, or None if it was off."""
        if self._clock.rec_time() is None:
            return None
        return self._clock.stop_recording()

    async def _await_stopped_path(self, stopped: asyncio.Future[Any]) -> str | None:
        """The path from the `RecordStateChanged` stop event, or None."""
        try:
            data = await asyncio.wait_for(asyncio.shield(stopped), self._timeout_s)
        except TimeoutError:
            return self._last_output_path
        return _text_field(data, "outputPath", "output_path") or self._last_output_path

    def _store_file(self, path: Path) -> None:
        """Write `recording.file` through h01's `Episode` API."""
        self._episode.record.recording.file = str(path)
        self._episode.save()

    def _mark_interrupted(self) -> None:
        """Record that a started recording never stopped."""
        self._episode.record.state["recording_interrupted"] = True
        self._episode.save()

    async def _arm_clock_from_episode(self) -> None:
        """Rebuild a running clock from `recording.started_wall` if needed."""
        started = self._episode.record.recording.started_wall
        stored = self._episode.record.recording.file
        if started is None or stored is not None or self._clock.rec_time() is not None:
            return
        try:
            self._clock.start_recording(started)
        except HubError as exc:
            logger.info("could not rebuild the recording clock: %s", exc)

    async def _finish_cue_log(self, end: float) -> None:
        """Finish p01's cue log with the final `rec_time`, best effort."""
        if self._cue_log is None:
            return
        try:
            path = await self._cue_log.finish(end)
        except HubError as exc:
            logger.warning("could not finish the cue log: %s", exc)
            return
        logger.info("cue log finished: %s", path)

    def _fresh_future(self) -> asyncio.Future[Any]:
        """A future on the running loop."""
        return asyncio.get_running_loop().create_future()

    @staticmethod
    def _resolve(future: asyncio.Future[Any] | None, value: Any) -> None:
        """Set `future` once; a stale waiter must not raise."""
        if future is not None and not future.done():
            future.set_result(value)


def make_controller(
    config: HubConfig,
    clock: RecordingClock,
    episode: Episode,
    *,
    transport: ObsTransport | None = None,
    cue_log: CueLog | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    chapters: bool | None = None,
) -> ObsController:
    """The OBS controller `config` describes.

    Without `transport` this builds the real obs-websocket client and so needs
    `[obs] enabled = true` and the `obs` extra; tests pass a `FakeObs`.
    """
    if transport is None:
        if not config.obs.enabled:
            raise HubError(
                HubErrorCode.BAD_ARGS,
                "OBS is disabled in hub.toml; set [obs] enabled = true",
            )
        transport = ObsWebsocketClient(config.obs.url, password_env=config.obs.password_env)
    return ObsController(
        transport,
        clock,
        episode,
        scenes=config.obs.scenes,
        cue_log=cue_log,
        timeout_s=timeout_s,
        chapters=chapters,
    )


def _field(data: Mapping[str, Any], *names: str) -> Any:
    """The first value present under any of `names` (camelCase or snake_case)."""
    for name in names:
        if name in data:
            return data[name]
    return None


def _text_field(data: Mapping[str, Any], *names: str) -> str | None:
    """A non-empty string field, or None."""
    value = _field(data, *names)
    return value if isinstance(value, str) and value != "" else None


def _number_field(data: Mapping[str, Any], *names: str) -> float | None:
    """A numeric field as a float, or None."""
    value = _field(data, *names)
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _version_at_least(version: str | None, wanted: tuple[int, ...]) -> bool:
    """True when `version` (for example `30.2.0`) is at least `wanted`."""
    if version is None:
        return False
    parts: list[int] = []
    for piece in version.split("."):
        digits = "".join(char for char in piece if char.isdigit())
        if digits == "":
            break
        parts.append(int(digits))
    return tuple(parts) >= wanted
