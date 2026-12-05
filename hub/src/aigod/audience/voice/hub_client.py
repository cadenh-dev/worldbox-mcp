"""HTTP client for the hub's `/api/human/*` endpoints."""

from __future__ import annotations

from typing import Any

import httpx


class HumanApiError(Exception):
    """Structured error returned by `/api/human/*` or the HTTP transport."""

    def __init__(self, code: str, message: str, *, status: int | None = None) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.status = status


class HumanApi:
    """Async client for `GET /api/human/tools` and `POST /api/human/act`."""

    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout_s: float = 30.0,
    ) -> None:
        cleaned_token = token.strip()
        if not cleaned_token:
            raise HumanApiError("UNAUTHORIZED", "AIGOD_DASHBOARD_TOKEN is empty")
        self.base_url = base_url.rstrip("/")
        self._token = cleaned_token
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            headers={"Authorization": f"Bearer {self._token}"},
            transport=transport,
            timeout=timeout_s,
        )

    def __repr__(self) -> str:
        return f"HumanApi(base_url={self.base_url!r})"

    async def __aenter__(self) -> HumanApi:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        """Close the underlying HTTP client."""
        await self._client.aclose()

    async def tools(self, group: str | None = None) -> list[dict[str, Any]]:
        """Fetch tools the human identity may call."""
        params = {"group": group} if group else None
        payload = await self._request("GET", "/api/human/tools", params=params)
        items = payload.get("tools")
        if not isinstance(items, list):
            raise HumanApiError("INTERNAL", "hub returned an invalid tools payload")
        return items

    async def act(self, tool: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        """Run one tool through `POST /api/human/act`."""
        return await self._request(
            "POST",
            "/api/human/act",
            json={"tool": tool, "args": {} if args is None else args},
        )

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str] | None = None,
        json: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        try:
            response = await self._client.request(method, path, params=params, json=json)
        except httpx.HTTPError as exc:
            msg = f"hub request failed: {type(exc).__name__}"
            raise HumanApiError("BRIDGE_UNAVAILABLE", msg) from None

        if response.is_success:
            try:
                data = response.json()
            except ValueError as exc:
                raise HumanApiError("INTERNAL", "hub returned non-JSON response") from exc
            if not isinstance(data, dict):
                raise HumanApiError("INTERNAL", "hub returned unexpected JSON shape")
            return data

        raise _parse_error_response(response)


def _parse_error_response(response: httpx.Response) -> HumanApiError:
    try:
        body = response.json()
    except ValueError:
        body = None
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict):
            code = str(err.get("code") or f"HTTP_{response.status_code}")
            message = str(err.get("message") or response.reason_phrase or "request failed")
            return HumanApiError(code, message, status=response.status_code)
    detail = response.text.strip()[:200] or response.reason_phrase or "request failed"
    return HumanApiError(f"HTTP_{response.status_code}", detail, status=response.status_code)
