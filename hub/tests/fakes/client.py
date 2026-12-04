"""`FakeBridgeClient`: a BridgePort over the fake ASGI app, no sockets.

Error mapping matches the real client h01 builds (`aigod.bridge.client`):
`GAME_REJECTED` stays; `UNKNOWN_ASSET`, `BAD_ARGS` and `OUT_OF_BOUNDS` become
`BAD_ARGS`; every other bridge code becomes `INTERNAL`. The upstream code and
`did_you_mean` travel in `error.detail`. This module stays self-contained: it
imports neither `aigod.bridge` nor `aigod.core`.
"""

from __future__ import annotations

import json
from typing import Any

import httpx

from aigod.contracts.errors import HubError, HubErrorCode

# Bridge codes that keep or take a hub code. Everything else becomes INTERNAL.
KEPT_CODES = frozenset({"GAME_REJECTED"})
BAD_ARGS_CODES = frozenset({"BAD_ARGS", "UNKNOWN_ASSET", "OUT_OF_BOUNDS"})


def hub_error_code(bridge_code: str) -> HubErrorCode:
    """Map one upstream bridge error code to a hub error code."""
    if bridge_code in KEPT_CODES:
        return HubErrorCode.GAME_REJECTED
    if bridge_code in BAD_ARGS_CODES:
        return HubErrorCode.BAD_ARGS
    return HubErrorCode.INTERNAL


def hub_error_from_envelope(error: dict[str, Any]) -> HubError:
    """Build the `HubError` for one upstream `error` object."""
    bridge_code = str(error.get("code") or "INTERNAL")
    message = str(error.get("message") or "bridge error")
    detail: dict[str, Any] = {"bridge_code": bridge_code}
    for key in ("command", "args", "did_you_mean", "exception"):
        if error.get(key) is not None:
            detail[key] = error[key]
    return HubError(hub_error_code(bridge_code), message, detail)


class FakeBridgeClient:
    """An in-process BridgePort for tests.

    `app` is the ASGI app from `fakes.fake_bridge.make_app`. Assign `token` to
    change the credential the next request sends; an auth test does that after
    construction. Pass `client` to share one httpx client between several
    bridges.
    """

    def __init__(
        self,
        app: Any,
        token: str = "test-token",
        *,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://fake-bridge",
        )
        self.token = token

    @property
    def token(self) -> str:
        """The credential sent as `Authorization: Bearer <token>`."""
        return self._token

    @token.setter
    def token(self, value: str) -> None:
        self._token = value
        self._client.headers["Authorization"] = f"Bearer {value}"

    async def __aenter__(self) -> FakeBridgeClient:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        """Close the httpx client when this object created it."""
        if self._owns_client:
            await self._client.aclose()

    async def call(self, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        """Run one bridge command and return its `result` object."""
        payload = {"name": name, "args": args or {}}
        body = await self._request_json("POST", "/cmd", payload)
        if body.get("ok") is True:
            result = body.get("result")
            return result if isinstance(result, dict) else {"value": result}
        raise hub_error_from_envelope(_error_object(body))

    async def health(self) -> dict[str, Any]:
        """`GET /health`. Returns the nested `result`, as the upstream client does.

        The body is `{"ok": true, "result": {ok, mod_version, ..., tick}, "tick": n}`
        (`HealthCommand` wrapped in `SuccessEnvelope`), so the useful fields — the
        versions and the inner `ok` — live one level down.
        """
        body = await self._request_json("GET", "/health")
        if body.get("ok") is True:
            result = body.get("result")
            return result if isinstance(result, dict) else {}
        raise hub_error_from_envelope(_error_object(body))

    async def capabilities(self) -> dict[str, Any]:
        """`GET /capabilities`, as upstream returns it (no `ok` wrapper)."""
        return await self._request_json("GET", "/capabilities")

    async def _request_json(
        self, method: str, path: str, payload: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        try:
            response = await self._client.request(method, path, json=payload)
        except httpx.HTTPError as error:
            raise HubError(
                HubErrorCode.BRIDGE_UNAVAILABLE,
                f"bridge unreachable at {path}: {error}",
                {"path": path},
            ) from error
        try:
            body = response.json()
        except (json.JSONDecodeError, ValueError) as error:
            raise HubError(
                HubErrorCode.INTERNAL,
                f"bridge returned non-JSON (status {response.status_code})",
                {"status": response.status_code, "body": response.text[:200]},
            ) from error
        if not isinstance(body, dict):
            raise HubError(
                HubErrorCode.INTERNAL,
                "bridge returned a non-object body",
                {"status": response.status_code},
            )
        return body


def _error_object(body: dict[str, Any]) -> dict[str, Any]:
    """The `error` object of a failed envelope, or a stand-in when it is missing."""
    error = body.get("error")
    if isinstance(error, dict):
        return error
    return {"code": "INTERNAL", "message": "bridge returned ok=false without an error object"}
