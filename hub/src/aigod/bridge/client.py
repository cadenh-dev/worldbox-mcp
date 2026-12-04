"""HTTP client for the WorldBox bridge."""

from __future__ import annotations

import asyncio
import configparser
import json
import os
from pathlib import Path
from typing import Any

import httpx

from aigod.contracts.config import HubConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.config import require_game_dir

# Three retries after a BUSY response. The test patches `asyncio.sleep`.
_BUSY_DELAYS_S = (0.2, 0.5, 1.0)
_ARG_CODES = frozenset({"UNKNOWN_ASSET", "BAD_ARGS", "OUT_OF_BOUNDS"})
_CALL_TIMEOUT_S = 35.0


class _Secret:
    """Token holder whose repr never includes the value."""

    def __init__(self, value: str) -> None:
        self._value = value

    def get(self) -> str:
        return self._value

    def __repr__(self) -> str:
        return "_Secret([redacted])"

    def __str__(self) -> str:
        return "_Secret([redacted])"


class HubBridgeClient:
    """`BridgePort` over the bridge HTTP API. The token is never logged or repr'd.

    The token is resolved on the first request and then cached. Startup does
    not need a token source. A 401 `UNAUTHORIZED` drops the cache and reads
    `WorldBoxBridge.cfg` once more.
    """

    def __init__(self, config: HubConfig) -> None:
        self._config = config
        self._base_url = config.bridge.url.rstrip("/")
        self._secret: _Secret | None = None
        self._http = httpx.AsyncClient(
            base_url=self._base_url,
            timeout=_CALL_TIMEOUT_S,
            trust_env=False,
        )

    def __repr__(self) -> str:
        return f"HubBridgeClient(url={self._base_url!r})"

    def __str__(self) -> str:
        return repr(self)

    async def __aenter__(self) -> HubBridgeClient:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        """Close the HTTP client."""
        await self._http.aclose()

    async def health(self) -> dict[str, Any]:
        """GET /health and return the inner result object."""
        payload = await self._request("GET", "/health")
        return _result(payload)

    async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """POST /cmd and return the result object."""
        payload = await self._request("POST", "/cmd", {"name": name, "args": args})
        return _result(payload)

    async def _ensure_token(self) -> None:
        if self._secret is not None:
            return
        token = _resolve_token(self._config)
        self._secret = _Secret(token)
        self._http.headers["Authorization"] = f"Bearer {token}"

    async def _request(
        self, method: str, path: str, body: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        refreshed = False
        response: httpx.Response | None = None
        attempt = 0
        while True:
            await self._ensure_token()
            try:
                response = await self._http.request(method, path, json=body)
            except httpx.RequestError as exc:
                raise _transport_error(exc) from None
            if _is_busy(response) and attempt < len(_BUSY_DELAYS_S):
                await asyncio.sleep(_BUSY_DELAYS_S[attempt])
                attempt += 1
                continue
            if _is_unauthorized(response) and not refreshed:
                refreshed = True
                self._secret = None
                continue
            break
        if response is None:
            raise HubError(HubErrorCode.BRIDGE_UNAVAILABLE, "the bridge is unavailable")
        return self._payload(response)

    def _payload(self, response: httpx.Response) -> dict[str, Any]:
        try:
            payload = response.json()
        except json.JSONDecodeError:
            raise HubError(
                HubErrorCode.INTERNAL,
                f"bridge returned HTTP {response.status_code} with a non-JSON body",
            ) from None
        if not isinstance(payload, dict):
            raise HubError(HubErrorCode.INTERNAL, "bridge returned a non-object body")
        failed = response.status_code >= 400 or payload.get("ok") is False
        if not failed:
            return payload
        error = payload.get("error")
        if not isinstance(error, dict):
            raise HubError(HubErrorCode.INTERNAL, f"bridge returned HTTP {response.status_code}")
        raise self._map_error(error)

    def _map_error(self, error: dict[str, Any]) -> HubError:
        code = error.get("code")
        bridge_code = code if isinstance(code, str) and code != "" else "UNKNOWN"
        message = error.get("message")
        if not isinstance(message, str) or message.strip() == "":
            message = "bridge request failed"
        if bridge_code == "GAME_REJECTED":
            hub_code = HubErrorCode.GAME_REJECTED
        elif bridge_code in _ARG_CODES:
            hub_code = HubErrorCode.BAD_ARGS
        else:
            hub_code = HubErrorCode.INTERNAL
        detail: dict[str, Any] = {"bridge_code": bridge_code}
        if error.get("did_you_mean") is not None:
            detail["did_you_mean"] = error["did_you_mean"]
        if bridge_code == "GAME_CRASH":
            command = error.get("command")
            if isinstance(command, str) and command != "":
                detail["command"] = command
            exception = error.get("exception")
            text = _exception_text(exception)
            if text is not None:
                detail["exception"] = text
        token = "" if self._secret is None else self._secret.get()
        return HubError(hub_code, _redact(message, token), _redact(detail, token))


def _result(payload: dict[str, Any]) -> dict[str, Any]:
    result = payload.get("result", {})
    if not isinstance(result, dict):
        raise HubError(HubErrorCode.INTERNAL, "bridge result was not an object")
    return result


def _exception_text(exception: object) -> str | None:
    if isinstance(exception, str) and exception != "":
        return exception
    if isinstance(exception, dict):
        message = exception.get("message")
        if isinstance(message, str) and message != "":
            return message
    return None


def _transport_error(exc: httpx.RequestError) -> HubError:
    if isinstance(exc, httpx.ConnectError):
        reason = "connect"
        message = "the bridge refused the connection"
    elif isinstance(exc, httpx.TimeoutException):
        reason = "timeout"
        message = "the bridge timed out; a read timeout may mean the command ran"
    else:
        reason = "protocol"
        message = "the bridge response could not be read"
    return HubError(
        HubErrorCode.BRIDGE_UNAVAILABLE,
        message,
        {"reason": reason, "bridge_code": "BRIDGE_UNAVAILABLE"},
    )


def _is_busy(response: httpx.Response) -> bool:
    if response.status_code != 503:
        return False
    try:
        payload = response.json()
    except json.JSONDecodeError:
        return False
    if not isinstance(payload, dict):
        return False
    error = payload.get("error")
    return isinstance(error, dict) and error.get("code") == "BUSY"


def _is_unauthorized(response: httpx.Response) -> bool:
    if response.status_code != 401:
        return False
    try:
        payload = response.json()
    except json.JSONDecodeError:
        return False
    if not isinstance(payload, dict):
        return False
    error = payload.get("error")
    return isinstance(error, dict) and error.get("code") == "UNAUTHORIZED"


def _resolve_token(config: HubConfig) -> str:
    current = os.environ.get(config.bridge.token_env, "").strip()
    if current:
        return current
    cfg_path = require_game_dir(config) / "BepInEx" / "config" / "WorldBoxBridge.cfg"
    if not cfg_path.is_file():
        raise HubError(
            HubErrorCode.NOT_FOUND,
            f"{config.bridge.token_env} is empty and WorldBoxBridge.cfg was not found",
        )
    return _read_token(cfg_path)


def _read_token(path: Path) -> str:
    # utf-8-sig strips a BOM. The file is INI-like key = value under [Bridge].
    text = path.read_text(encoding="utf-8-sig")
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read_string(text)
    except configparser.Error:
        raise HubError(HubErrorCode.NOT_FOUND, "WorldBoxBridge.cfg could not be read") from None
    section = next((name for name in parser.sections() if name.lower() == "bridge"), None)
    if section is None:
        raise HubError(HubErrorCode.NOT_FOUND, "WorldBoxBridge.cfg has no Bridge section")
    token = parser[section].get("token", "").strip()
    if token == "":
        raise HubError(HubErrorCode.NOT_FOUND, "WorldBoxBridge.cfg has no bridge token")
    return token


def _redact(value: Any, token: str) -> Any:
    if token == "":
        return value
    if isinstance(value, str):
        return value.replace(token, "[redacted]")
    if isinstance(value, list):
        return [_redact(item, token) for item in value]
    if isinstance(value, dict):
        return {key: _redact(item, token) for key, item in value.items()}
    return value
