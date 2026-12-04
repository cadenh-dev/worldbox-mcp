"""OBS control for one episode: recording, the clock, scenes, chapters, recovery.

`ObsController` implements `ObsPort` (CONTRACTS.md section 7) on top of any
`ObsTransport`; the real one talks obs-websocket v5 through `obsws-python`.

The recording clock is driven by OBS, not by the request. `start_record()`
asks OBS to start and then waits for the `RecordStateChanged` "started" event;
that event starts the clock. For a recording that OBS started by hand or
that survived a hub restart, the clock uses the saved start time if there
is one. Otherwise it uses the time the hub first sees the recording.

Restart rule (E5 p02, "From p01"). A hub that starts again and finds
`recording.started_wall` in `episode.json` with no `recording.file` knows a
recording was started and never stopped. `recover()` asks OBS:

* OBS is still recording: the clock is rebuilt from `recording.started_wall`,
  so `rec_time()` continues where the old process left it.
* OBS is not recording: the recording is marked interrupted with
  `episode.json state["recording_interrupted"] = true`, and the clock stays off.

`recording.file` comes from the stop response or stopped event.
`stop_record()` also rebuilds the clock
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
# CreateRecordChapter reports 700 when the output does not support chapters.
CHAPTER_UNSUPPORTED_CODES = {204, 700}
SET_SCENE = "SetCurrentProgramScene"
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
        self._connection_lock = asyncio.Lock()
        self._connected = False
        self._started: asyncio.Future[None] | None = None
        self._stopped: asyncio.Future[dict[str, Any]] | None = None
        self._start_failure: HubError | None = None
        self._last_output_path: str | None = None
        self._external_stop: asyncio.Task[None] | None = None

    async def connect(self) -> None:
        """Connect to OBS and start delivering events. Safe to call twice."""
        async with self._connection_lock:
            try:
                await self._connect()
            except ObsConnectionError as exc:
                raise HubError(HubErrorCode.INTERNAL, f"cannot reach OBS: {exc}") from None

    async def _connect(self) -> None:
        if self._connected:
            return
        self._loop = asyncio.get_running_loop()
        self._transport.on_event(self._on_event)
        try:
            await asyncio.to_thread(self._transport.connect)
        except ObsConnectionError:
            await self._disconnect()
            raise
        self._connected = True

    async def close(self) -> None:
        """Disconnect. Events that are still in flight are ignored."""
        async with self._connection_lock:
            await self._disconnect()
        if self._external_stop is not None:
            await self._external_stop

    async def _disconnect(self) -> None:
        self._connected = False
        if self._loop is None:
            return
        self._loop = None
        try:
            await asyncio.to_thread(self._transport.close)
        except ObsConnectionError as exc:
            logger.warning("OBS did not close cleanly: %s", exc)

    async def start_record(self) -> None:
        """Ask OBS to record; the clock starts when OBS reports it started."""
        if self._external_stop is not None:
            await self._external_stop
        recording = self._episode.record.recording
        if recording.file is not None:
            raise HubError(HubErrorCode.BAD_ARGS, "recording already finished for this episode")
        status = await self.record_status()
        if status["recording"]:
            self._start_clock(at=recording.started_wall)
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
        self._arm_clock_from_episode()
        stopped = self._fresh_future()
        self._stopped = stopped
        try:
            response = await self._request("StopRecord")
            output = _text_field(response, "outputPath", "output_path")
            if output is None:
                output = self._last_output_path
            if output is None:
                output = await self._await_stopped_path(stopped)
            end = self._stop_clock()
            return await self._complete_recording(output, end)
        finally:
            self._stopped = None

    async def set_scene(self, name: str) -> None:
        """Switch the program scene. `name` is a preset name or a scene name."""
        scene = resolve_scene(self._scenes, name)
        await self._request(SET_SCENE, {"sceneName": scene})

    async def current_scene(self) -> str | None:
        """The name of the scene OBS is showing, or None if it does not say."""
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

        An unsupported request or format turns chapters off for the episode.
        """
        await self.connect()
        if not await self.supports_chapters():
            return False
        request_data = {"chapterName": name[:CHAPTER_NAME_MAX]} if name else {}
        try:
            await self._send(CREATE_CHAPTER, request_data)
        except ObsRequestError as exc:
            if exc.code in CHAPTER_UNSUPPORTED_CODES:
                self._chapters = False
                logger.info("OBS chapters off for this episode: %s", exc)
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
            code = HubErrorCode.INTERNAL
            if request_type == SET_SCENE and exc.code == 600:
                code = HubErrorCode.NOT_FOUND
            raise HubError(code, str(exc)) from None

    async def _send(
        self, request_type: str, request_data: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Serialize requests and discard both clients on a socket failure."""
        async with self._connection_lock:
            await self._connect()
            try:
                return await asyncio.to_thread(self._transport.request, request_type, request_data)
            except ObsConnectionError:
                await self._disconnect()
                raise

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
        if self._loop is None:
            return
        state = _field(data, "outputState", "output_state")
        if state == RECORD_STARTED:
            self._on_started(data)
        elif state == RECORD_STOPPED:
            self._on_stopped(data)

    def _on_started(self, data: dict[str, Any]) -> None:
        """OBS is recording: start the clock, then release `start_record`."""
        recording = self._episode.record.recording
        if recording.file is not None or self._external_stop is not None:
            return
        output = _text_field(data, "outputPath", "output_path")
        if output is not None:
            self._last_output_path = output
        try:
            at = recording.started_wall if self._started is None else None
            self._start_clock(at=at)
        except HubError as exc:
            if self._started is None:
                logger.warning("could not start the recording clock: %s", exc)
            else:
                self._start_failure = exc
        self._resolve(self._started, None)

    def _on_stopped(self, data: dict[str, Any]) -> None:
        """Pass the path to a pending stop or finish an external stop."""
        output = _text_field(data, "outputPath", "output_path")
        if output is not None:
            self._last_output_path = output
        if self._stopped is not None:
            self._resolve(self._stopped, data)
            return
        recording = self._episode.record.recording
        if recording.started_wall is None or recording.file is not None:
            return
        if self._external_stop is not None:
            return
        self._arm_clock_from_episode()
        end = self._stop_clock()
        self._external_stop = asyncio.create_task(self._finish_external_stop(output, end))

    async def _finish_external_stop(self, output: str | None, end: float | None) -> None:
        try:
            await self._complete_recording(output, end)
        except HubError as exc:
            logger.warning("could not finish the OBS recording: %s", exc)
        finally:
            self._external_stop = None

    async def _complete_recording(self, output: str | None, end: float | None) -> Path:
        try:
            if output is None:
                raise HubError(HubErrorCode.INTERNAL, "OBS did not report the recording file path")
            path = Path(output)
            await asyncio.to_thread(self._store_file, path)
            return path
        finally:
            if end is not None:
                await self._finish_cue_log(end)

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
        recording = self._episode.record.recording
        previous = recording.file
        recording.file = str(path)
        try:
            self._episode.save()
        except OSError as exc:
            recording.file = previous
            raise HubError(
                HubErrorCode.INTERNAL, f"could not save the recording path in episode.json: {exc}"
            ) from exc

    def _mark_interrupted(self) -> None:
        """Record that a started recording never stopped."""
        self._episode.record.state["recording_interrupted"] = True
        self._episode.save()

    def _arm_clock_from_episode(self) -> None:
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
