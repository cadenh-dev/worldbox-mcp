"""Register tool discovery, the runner pipeline, and the MCP HTTP route."""

from starlette.routing import Route

from aigod.contracts.config import HubConfig
from aigod.core.container import ServiceContainer
from aigod.mcp_server.pipeline import ToolPipeline
from aigod.mcp_server.server import BearerAuthMiddleware, StreamableHttp, create_server
from aigod.tools import load_all

PRIORITY = 30


def provide(container: ServiceContainer, config: HubConfig) -> None:
    container.set("tool_registry", load_all())
    container.set("pre_action_hooks", [])
    pipeline = ToolPipeline(container)
    container.set("tool_pipeline", pipeline)
    transport = StreamableHttp(create_server(container, pipeline), config.hub.host)
    container.add_task(transport.run)
    container.get("http_routes").append(
        Route("/mcp", BearerAuthMiddleware(transport, container), methods=["POST"])
    )
