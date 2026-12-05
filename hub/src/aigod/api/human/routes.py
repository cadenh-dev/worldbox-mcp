"""Human-god dashboard REST endpoints (`/api/human/*`). CONTRACTS.md section 12."""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from typing import Any

from pydantic import Field, ValidationError, field_validator
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import BaseRoute, Route

from aigod.api.routes import _NO_STORE, _STATUS_MAP, _check_auth, _error_json
from aigod.contracts.common import ContractModel
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.logs import Via
from aigod.core.container import ServiceContainer
from aigod.gods.registry import GodIdentity, GodRegistry
from aigod.mcp_server.pipeline import ToolPipeline
from aigod.tools._registry import ToolRegistry

logger = logging.getLogger(__name__)

_HUMAN_STATUS_MAP: dict[HubErrorCode, int] = {
    **_STATUS_MAP,
    HubErrorCode.FORBIDDEN_ROLE: 403,
    HubErrorCode.NOT_YOUR_TURN: 409,
    HubErrorCode.INSUFFICIENT_MANA: 409,
    HubErrorCode.COOLDOWN: 409,
    HubErrorCode.BUDGET_EXCEEDED: 409,
    HubErrorCode.RATE_LIMITED: 429,
}


class HumanActRequest(ContractModel):
    """Body of `POST /api/human/act`."""

    tool: str = Field(min_length=1, max_length=64)
    args: dict[str, Any] = Field(default_factory=dict)

    @field_validator("tool")
    @classmethod
    def _non_blank_tool(cls, value: str) -> str:
        if value.strip() == "":
            raise ValueError("tool must not be blank")
        return value


def make_routes(
    container: ServiceContainer,
    *,
    environ: Mapping[str, str] | None = None,
) -> list[BaseRoute]:
    """Create the `/api/human/*` dashboard routes backed by `container`."""

    async def tools_endpoint(request: Request) -> JSONResponse:
        return await _handle_request(
            request,
            environ,
            lambda: _get_tools(container, request.query_params),
        )

    async def act_endpoint(request: Request) -> JSONResponse:
        return await _handle_request(
            request,
            environ,
            lambda: _post_act(container, request),
        )

    return [
        Route("/api/human/tools", tools_endpoint, methods=["GET"]),
        Route("/api/human/act", act_endpoint, methods=["POST"]),
    ]


async def _handle_request(
    request: Request,
    environ: Mapping[str, str] | None,
    handler: Callable[[], Any],
) -> JSONResponse:
    auth_error = _check_auth(request, environ)
    if auth_error is not None:
        return auth_error
    try:
        payload = await handler()
    except HubError as exc:
        return _map_human_error(exc)
    except Exception:
        logger.exception("human api error on %s", request.url.path)
        return _error_json(500, "INTERNAL", "internal server error")
    if isinstance(payload, JSONResponse):
        return payload
    return JSONResponse(payload, status_code=200, headers=_NO_STORE)


def _require_human_identity(container: ServiceContainer) -> GodIdentity | JSONResponse:
    registry: GodRegistry | None = _optional(container, "god_registry")
    if registry is None:
        raise HubError(HubErrorCode.INTERNAL, "god registry is not available")
    human = registry.human_identity()
    if human is None:
        return _error_json(503, "UNAUTHORIZED", "AIGOD_DASHBOARD_TOKEN is not set")
    return human


async def _get_tools(
    container: ServiceContainer, params: Mapping[str, str]
) -> dict[str, Any] | JSONResponse:
    human = _require_human_identity(container)
    if isinstance(human, JSONResponse):
        return human
    tool_registry: ToolRegistry | None = _optional(container, "tool_registry")
    if tool_registry is None:
        raise HubError(HubErrorCode.INTERNAL, "tool registry is not available")

    group_filter = params.get("group", "").strip() or None
    specs = tool_registry.list_for(human)
    if group_filter is not None:
        specs = [spec for spec in specs if spec.group == group_filter]
    specs.sort(key=lambda spec: (spec.group, spec.name))

    tools = [
        {
            "name": spec.name,
            "group": spec.group,
            "description": spec.description,
            "acting": spec.acting,
            "price_key": spec.price_key,
            "input_schema": spec.input_schema(),
        }
        for spec in specs
    ]
    return {"tools": tools}


async def _post_act(container: ServiceContainer, request: Request) -> dict[str, Any] | JSONResponse:
    human = _require_human_identity(container)
    if isinstance(human, JSONResponse):
        return human

    try:
        raw_body = await request.json()
    except Exception:
        raise HubError(HubErrorCode.BAD_ARGS, "request body must be valid JSON") from None
    if not isinstance(raw_body, dict):
        raise HubError(HubErrorCode.BAD_ARGS, "request body must be a JSON object")
    try:
        body = HumanActRequest.model_validate(raw_body)
    except ValidationError as exc:
        raise HubError(
            HubErrorCode.BAD_ARGS,
            f"invalid act request: {exc.errors()[0]['msg']}",
        ) from None

    pipeline: ToolPipeline | None = _optional(container, "tool_pipeline")
    if pipeline is None:
        raise HubError(HubErrorCode.INTERNAL, "tool pipeline is not available")

    result = await pipeline.call(human, body.tool, body.args, Via.dashboard)
    return {
        "ok": True,
        "tool": body.tool,
        "result": result.data,
        "image_count": len(result.images),
    }


def _optional(container: ServiceContainer, port_name: str) -> Any:
    return container.get(port_name) if container.contains(port_name) else None


def _map_human_error(exc: HubError) -> JSONResponse:
    status_code = _HUMAN_STATUS_MAP.get(exc.code, 500)
    return _error_json(status_code, exc.code.value, exc.message)
