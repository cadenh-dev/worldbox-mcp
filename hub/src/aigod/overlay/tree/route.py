"""`GET /api/family_tree` route with token auth, bridge lookup, and 10 s cache."""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable, Mapping
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.overlay import OverlayPage
from aigod.contracts.ports import BridgePort
from aigod.overlay.tokens import accepted_token

DEFAULT_CACHE_TTL_S = 10.0
DEFAULT_UP = 3
DEFAULT_DOWN = 2
MAX_UP = 6
MAX_DOWN = 4
LONG_MAX = 9223372036854775807
_MAX_CACHE_ENTRIES = 256
_INT_RE = re.compile(r"^-?[0-9]+$")
_NO_STORE = {"Cache-Control": "no-store"}

BridgeProvider = BridgePort | Callable[[], BridgePort | None] | None
_CacheKey = tuple[str, int, int, int]

logger = logging.getLogger(__name__)


def make_family_tree_route(
    bridge: BridgeProvider,
    *,
    environ: Mapping[str, str] | None = None,
    cache_ttl_s: float = DEFAULT_CACHE_TTL_S,
    monotonic: Callable[[], float] = time.monotonic,
) -> Route:
    """Create the `GET /api/family_tree` Starlette route."""
    cache: dict[_CacheKey, tuple[float, dict[str, Any]]] = {}

    async def family_tree_endpoint(request: Request) -> JSONResponse:
        token = _extract_token(request)
        if not accepted_token(token, page=OverlayPage.tree, environ=environ):
            return _error_json(401, "UNAUTHORIZED", "missing or invalid token")

        parsed = _parse_query(request.query_params)
        if isinstance(parsed, JSONResponse):
            return parsed
        kind, target_id, up, down = parsed

        cache_key: _CacheKey = (kind, target_id, up, down)
        now = monotonic()
        if cache_ttl_s > 0:
            cached = _cache_get(cache, cache_key, now)
            if cached is not None:
                return JSONResponse(cached, status_code=200, headers=_NO_STORE)

        port = bridge() if callable(bridge) else bridge
        if port is None:
            return _error_json(503, "BRIDGE_UNAVAILABLE", "bridge is unavailable")

        try:
            payload = await _fetch_tree(port, kind, target_id, up, down)
        except HubError as exc:
            return _map_hub_error(exc)
        except Exception:  # noqa: BLE001 - map unexpected bridge failures to 502
            # Log the detail; never return internal text to the page.
            logger.exception("family tree request failed")
            return _error_json(502, "INTERNAL", "bridge request failed")

        if isinstance(payload, JSONResponse):
            return payload

        if cache_ttl_s > 0:
            _cache_put(cache, cache_key, now + cache_ttl_s, payload, now)
        return JSONResponse(payload, status_code=200, headers=_NO_STORE)

    return Route("/api/family_tree", family_tree_endpoint, methods=["GET"])


def _extract_token(request: Request) -> str:
    auth_header = request.headers.get("authorization", "")
    if auth_header:
        if auth_header.lower().startswith("bearer "):
            return auth_header[len("bearer ") :].strip()
        return ""
    return request.query_params.get("token", "")


def _parse_query(
    params: Mapping[str, str],
) -> tuple[str, int, int, int] | JSONResponse:
    actor_raw = _clean_param(params.get("actor_id"))
    kingdom_raw = _clean_param(params.get("kingdom_id"))

    if actor_raw is not None and kingdom_raw is not None:
        return _error_json(400, "BAD_ARGS", "provide exactly one of actor_id or kingdom_id")
    if actor_raw is None and kingdom_raw is None:
        return _error_json(400, "BAD_ARGS", "provide one of actor_id or kingdom_id")

    if actor_raw is not None:
        actor_id = _parse_int(actor_raw, "actor_id", 0, LONG_MAX)
        if isinstance(actor_id, JSONResponse):
            return actor_id
        kind, target_id = "actor", actor_id
    else:
        assert kingdom_raw is not None
        kingdom_id = _parse_int(kingdom_raw, "kingdom_id", 0, LONG_MAX)
        if isinstance(kingdom_id, JSONResponse):
            return kingdom_id
        kind, target_id = "kingdom", kingdom_id

    up_raw = _clean_param(params.get("up"))
    if up_raw is None:
        up = DEFAULT_UP
    else:
        parsed_up = _parse_int(up_raw, "up", 0, MAX_UP)
        if isinstance(parsed_up, JSONResponse):
            return parsed_up
        up = parsed_up

    down_raw = _clean_param(params.get("down"))
    if down_raw is None:
        down = DEFAULT_DOWN
    else:
        parsed_down = _parse_int(down_raw, "down", 0, MAX_DOWN)
        if isinstance(parsed_down, JSONResponse):
            return parsed_down
        down = parsed_down

    return kind, target_id, up, down


def _clean_param(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped if stripped != "" else None


def _parse_int(raw: str, name: str, minimum: int, maximum: int) -> int | JSONResponse:
    if _INT_RE.fullmatch(raw) is None:
        return _error_json(400, "BAD_ARGS", f"{name} must be an integer")
    value = int(raw)
    if value < minimum or value > maximum:
        return _error_json(400, "BAD_ARGS", f"{name} must be between {minimum} and {maximum}")
    return value


async def _fetch_tree(
    bridge: BridgePort,
    kind: str,
    target_id: int,
    up: int,
    down: int,
) -> dict[str, Any] | JSONResponse:
    kingdom_id: int | None = None
    if kind == "kingdom":
        kingdom_id = target_id
        detail = await bridge.call("aigod_meta_get", {"type": "kingdom", "id": kingdom_id})
        extra = detail.get("extra") if isinstance(detail, Mapping) else None
        king_id = extra.get("king_id") if isinstance(extra, Mapping) else None
        if isinstance(king_id, bool) or not isinstance(king_id, int):
            return _error_json(404, "NOT_FOUND", f"kingdom {kingdom_id} has no king")
        root_id = king_id
    else:
        root_id = target_id

    tree = await bridge.call(
        "aigod_family_tree",
        {"actor_id": root_id, "up": up, "down": down},
    )
    nodes = list(tree.get("nodes", [])) if isinstance(tree, Mapping) else []
    edges = list(tree.get("edges", [])) if isinstance(tree, Mapping) else []
    payload: dict[str, Any] = {
        "root_id": root_id,
        "nodes": nodes,
        "edges": edges,
    }
    if kingdom_id is not None:
        payload["kingdom_id"] = kingdom_id
    return payload


def _map_hub_error(exc: HubError) -> JSONResponse:
    if exc.code == HubErrorCode.BRIDGE_UNAVAILABLE:
        return _error_json(503, "BRIDGE_UNAVAILABLE", exc.message)
    if exc.code == HubErrorCode.NOT_FOUND:
        return _error_json(404, "NOT_FOUND", exc.message)
    if exc.code == HubErrorCode.BAD_ARGS:
        if exc.message.rstrip().lower().endswith("not found"):
            return _error_json(404, "NOT_FOUND", exc.message)
        bridge_code = exc.detail.get("bridge_code")
        code = "OUT_OF_BOUNDS" if bridge_code == "OUT_OF_BOUNDS" else "BAD_ARGS"
        return _error_json(400, code, exc.message)
    bridge_code = exc.detail.get("bridge_code")
    code = bridge_code if isinstance(bridge_code, str) and bridge_code else exc.code.value
    return _error_json(502, code, exc.message)


def _error_json(status_code: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        {"error": {"code": code, "message": message}},
        status_code=status_code,
        headers=_NO_STORE,
    )


def _cache_get(
    cache: dict[_CacheKey, tuple[float, dict[str, Any]]],
    key: _CacheKey,
    now: float,
) -> dict[str, Any] | None:
    entry = cache.get(key)
    if entry is None:
        return None
    expires_at, payload = entry
    if now < expires_at:
        return payload
    cache.pop(key, None)
    return None


def _cache_put(
    cache: dict[_CacheKey, tuple[float, dict[str, Any]]],
    key: _CacheKey,
    expires_at: float,
    payload: dict[str, Any],
    now: float,
) -> None:
    if len(cache) >= _MAX_CACHE_ENTRIES:
        expired = [item_key for item_key, (exp, _val) in cache.items() if now >= exp]
        for item_key in expired:
            cache.pop(item_key, None)
        while len(cache) >= _MAX_CACHE_ENTRIES:
            oldest_key = next(iter(cache))
            cache.pop(oldest_key, None)
    cache[key] = (expires_at, payload)
