"""Serve hub tools and persona prompts over authenticated Streamable HTTP."""

from __future__ import annotations

import asyncio
import json
from base64 import b64encode
from collections.abc import Sequence
from contextvars import ContextVar
from typing import Any

from mcp import types
from mcp.server.lowlevel import Server
from mcp.shared.exceptions import MCPError
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from aigod.contracts.errors import HubError
from aigod.core.container import ServiceContainer
from aigod.gods.registry import GodIdentity
from aigod.mcp_server.pipeline import ToolPipeline
from aigod.tools import ToolRegistry

current_identity: ContextVar[GodIdentity] = ContextVar("mcp_god_identity")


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
        except HubError as exc:
            return _tool_response(
                {"error": {"code": exc.code, "message": exc.message, "detail": exc.detail}},
                is_error=True,
            )
        return _tool_response(result.data, images=result.images)

    def prompt_packs() -> Any:
        if container.contains("prompt_packs"):
            return container.get("prompt_packs")
        return None

    async def list_prompts(_ctx, _params: types.PaginatedRequestParams) -> types.ListPromptsResult:
        packs = prompt_packs()
        # The port lists pack metadata for the caller and binds the balance for render().
        available = packs.list_for(current_identity.get()) if packs is not None else ()
        return types.ListPromptsResult(
            prompts=[types.Prompt(name=pack.id, title=pack.title) for pack in available],
            ttl_ms=0,
        )

    async def get_prompt(_ctx, params: types.GetPromptRequestParams) -> types.GetPromptResult:
        identity = current_identity.get()
        packs = prompt_packs()
        if packs is None or not any(pack.id == params.name for pack in packs.list_for(identity)):
            raise MCPError(code=types.INVALID_PARAMS, message="unknown prompt")
        if params.arguments:
            raise MCPError(code=types.INVALID_PARAMS, message="prompt takes no arguments")
        text = packs.render(params.name, identity)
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
    text = types.TextContent(
        type="text", text=json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    )
    image_blocks = [
        types.ImageContent(
            type="image",
            data=b64encode(image).decode("ascii"),
            mime_type="image/jpeg" if image.startswith(b"\xff\xd8") else "image/png",
        )
        for image in images
    ]
    return types.CallToolResult(
        content=[text, *image_blocks], structured_content=data, is_error=is_error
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
        await self._ready.wait()
        if not self._running:
            await JSONResponse({"error": "MCP transport unavailable"}, status_code=503)(
                scope, receive, send
            )
            return
        await self._app(scope, receive, send)
