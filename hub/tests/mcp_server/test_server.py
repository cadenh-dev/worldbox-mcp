"""MCP protocol behavior over ASGI and a real loopback connection."""

import asyncio
import json
import socket
from base64 import b64decode
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

import httpx
import httpx2
import pytest
import uvicorn
from conftest import GOD_TOKEN, OBSERVER_TOKEN
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import MCPError

from aigod.contracts.common import ContractModel
from aigod.mcp_server.server import current_identity
from aigod.tools import ToolResult, ToolSpec

PNG = b"\x89PNG\r\n\x1a\n"
JPEG = b"\xff\xd8\xff\xd9"


class ActionArgs(ContractModel):
    x: int


async def act(ctx, args):
    world = await ctx.bridge.call("aigod_world_time", {})
    return ToolResult({"x": args.x, "year": world["year"]}, [PNG, JPEG])


@pytest.fixture
def app_with_action(hub_app):
    hub_app.container.get("tool_registry").add(
        ToolSpec("test_action", "act", "Test action.", ActionArgs, None, True, None, act)
    )
    return hub_app


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@asynccontextmanager
async def serve(app) -> AsyncIterator[str]:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        host, port = sock.getsockname()
        server = uvicorn.Server(uvicorn.Config(app, lifespan="on", log_level="error"))
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(10):
                while not server.started:
                    if task.done():
                        await task
                        raise RuntimeError("uvicorn exited before startup")
                    await asyncio.sleep(0.01)
            yield f"http://{host}:{port}/mcp"
        finally:
            server.should_exit = True
            await asyncio.wait_for(task, timeout=10)


@asynccontextmanager
async def mcp_client(url: str, token: str, mode="auto") -> AsyncIterator[Client]:
    async with httpx2.AsyncClient(headers=bearer(token), trust_env=False, timeout=5) as http:
        transport = streamable_http_client(url, http_client=http)
        async with Client(transport, mode=mode, read_timeout_seconds=5) as client:
            yield client


@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_mcp_real_socket(app_with_action, mode):
    async with serve(app_with_action.http) as url:

        async def god_calls():
            async with mcp_client(url, GOD_TOKEN, mode) as god:
                tools = {tool.name: tool for tool in (await god.list_tools()).tools}
                assert set(tools) == {"whoami", "help", "test_action"}
                intent = tools["test_action"].input_schema["properties"]["intent"]
                assert intent["description"]
                assert intent["anyOf"][0]["maxLength"] == 300
                identity = await god.call_tool("whoami")
                assert identity.structured_content == {
                    "god_id": "ignis",
                    "role": "god",
                    "patron_kingdom_id": 1,
                }
                assert (await god.list_prompts()).prompts == []
                result = await god.call_tool("test_action", {"x": 3, "intent": "try the tool"})
                assert not result.is_error
                assert result.structured_content["x"] == 3
                assert isinstance(result.structured_content["year"], int)
                assert [image.mime_type for image in result.content[1:]] == [
                    "image/png",
                    "image/jpeg",
                ]
                assert [b64decode(image.data) for image in result.content[1:]] == [PNG, JPEG]
                bad_args = await god.call_tool("test_action", {"intent": "missing x"})
                assert bad_args.is_error
                assert bad_args.structured_content["error"]["code"] == "BAD_ARGS"

        async def observer_calls():
            async with mcp_client(url, OBSERVER_TOKEN, mode) as observer:
                assert {tool.name for tool in (await observer.list_tools()).tools} == {
                    "whoami",
                    "help",
                }
                identity = await observer.call_tool("whoami")
                assert identity.structured_content["god_id"] == "watcher"
                assert identity.structured_content["role"] == "observer"
                help_result = await observer.call_tool("help")
                assert set(help_result.structured_content["tools"]) == {"whoami", "help"}
                denied = await observer.call_tool("test_action", {"x": 3})
                assert denied.is_error
                assert json.loads(denied.content[0].text) == {
                    "error": {
                        "code": "FORBIDDEN_ROLE",
                        "message": "your role cannot use this tool",
                        "detail": {},
                    }
                }

        await asyncio.gather(god_calls(), observer_calls())
        async with httpx.AsyncClient(trust_env=False) as http:
            for auth in ({}, bearer("wrong-token")):
                denied = await http.post(
                    url,
                    headers={**auth, "Accept": "application/json, text/event-stream"},
                    json={
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "tools/call",
                        "params": {"name": "whoami"},
                    },
                )
                assert denied.status_code == 401
                assert denied.headers["www-authenticate"] == "Bearer"


async def test_role_filtering_and_context_cleanup(app_with_action):
    app = app_with_action.http
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://localhost:8730"
        ) as http:
            for token, expected in (
                (GOD_TOKEN, {"whoami", "help", "test_action"}),
                (OBSERVER_TOKEN, {"whoami", "help"}),
            ):
                response = await http.post(
                    "/mcp",
                    headers={**bearer(token), "Accept": "application/json, text/event-stream"},
                    json={"jsonrpc": "2.0", "method": "tools/list", "id": 1},
                )
                assert response.status_code == 200
                assert {tool["name"] for tool in response.json()["result"]["tools"]} == expected
                assert current_identity.get(None) is None


async def test_prompt_packs_are_filtered_and_rendered(hub_app):
    @dataclass
    class Pack:
        id: str = "gardener"
        title: str = "Gardener"

    class Packs:
        def list_for(self, identity):
            return [Pack()] if identity.god_id == "ignis" else []

        def render(self, pack_id, identity):
            return f"{pack_id} for {identity.god_id}"

    hub_app.container.set("prompt_packs", Packs())
    async with serve(hub_app.http) as url:
        async with mcp_client(url, GOD_TOKEN) as god:
            (pack,) = (await god.list_prompts()).prompts
            assert (pack.name, pack.title) == ("gardener", "Gardener")
            result = await god.get_prompt("gardener")
            assert result.messages[0].content.text == "gardener for ignis"
        async with mcp_client(url, OBSERVER_TOKEN) as observer:
            assert (await observer.list_prompts()).prompts == []
            with pytest.raises(MCPError, match="unknown prompt"):
                await observer.get_prompt("gardener")
