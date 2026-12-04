"""Serve hub tools and persona prompts over authenticated Streamable HTTP.

The MCP SDK enables DNS-rebinding protection for localhost, 127.0.0.1 and ::1.
With 0.0.0.0 or another non-loopback bind, the SDK leaves Host and Origin
validation to the deployment. A reverse proxy can enforce those checks.
"""

from __future__ import annotations

import asyncio
import json
from base64 import b64encode
from collections.abc import Sequence
from contextvars import ContextVar
from typing import Any, Protocol, TypedDict

from mcp import types
from mcp.server.lowlevel import Server
from mcp.shared.exceptions import MCPError
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.container import ServiceContainer
from aigod.gods.registry import GodIdentity
from aigod.mcp_server.pipeline import ToolPipeline
from aigod.tools import ToolRegistry

current_identity: ContextVar[GodIdentity] = ContextVar("mcp_god_identity")
READINESS_TIMEOUT_S = 10


class PromptPack(TypedDict):
    id: str
    title: str
    description: str


class PromptPacks(Protocol):
    def list_for(self, identity: GodIdentity) -> list[PromptPack]: ...

    def render(self, pack_id: str, identity: GodIdentity, balance: int | None) -> str: ...


class BearerAuthMiddleware:
    def __init__(self, app: ASGIApp, container: ServiceContainer) -> None:
        self._app = app
        self._container = container

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        headers = Headers(scope=scope).getlist("authorization")
        parts = headers[0].split() if len(headers) == 1 else []
        identity = None
        if len(parts) == 2 and parts[0].lower() == "bearer":
            identity = self._container.get("god_registry").by_token(parts[1])
        if identity is None:
            response = JSONResponse(
                {
                    "error": {
                        "code": "UNAUTHORIZED",
                        "message": "valid bearer required",
                        "detail": {},
                    }
                },
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
            await response(scope, receive, send)
            return

        token = current_identity.set(identity)
        try:
            await self._app(scope, receive, send)
        finally:
            current_identity.reset(token)


def create_server(container: ServiceContainer, pipeline: ToolPipeline) -> Server:
    registry: ToolRegistry = container.get("tool_registry")

    async def list_tools(_ctx, _params: types.PaginatedRequestParams) -> types.ListToolsResult:
        return types.ListToolsResult(
            tools=[
                types.Tool(
                    name=spec.name,
                    description=spec.description,
                    input_schema=spec.input_schema(),
                    annotations=types.ToolAnnotations(read_only_hint=not spec.acting),
                )
                for spec in registry.list_for(current_identity.get())
            ],
            ttl_ms=0,
        )

    async def call_tool(_ctx, params: types.CallToolRequestParams) -> types.CallToolResult:
        try:
            result = await pipeline.call(
                current_identity.get(), params.name, params.arguments or {}, via="mcp"
            )
            return _tool_response(result.data, images=result.images)
        except HubError as exc:
            return _tool_response(
                {"error": {"code": exc.code, "message": exc.message, "detail": exc.detail}},
                is_error=True,
            )

    def prompt_packs() -> PromptPacks | None:
        if container.contains("prompt_packs"):
            return container.get("prompt_packs")
        return None

    async def list_prompts(_ctx, _params: types.PaginatedRequestParams) -> types.ListPromptsResult:
        packs = prompt_packs()
        available = packs.list_for(current_identity.get()) if packs is not None else ()
        return types.ListPromptsResult(
            prompts=[
                types.Prompt(name=pack["id"], title=pack["title"], description=pack["description"])
                for pack in available
            ],
            ttl_ms=0,
        )

    async def get_prompt(_ctx, params: types.GetPromptRequestParams) -> types.GetPromptResult:
        identity = current_identity.get()
        packs = prompt_packs()
        if packs is None or not any(pack["id"] == params.name for pack in packs.list_for(identity)):
            raise MCPError(code=types.INVALID_PARAMS, message="unknown prompt")
        if params.arguments:
            raise MCPError(code=types.INVALID_PARAMS, message="prompt takes no arguments")
        balance = None
        if container.contains("mana_ledger"):
            balance = await container.get("mana_ledger").balance(identity.god_id)
        text = packs.render(params.name, identity, balance)
        return types.GetPromptResult(
            messages=[
                types.PromptMessage(role="user", content=types.TextContent(type="text", text=text))
            ]
        )

    return Server(
        "AI God",
        on_list_tools=list_tools,
        on_call_tool=call_tool,
        on_list_prompts=list_prompts,
        on_get_prompt=get_prompt,
    )


def _tool_response(
    data: dict[str, Any], *, images: Sequence[bytes] = (), is_error: bool = False
) -> types.CallToolResult:
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str)
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=payload), *map(_image_content, images)],
        structured_content=json.loads(payload) if is_error else data,
        is_error=is_error,
    )


def _image_content(image: bytes) -> types.ImageContent:
    if image.startswith(b"\x89PNG\r\n\x1a\n"):
        mime_type = "image/png"
    elif image.startswith(b"\xff\xd8\xff"):
        mime_type = "image/jpeg"
    else:
        raise HubError(HubErrorCode.INTERNAL, "tool returned an unsupported image format")
    return types.ImageContent(
        type="image", data=b64encode(image).decode("ascii"), mime_type=mime_type
    )


class StreamableHttp:
    def __init__(self, server: Server, host: str) -> None:
        self._app = server.streamable_http_app(
            streamable_http_path="/mcp",
            stateless_http=True,
            json_response=True,
            host=host,
        )
        self._manager = server.session_manager
        self._ready = asyncio.Event()
        self._running = False

    async def run(self) -> None:
        """Run with the hub lifespan through ServiceContainer.add_task()."""
        try:
            async with self._manager.run():
                self._running = True
                self._ready.set()
                await asyncio.Future()
        finally:
            self._running = False
            self._ready.set()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            async with asyncio.timeout(READINESS_TIMEOUT_S):
                await self._ready.wait()
        except TimeoutError:
            pass
        if self._running:
            await self._app(scope, receive, send)
        else:
            await JSONResponse({"error": "MCP transport unavailable"}, status_code=503)(
                scope, receive, send
            )
