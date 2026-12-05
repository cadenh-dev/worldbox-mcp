"""MCP protocol behavior over ASGI and a real loopback connection."""

import asyncio
import json
import logging
import socket
from base64 import b64decode
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
import httpx2
import pytest
import uvicorn
from conftest import DASHBOARD_TOKEN, GOD_TOKEN, OBSERVER_TOKEN
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import MCPError

from aigod.contracts.common import ContractModel
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.mcp_server import server as server_module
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
async def test_mcp_real_socket(app_with_action, mode, caplog):
    caplog.set_level(logging.DEBUG)
    async with serve(app_with_action.http) as url:

        async def god_calls():
            async with mcp_client(url, GOD_TOKEN, mode) as god:
                tools = {tool.name: tool for tool in (await god.list_tools()).tools}
                # Other tool packages add tools; check what this role must and must not see.
                assert {"whoami", "help", "test_action"} <= set(tools)
                assert tools["test_action"].annotations.read_only_hint is False
                assert tools["whoami"].annotations.read_only_hint is True
                intent = tools["test_action"].input_schema["properties"]["intent"]
                assert intent["description"]
                assert intent["anyOf"][0]["maxLength"] == 300
                identity = await god.call_tool("whoami")
                assert identity.structured_content == {
                    "god_id": "ignis",
                    "role": "god",
                    "patron_kingdom_id": 1,
                }
                assert {prompt.name for prompt in (await god.list_prompts()).prompts} == {
                    "balance_tester",
                    "benevolent_gardener",
                    "chaotic_trickster",
                    "rival_patron",
                }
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
                observer_tools = {tool.name for tool in (await observer.list_tools()).tools}
                assert {"whoami", "help"} <= observer_tools
                assert "test_action" not in observer_tools
                identity = await observer.call_tool("whoami")
                assert identity.structured_content["god_id"] == "watcher"
                assert identity.structured_content["role"] == "observer"
                help_result = await observer.call_tool("help")
                listed = set(help_result.structured_content["tools"])
                assert {"whoami", "help"} <= listed and "test_action" not in listed
                denied = await observer.call_tool("test_action", {"x": 3})
                assert denied.is_error
                assert json.loads(denied.content[0].text) == {
                    "error": {
                        "code": "FORBIDDEN_ROLE",
                        "message": "your role cannot use this tool",
                        "detail": {},
                    }
                }

        async def dashboard_calls():
            async with mcp_client(url, DASHBOARD_TOKEN, mode) as human:
                identity = await human.call_tool("whoami")
                assert identity.structured_content == {
                    "god_id": "human",
                    "role": "human",
                    "patron_kingdom_id": None,
                }

        await asyncio.gather(god_calls(), observer_calls(), dashboard_calls())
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
                assert "wrong-token" not in denied.text
    for token in (GOD_TOKEN, OBSERVER_TOKEN, DASHBOARD_TOKEN, "wrong-token"):
        assert token not in caplog.text


async def test_role_filtering_and_context_cleanup(app_with_action):
    app = app_with_action.http
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://localhost:8730"
        ) as http:
            # Other tool packages add tools; check what each role must and must not see.
            for token, expected, forbidden in (
                (GOD_TOKEN, {"whoami", "help", "test_action"}, set()),
                (OBSERVER_TOKEN, {"whoami", "help"}, {"test_action"}),
            ):
                response = await http.post(
                    "/mcp",
                    headers={**bearer(token), "Accept": "application/json, text/event-stream"},
                    json={"jsonrpc": "2.0", "method": "tools/list", "id": 1},
                )
                assert response.status_code == 200
                names = {tool["name"] for tool in response.json()["result"]["tools"]}
                assert expected <= names
                assert not (forbidden & names)
                assert current_identity.get(None) is None


async def test_prompt_packs_are_filtered_and_rendered(hub_app):
    class Packs:
        def list_for(self, identity):
            if identity.god_id != "ignis":
                return []
            return [{"id": "gardener", "title": "Gardener", "description": "Care for the world."}]

        def render(self, pack_id, identity, balance):
            return f"{pack_id} for {identity.god_id} (mana {balance})"

    class Ledger:
        async def balance(self, god_id):
            assert god_id == "ignis"
            return 50

    hub_app.container.set("prompt_packs", Packs())
    async with serve(hub_app.http) as url:
        async with mcp_client(url, GOD_TOKEN) as god:
            (pack,) = (await god.list_prompts()).prompts
            assert (pack.name, pack.title, pack.description) == (
                "gardener",
                "Gardener",
                "Care for the world.",
            )
            result = await god.get_prompt("gardener")
            assert result.messages[0].content.text == "gardener for ignis (mana None)"
            hub_app.container.set("mana_ledger", Ledger())
            result = await god.get_prompt("gardener")
            assert result.messages[0].content.text == "gardener for ignis (mana 50)"
        async with mcp_client(url, OBSERVER_TOKEN) as observer:
            assert (await observer.list_prompts()).prompts == []
            with pytest.raises(MCPError, match="unknown prompt"):
                await observer.get_prompt("gardener")


async def test_disabled_god_is_refused_during_a_client_session(hub_app):
    async with serve(hub_app.http) as url, mcp_client(url, GOD_TOKEN) as god:
        identity = await god.call_tool("whoami")
        assert identity.structured_content["god_id"] == "ignis"
        hub_app.container.get("god_registry").disable("ignis")
        async with httpx.AsyncClient(trust_env=False) as http:
            denied = await http.post(
                url,
                headers={**bearer(GOD_TOKEN), "Accept": "application/json, text/event-stream"},
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            )
        assert denied.status_code == 401
        assert denied.json()["error"]["code"] == "UNAUTHORIZED"
        assert GOD_TOKEN not in denied.text


async def test_stateless_methods_and_startup_deadline(hub_app, monkeypatch):
    monkeypatch.setattr(server_module, "READINESS_TIMEOUT_S", 0.01)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(hub_app.http), base_url="http://localhost:8730"
    ) as http:
        for method in ("GET", "DELETE"):
            response = await http.request(method, "/mcp")
            assert response.status_code == 405
            assert response.headers["allow"] == "POST"
        async with asyncio.timeout(1):
            response = await http.post("/mcp", headers=bearer(GOD_TOKEN))
        assert response.status_code == 503


async def test_tool_errors_serialize_details_and_reject_unknown_images(hub_app, tmp_path):
    async def unsupported_image(_ctx, _args):
        return ToolResult({}, [b"GIF89a"])

    path = tmp_path / "artifact"

    async def reject(_ctx, _args):
        raise HubError(HubErrorCode.GAME_REJECTED, "game rejected", {"path": path})

    registry = hub_app.container.get("tool_registry")
    registry.add(
        ToolSpec("bad_image", "observe", "Test.", ActionArgs, None, False, None, unsupported_image)
    )
    registry.add(ToolSpec("reject", "observe", "Test.", ActionArgs, None, False, None, reject))
    async with serve(hub_app.http) as url, mcp_client(url, GOD_TOKEN) as god:
        bad_image = await god.call_tool("bad_image", {"x": 3})
        assert bad_image.is_error
        assert bad_image.structured_content["error"]["code"] == "INTERNAL"
        assert len(bad_image.content) == 1
        rejected = await god.call_tool("reject", {"x": 3})
        assert rejected.is_error
        assert rejected.structured_content["error"]["detail"] == {"path": str(path)}
        assert json.loads(rejected.content[0].text) == rejected.structured_content
