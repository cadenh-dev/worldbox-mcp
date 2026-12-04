"""The obs-websocket seam: one transport protocol and its errors.

`ObsController` talks to OBS only through `ObsTransport`. The real transport
(`aigod.studio.obs.client`) wraps `obsws-python`; `hub/tests/fakes/fake_obs.py`
implements the same seam in memory, so the controller tests need neither the
`obs` extra nor a running OBS.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol, runtime_checkable


class ObsError(Exception):
    """Base of the transport failures. Messages never contain the password."""


class ObsConnectionError(ObsError):
    """OBS is unreachable, rejected the password, or the `obs` extra is missing."""


class ObsRequestError(ObsError):
    """OBS answered a request with an error status.

    `code` is the obs-websocket `requestStatus.code`, or None when the client
    did not report one. `comment` is the text OBS sent back.
    """

    def __init__(self, request_type: str, code: int | None, comment: str) -> None:
        self.request_type = request_type
        self.code = code
        self.comment = comment
        status = f" ({code})" if code is not None else ""
        super().__init__(f"OBS rejected {request_type}{status}: {comment}")


@runtime_checkable
class ObsTransport(Protocol):
    """A connectable obs-websocket v5 endpoint.

    `request` blocks, so callers run it in a worker thread; it returns the
    request's `responseData` as a dict. `on_event` may be called before
    `connect` (the transport keeps the handler), and it delivers events on an
    unknown thread, so a handler must not touch the hub's event loop directly.
    """

    def connect(self) -> None: ...

    def request(
        self, request_type: str, request_data: dict[str, Any] | None = None
    ) -> dict[str, Any]: ...

    def on_event(self, handler: Callable[[str, dict[str, Any]], None]) -> None: ...

    def close(self) -> None: ...
