"""OpenAI Images backend (import-guarded behind the `images` extra)."""

from __future__ import annotations

import asyncio
import base64
import binascii
import os
from collections.abc import Mapping
from typing import Any

import httpx

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.studio.images._common import (
    ensure_png_bytes,
    validate_dimensions,
    validate_prompt,
)

DEFAULT_OPENAI_IMAGE_MODEL = "gpt-image-1"


def _status_code(exc: BaseException) -> int | None:
    """Return the HTTP status on an SDK or httpx exception, when it carries one."""
    for attr in ("status_code", "status", "http_status"):
        value = getattr(exc, attr, None)
        if isinstance(value, int) and not isinstance(value, bool):
            return value
    response = getattr(exc, "response", None)
    code = getattr(response, "status_code", None)
    if isinstance(code, int) and not isinstance(code, bool):
        return code
    return None


def image_call_error(exc: BaseException, *, action: str) -> HubError:
    """Map a backend failure to a `HubError` that leaks neither the API key nor the URL.

    Only the exception class name and HTTP status are reported: SDK messages and the
    signed download URL can carry credentials.
    """
    status = _status_code(exc)
    code = HubErrorCode.RATE_LIMITED if status == 429 else HubErrorCode.INTERNAL
    reason = f"status {status}" if status is not None else type(exc).__name__
    return HubError(code, f"openai images {action} failed ({reason})")


class OpenAIImages:
    """`ImageBackend` backed by the OpenAI Images API (`openai` optional extra)."""

    backend_name = "openai_images"
    supports_seed = False

    def __init__(
        self,
        *,
        model: str | None = None,
        api_key: str | None = None,
        api_key_env: str = "OPENAI_API_KEY",
        base_url: str | None = None,
        timeout_s: float = 120.0,
        environ: Mapping[str, str] | None = None,
    ) -> None:
        chosen_model = DEFAULT_OPENAI_IMAGE_MODEL if model is None else model.strip()
        if not chosen_model:
            raise HubError(HubErrorCode.BAD_ARGS, "openai_images model must not be empty")
        if not isinstance(api_key_env, str) or api_key_env.strip() == "":
            raise HubError(HubErrorCode.BAD_ARGS, "api_key_env must not be empty")
        self.model = chosen_model
        self.model_name = chosen_model
        self._api_key = api_key.strip() if isinstance(api_key, str) and api_key.strip() else None
        self._api_key_env = api_key_env.strip()
        self._base_url = base_url
        self._timeout_s = timeout_s
        self._environ = environ

    def __repr__(self) -> str:
        return f"OpenAIImages(model={self.model!r}, api_key_env={self._api_key_env!r})"

    def __str__(self) -> str:
        return repr(self)

    def _resolve_api_key(self) -> str:
        if self._api_key is not None:
            return self._api_key
        env = os.environ if self._environ is None else self._environ
        value = env.get(self._api_key_env, "").strip()
        if not value:
            raise HubError(
                HubErrorCode.UNAUTHORIZED,
                f"{self._api_key_env} is not set",
            )
        return value

    def _build_client(self, api_key: str) -> Any:
        try:
            from openai import AsyncOpenAI
        except ImportError as exc:
            raise HubError(
                HubErrorCode.INTERNAL,
                "openai images extra is not installed; install with `uv sync --extra images`",
            ) from exc
        kwargs: dict[str, Any] = {
            "api_key": api_key,
            "timeout": self._timeout_s,
        }
        if self._base_url is not None:
            kwargs["base_url"] = self._base_url
        return AsyncOpenAI(**kwargs)

    async def generate(
        self,
        prompt: str,
        width: int,
        height: int,
        seed: int | None = None,
    ) -> bytes:
        """Generate a PNG portrait using the OpenAI Images API."""
        del seed
        clean_prompt = validate_prompt(prompt)
        w, h = validate_dimensions(width, height)
        api_key = self._resolve_api_key()
        client = self._build_client(api_key)

        request_kwargs: dict[str, Any] = {
            "model": self.model,
            "prompt": clean_prompt,
            "size": f"{w}x{h}",
            "n": 1,
        }
        if self.model.startswith("gpt-image-"):
            request_kwargs["background"] = "transparent"
            request_kwargs["output_format"] = "png"
        else:
            request_kwargs["response_format"] = "b64_json"

        try:
            response = await client.images.generate(**request_kwargs)
        except HubError:
            raise
        except Exception as exc:
            raise image_call_error(exc, action="request") from exc
        finally:
            close = getattr(client, "close", None)
            if callable(close):
                result = close()
                if asyncio.iscoroutine(result):
                    await result

        data = getattr(response, "data", None) or []
        if not data:
            raise HubError(HubErrorCode.INTERNAL, "openai images returned no image data")
        item = data[0]
        b64_payload = getattr(item, "b64_json", None)
        if isinstance(b64_payload, str) and b64_payload:
            try:
                raw = base64.b64decode(b64_payload)
            except (ValueError, binascii.Error) as exc:
                raise HubError(
                    HubErrorCode.INTERNAL,
                    f"invalid base64 image payload: {exc}",
                ) from exc
            return await asyncio.to_thread(ensure_png_bytes, raw)

        url = getattr(item, "url", None)
        if isinstance(url, str) and url:
            return await self._download(url)

        raise HubError(
            HubErrorCode.INTERNAL,
            "openai images response contained neither b64_json nor url",
        )

    async def _download(self, url: str) -> bytes:
        """Fetch a generated image from `url`, reporting failures without the URL."""
        try:
            async with httpx.AsyncClient(timeout=self._timeout_s, trust_env=False) as http:
                response = await http.get(url)
                response.raise_for_status()
        except httpx.HTTPError as exc:
            raise image_call_error(exc, action="url download") from exc
        return await asyncio.to_thread(ensure_png_bytes, response.content)
