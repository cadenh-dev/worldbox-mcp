"""The real obs-websocket v5 transport, over `obsws-python` (extra `obs`).

Only this module imports the extra, and it does so inside `connect()`, so the
hub and the test suite run without it. `OBS_PASSWORD` (the variable named by
`[obs] password_env`) is read here and never logged, never stored in a file
and never put in an exception message: `_scrub` removes it from any text that
comes back from the library.

The adapter targets `obsws-python` 1.8 (`ReqClient.send`, `EventClient`). That
library has exposed event registration two ways over its versions, a
`callback.register` helper and an `on_<snake_case_event>` attribute on the
client, so both are wired when present. Everything else in this package is
covered by tests against `FakeObs`; this file is the one part that needs a
real OBS to confirm.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable, Mapping
from typing import Any
from urllib.parse import urlparse

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.studio.obs.transport import ObsConnectionError, ObsRequestError

logger = logging.getLogger(__name__)

# obsws-python logs its connection parameters, including the password.
# Report SDK failures through this adapter's scrubbed errors instead.
sdk_logger = logging.getLogger("obsws_python")
sdk_logger.setLevel(logging.CRITICAL + 1)
sdk_logger.addHandler(logging.NullHandler())
sdk_logger.propagate = False

DEFAULT_PORT = 4455
REDACTED = "***"


def parse_ws_url(url: str) -> tuple[str, int]:
    """`(host, port)` of an `[obs] url` such as `ws://127.0.0.1:4455`.

    The port defaults to `DEFAULT_PORT`. obs-websocket normally runs without
    TLS on the same machine; `wss://` is accepted and connected without TLS,
    with a warning, because `obsws-python` does not speak TLS.
    """
    parsed = urlparse(url)
    if parsed.scheme not in {"ws", "wss"}:
        raise HubError(
            HubErrorCode.BAD_ARGS,
            f"[obs] url must start with ws:// or wss://: {url}",
        )
    host = parsed.hostname
    if not host:
        raise HubError(HubErrorCode.BAD_ARGS, f"[obs] url has no host: {url}")
    if parsed.scheme == "wss":
        logger.warning("[obs] url is wss; obs-websocket is connected without TLS")
    return host, parsed.port or DEFAULT_PORT


def read_password(env_name: str) -> str:
    """The OBS password from `env_name`. The value is never logged."""
    value = os.environ.get(env_name, "")
    if value == "":
        logger.info("OBS password variable %s is empty; connecting without a password", env_name)
    return value


def _scrub(text: str, password: str) -> str:
    """`text` with the password replaced by `REDACTED`."""
    if password and password in text:
        return text.replace(password, REDACTED)
    return text


class ObsWebsocketClient:
    """`ObsTransport` over `obsws-python`. One request client, one event client.

    Both clients connect in `connect()`, which is blocking and runs in a
    worker thread. Events arrive on the library's socket thread and reach the
    registered handler unchanged.
    """

    def __init__(self, url: str, *, password_env: str, timeout_s: float = 3.0) -> None:
        self._url = url
        self._password_env = password_env
        self._timeout_s = timeout_s
        self._requests: Any = None
        self._events: Any = None
        self._handler: Callable[[str, dict[str, Any]], None] | None = None
        self._password = ""

    def on_event(self, handler: Callable[[str, dict[str, Any]], None]) -> None:
        """Keep `handler`; it receives `(event_name, event_data)`."""
        self._handler = handler

    def connect(self) -> None:
        """Connect both clients. Raises `ObsConnectionError` with a clean message."""
        self.close()
        try:
            import obsws_python as obs
        except ImportError:
            raise ObsConnectionError(
                "the obs extra is not installed; run `uv sync --extra obs`"
            ) from None
        host, port = parse_ws_url(self._url)
        self._password = read_password(self._password_env)
        try:
            self._requests = obs.ReqClient(
                host=host, port=port, password=self._password, timeout=self._timeout_s
            )
            self._events = obs.EventClient(
                host=host, port=port, password=self._password, timeout=self._timeout_s
            )
            self._attach_events(self._events)
        except Exception as exc:
            message = _scrub(
                f"cannot connect to OBS at {self._url}: {type(exc).__name__}: {exc}",
                self._password,
            )
            self.close()
            # The library may echo the password, so the original exception is
            # not chained: its message would land in a traceback.
            raise ObsConnectionError(message) from None

    def _attach_events(self, events: Any) -> None:
        """Wire the record-state event on either obsws-python registration style."""

        def on_record_state_changed(data: Any) -> None:
            self._emit("RecordStateChanged", data)

        register = getattr(getattr(events, "callback", None), "register", None)
        if callable(register):
            register(on_record_state_changed)
        events.on_record_state_changed = on_record_state_changed

    def _emit(self, event_name: str, data: Any) -> None:
        """Pass one event to the handler; a bad handler must not kill the socket."""
        handler = self._handler
        if handler is None:
            return
        try:
            handler(event_name, _as_dict(data))
        except Exception as exc:
            logger.error(
                "OBS event handler failed for %s: %s",
                event_name,
                _scrub(str(exc), self._password),
            )

    def request(
        self, request_type: str, request_data: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Send one request and return its `responseData`."""
        if self._requests is None:
            raise ObsConnectionError("OBS transport is not connected")
        try:
            response = self._requests.send(request_type, request_data)
        except Exception as exc:
            code = getattr(exc, "code", None)
            message = _scrub(f"{type(exc).__name__}: {exc}", self._password)
            if not isinstance(code, int) or isinstance(code, bool):
                raise ObsConnectionError(message) from None
            raise ObsRequestError(request_type, code, message) from None
        return _response_dict(response)

    def close(self) -> None:
        """Disconnect both clients and forget the password."""
        for client in (self._events, self._requests):
            if client is None:
                continue
            try:
                client.disconnect()
            except Exception:
                logger.debug("OBS client did not disconnect cleanly")
        self._events = None
        self._requests = None
        self._password = ""


def _as_dict(data: Any) -> dict[str, Any]:
    """An event payload as a plain dict, whatever the library hands over."""
    if data is None:
        return {}
    if isinstance(data, Mapping):
        return dict(data)
    if hasattr(data, "__dict__"):
        return dict(vars(data))
    return {}


def _response_dict(response: Any) -> dict[str, Any]:
    """A request response as a plain dict.

    `obsws-python` returns the raw payload dict for `send()` and a response
    object for the generated helpers; both are accepted here.
    """
    if response is None:
        return {}
    if isinstance(response, Mapping):
        return dict(response)
    data = getattr(response, "response_data", None)
    if isinstance(data, Mapping):
        return dict(data)
    if hasattr(response, "__dict__"):
        return dict(vars(response))
    return {}
