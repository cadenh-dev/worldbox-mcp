"""Dashboard REST endpoints (`/api/*`). CONTRACTS.md section 12."""

from __future__ import annotations

import asyncio
import logging
import math
import os
import re
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ValidationError
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import BaseRoute, Route

from aigod.contracts.api import (
    AfterQuery,
    ApiCost,
    ApiCosts,
    ApiDecisions,
    ApiEvents,
    ApiGod,
    ApiState,
    ApiTime,
    ApiTimeRequest,
    ApiTimeRequests,
    ControlAction,
    ControlRequest,
)
from aigod.contracts.bridge import WorldTimeResult
from aigod.contracts.common import Role, utc_now
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Event
from aigod.contracts.logs import ActionRecord
from aigod.contracts.overlay import OverlayPage
from aigod.contracts.ports import BridgePort, Clock, ManaLedger
from aigod.contracts.studio import CharacterSheet
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode, JsonlReader
from aigod.decisions.log import DecisionLog
from aigod.gods.registry import HUMAN_GOD_ID, GodIdentity, GodRegistry
from aigod.overlay.tokens import DASHBOARD_TOKEN_ENV, accepted_token
from aigod.runner.harness_usage import read_harness_usage, summarize
from aigod.studio.characters.store import CharacterStore
from aigod.timectl.arbiter import TimeArbiter

logger = logging.getLogger(__name__)

_FALLBACK_COLOR = "#888888"
_INT_RE = re.compile(r"^-?[0-9]+$")
_NO_STORE = {"Cache-Control": "no-store"}

_STATUS_MAP: dict[HubErrorCode, int] = {
    HubErrorCode.BAD_ARGS: 400,
    HubErrorCode.UNAUTHORIZED: 401,
    HubErrorCode.NOT_FOUND: 404,
    HubErrorCode.GAME_REJECTED: 409,
    HubErrorCode.BRIDGE_UNAVAILABLE: 503,
}


def make_routes(
    container: ServiceContainer,
    *,
    data_dir: str | Path,
    environ: Mapping[str, str] | None = None,
) -> list[BaseRoute]:
    """Create the `/api/*` dashboard routes backed by `container`."""
    data_root = Path(data_dir)

    async def state_endpoint(request: Request) -> JSONResponse:
        return await _handle_request(request, environ, lambda: _get_state(container, data_root))

    async def events_endpoint(request: Request) -> JSONResponse:
        return await _handle_request(
            request, environ, lambda: _get_events(container, request.query_params)
        )

    async def decisions_endpoint(request: Request) -> JSONResponse:
        return await _handle_request(
            request, environ, lambda: _get_decisions(container, request.query_params)
        )

    async def costs_endpoint(request: Request) -> JSONResponse:
        return await _handle_request(request, environ, lambda: _get_costs(container))

    async def time_requests_endpoint(request: Request) -> JSONResponse:
        return await _handle_request(request, environ, lambda: _get_time_requests(container))

    async def control_endpoint(request: Request) -> JSONResponse:
        return await _handle_request(request, environ, lambda: _post_control(container, request))

    return [
        Route("/api/state", state_endpoint, methods=["GET"]),
        Route("/api/events", events_endpoint, methods=["GET"]),
        Route("/api/decisions", decisions_endpoint, methods=["GET"]),
        Route("/api/costs", costs_endpoint, methods=["GET"]),
        Route("/api/time_requests", time_requests_endpoint, methods=["GET"]),
        Route("/api/control", control_endpoint, methods=["POST"]),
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
        return _map_hub_error(exc)
    except Exception:
        logger.exception("dashboard api error on %s", request.url.path)
        return _error_json(500, "INTERNAL", "internal server error")
    return JSONResponse(payload, status_code=200, headers=_NO_STORE)


def _check_auth(request: Request, environ: Mapping[str, str] | None) -> JSONResponse | None:
    env = os.environ if environ is None else environ
    configured = env.get(DASHBOARD_TOKEN_ENV)
    if configured is None or configured.strip() == "":
        return _error_json(503, "UNAUTHORIZED", "AIGOD_DASHBOARD_TOKEN is not set")
    token = _bearer_token(request)
    if not accepted_token(token, page=OverlayPage.dashboard, environ=env):
        return _error_json(401, "UNAUTHORIZED", "missing or invalid token")
    return None


def _bearer_token(request: Request) -> str:
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("bearer "):
        return ""
    return header[7:].strip()


async def _get_state(container: ServiceContainer, data_root: Path) -> dict[str, Any]:
    registry: GodRegistry | None = _optional(container, "god_registry")
    ledger: ManaLedger | None = _optional(container, "mana_ledger")
    episode: Episode | None = _optional(container, "episode")

    identities = registry.identities() if registry is not None else []
    sheets = await asyncio.to_thread(
        _load_sheets, data_root, [identity.god_id for identity in identities]
    )

    gods: list[ApiGod] = []
    for identity in identities:
        assert registry is not None
        god_id = identity.god_id
        sheet = sheets.get(god_id)
        name = sheet.name if sheet is not None else god_id
        color_hex = sheet.color_hex if sheet is not None else _FALLBACK_COLOR
        mana, mana_max = await _god_mana(identity, ledger)
        gods.append(
            ApiGod(
                god_id=god_id,
                name=name,
                role=identity.role,
                color_hex=color_hex,
                mana=mana,
                mana_max=mana_max,
                patron_kingdom_id=identity.patron_kingdom_id,
                enabled=registry.is_enabled(god_id),
            )
        )

    api_time = await _read_time(container, episode)
    state = ApiState(
        gods=gods,
        time=api_time,
        episode=None if episode is None else episode.record,
    )
    return state.model_dump(mode="json")


def _load_sheets(data_root: Path, god_ids: list[str]) -> dict[str, CharacterSheet | None]:
    store = CharacterStore(data_root)
    sheets: dict[str, CharacterSheet | None] = {}
    for god_id in god_ids:
        try:
            sheets[god_id] = store.get(god_id)
        except HubError as exc:
            logger.warning("invalid character sheet for %s: %s", god_id, exc)
            sheets[god_id] = None
    return sheets


async def _god_mana(identity: GodIdentity, ledger: ManaLedger | None) -> tuple[int, int]:
    if identity.role != Role.god or ledger is None:
        return 0, 0
    status_fn = getattr(ledger, "status", None)
    if callable(status_fn):
        info = await status_fn(identity.god_id)
        return int(info.get("balance", 0)), int(info.get("max", 0))
    balance = int(await ledger.balance(identity.god_id))
    pool = identity.config.mana
    mana_max = 0 if pool is None else pool.max
    return balance, mana_max


async def _read_time(container: ServiceContainer, episode: Episode | None) -> ApiTime:
    clock: Clock | None = _optional(container, "clock")
    wall_time = clock.now_wall() if clock is not None else utc_now()
    rec_time = clock.rec_time() if clock is not None else None
    bridge: BridgePort | None = _optional(container, "bridge_port")
    if bridge is not None:
        try:
            raw = await bridge.call("aigod_world_time", {})
            wt = WorldTimeResult.model_validate(raw)
            return ApiTime(
                year=wt.year,
                game_time=wt.game_time,
                wall_time=wall_time,
                rec_time=rec_time,
                paused=wt.paused,
                speed_id=wt.speed_id,
                age_id=wt.age_id,
            )
        except Exception as exc:
            logger.debug("aigod_world_time unavailable, falling back to events: %s", exc)

    try:
        year, game_time = await asyncio.to_thread(_last_known_event_time, episode)
    except (HubError, ValidationError, OSError) as exc:
        # A torn or corrupt events.jsonl must not turn /api/state into a 500.
        logger.warning("could not read the last event time: %s", exc)
        year, game_time = 0, 0.0
    return ApiTime(
        year=year,
        game_time=game_time,
        wall_time=wall_time,
        rec_time=rec_time,
        paused=False,
        speed_id=None,
        age_id=None,
    )


def _last_known_event_time(episode: Episode | None) -> tuple[int, float]:
    if episode is None:
        return 0, 0.0
    path = Path(episode.path) / "events.jsonl"
    if not path.is_file():
        return 0, 0.0
    last_year = 0
    last_game_time = 0.0
    for event in JsonlReader(path, Event):
        if event.year > 0:
            last_year = event.year
            last_game_time = event.game_time
    return last_year, last_game_time


async def _get_events(container: ServiceContainer, params: Mapping[str, str]) -> dict[str, Any]:
    query = _parse_after_query(params)
    episode: Episode | None = _optional(container, "episode")
    if episode is None:
        return ApiEvents(events=[], has_more=False).model_dump(mode="json")
    path = Path(episode.path) / "events.jsonl"
    items, has_more = await asyncio.to_thread(_read_paged, path, Event, query.after, query.limit)
    return ApiEvents(events=items, has_more=has_more).model_dump(mode="json")


async def _get_decisions(container: ServiceContainer, params: Mapping[str, str]) -> dict[str, Any]:
    query = _parse_after_query(params)
    episode: Episode | None = _optional(container, "episode")
    if episode is None:
        return ApiDecisions(decisions=[], has_more=False).model_dump(mode="json")
    path = Path(episode.path) / "decisions.jsonl"
    items, has_more = await asyncio.to_thread(
        _read_paged, path, ActionRecord, query.after, query.limit
    )
    return ApiDecisions(decisions=items, has_more=has_more).model_dump(mode="json")


def _parse_after_query(params: Mapping[str, str]) -> AfterQuery:
    raw: dict[str, Any] = {}
    for key in ("after", "limit"):
        if key not in params:
            continue
        text = params[key]
        if text == "" or _INT_RE.fullmatch(text.strip()) is None:
            raise HubError(HubErrorCode.BAD_ARGS, f"{key} must be an integer")
        raw[key] = int(text.strip())
    try:
        return AfterQuery.model_validate(raw)
    except ValidationError as exc:
        raise HubError(HubErrorCode.BAD_ARGS, exc.errors()[0]["msg"]) from None


def _read_paged[ModelT: BaseModel](
    path: Path, model: type[ModelT], after: int, limit: int
) -> tuple[list[ModelT], bool]:
    if not path.is_file():
        return [], False
    matching = [record for record in JsonlReader(path, model) if record.seq > after]  # type: ignore[attr-defined]
    matching.sort(key=lambda record: record.seq)  # type: ignore[attr-defined]
    return matching[:limit], len(matching) > limit


async def _get_costs(container: ServiceContainer) -> dict[str, Any]:
    decision_log: DecisionLog | None = _optional(container, "decision_log")
    if decision_log is None:
        return ApiCosts(costs=[]).model_dump(mode="json")
    registry: GodRegistry | None = _optional(container, "god_registry")
    summary = decision_log.costs()
    harness = await _harness_totals(container)
    costs: list[ApiCost] = [
        _cost_row(god_id, entry, registry, harness) for god_id, entry in summary.items()
    ]
    for identity in registry.identities() if registry is not None else []:
        runner = identity.config.runner
        if identity.god_id in summary or runner is None:
            continue
        if runner.mode not in {"cli_mcp", "mcp_external"}:
            continue
        costs.append(_cost_row(identity.god_id, {}, registry, harness))
    listed = {row.god_id for row in costs}
    for god_id in sorted(set(harness) - listed):
        costs.append(_cost_row(god_id, {}, registry, harness))
    return ApiCosts(costs=costs).model_dump(mode="json")


_NO_HARNESS: dict[str, Any] = {
    "tokens_in": 0,
    "tokens_out": 0,
    "tokens_cache_read": 0,
    "tokens_cache_write": 0,
    "wakes": None,
    "wakes_unreported": 0,
    "notional_usd": None,
}


async def _harness_totals(container: ServiceContainer) -> dict[str, dict[str, Any]]:
    """`harness_usage.jsonl` sums per god. The file is small, so it is read per request."""
    episode: Episode | None = _optional(container, "episode")
    if episode is None:
        return {}
    records = await asyncio.to_thread(
        read_harness_usage, Path(episode.path) / "harness_usage.jsonl"
    )
    return summarize(records)


def _cost_row(
    god_id: str,
    entry: Mapping[str, int | float],
    registry: GodRegistry | None,
    harness: Mapping[str, dict[str, Any]],
) -> ApiCost:
    usd = float(entry.get("usd", 0.0))
    billing = _billing(registry, god_id, usd)
    totals = harness.get(god_id, _NO_HARNESS)
    notional = totals["notional_usd"]
    if notional is not None:
        notional = float(notional)
        if not math.isfinite(notional):
            notional = None
    budget = None if billing in {"subscription", "external"} else _god_budget(registry, god_id)
    return ApiCost(
        god_id=god_id,
        usd=usd,
        tokens_in=int(entry.get("tokens_in", 0)) + totals["tokens_in"],
        tokens_out=int(entry.get("tokens_out", 0)) + totals["tokens_out"],
        budget_usd=budget,
        billing=billing,
        tokens_cache_read=totals["tokens_cache_read"],
        tokens_cache_write=totals["tokens_cache_write"],
        wakes=totals["wakes"],
        wakes_unreported=totals["wakes_unreported"],
        notional_usd=notional,
    )


def _billing(
    registry: GodRegistry | None, god_id: str, usd: float
) -> Literal["api", "subscription", "external", "none"]:
    """How a god pays (CONTRACTS.md section 12)."""
    identity: GodIdentity | None = None
    if registry is not None:
        try:
            identity = registry.get(god_id)
        except HubError:
            identity = None
    if identity is None:
        return "api" if usd > 0 else "none"
    if identity.god_id == HUMAN_GOD_ID:
        return "none"
    runner = identity.config.runner
    if runner is None or not runner.enabled or not registry.is_enabled(god_id):
        return "none"
    if runner.mode == "cli_mcp":
        return "subscription"
    if runner.mode == "api":
        return "api"
    return "external"


def _god_budget(registry: GodRegistry | None, god_id: str) -> float | None:
    if registry is None:
        return None
    try:
        identity = registry.get(god_id)
    except HubError:
        return None
    runner = identity.config.runner
    return None if runner is None else runner.budget_usd


async def _get_time_requests(container: ServiceContainer) -> dict[str, Any]:
    timectl: TimeArbiter | None = _optional(container, "timectl")
    if timectl is None:
        return ApiTimeRequests(requests=[]).model_dump(mode="json")
    items: list[ApiTimeRequest] = []
    for req in timectl.pending():
        action = "speed" if req.action == "set_speed" else req.action
        items.append(
            ApiTimeRequest(
                request_id=req.request_id,
                god_id=req.god_id,
                action=action,
                speed_id=req.speed_id,
                reason=req.reason,
                wall_time=req.wall_time,
            )
        )
    return ApiTimeRequests(requests=items).model_dump(mode="json")


async def _post_control(container: ServiceContainer, request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except Exception:
        raise HubError(HubErrorCode.BAD_ARGS, "request body must be valid JSON") from None
    try:
        control = ControlRequest.model_validate(body).root
    except ValidationError as exc:
        raise HubError(
            HubErrorCode.BAD_ARGS,
            f"invalid control request: {exc.errors()[0]['msg']}",
        ) from None

    if control.action == ControlAction.pause:
        timectl = _require_timectl(container)
        result = await timectl.apply_direct("pause", None, by="human")
        return {"ok": True, "result": result}
    if control.action == ControlAction.resume:
        timectl = _require_timectl(container)
        result = await timectl.apply_direct("resume", None, by="human")
        return {"ok": True, "result": result}
    if control.action == ControlAction.speed:
        timectl = _require_timectl(container)
        result = await timectl.apply_direct("set_speed", control.speed_id, by="human")
        return {"ok": True, "result": result}
    if control.action == ControlAction.kill_god:
        if control.god_id == HUMAN_GOD_ID:
            raise HubError(HubErrorCode.BAD_ARGS, "the human cannot be killed")
        registry = _require_registry(container)
        registry.disable(control.god_id)
        return {"ok": True}
    if control.action == ControlAction.revive_god:
        registry = _require_registry(container)
        registry.enable(control.god_id)
        return {"ok": True}
    if control.action == ControlAction.approve:
        timectl = _require_timectl(container)
        await timectl.resolve(control.request_id, True, by="human")
        return {"ok": True}
    if control.action == ControlAction.reject:
        timectl = _require_timectl(container)
        await timectl.resolve(control.request_id, False, by="human")
        return {"ok": True}
    raise HubError(HubErrorCode.BAD_ARGS, "unsupported control action")


def _require_timectl(container: ServiceContainer) -> TimeArbiter:
    timectl: TimeArbiter | None = _optional(container, "timectl")
    if timectl is None:
        raise HubError(HubErrorCode.INTERNAL, "timectl service is not available")
    return timectl


def _require_registry(container: ServiceContainer) -> GodRegistry:
    registry: GodRegistry | None = _optional(container, "god_registry")
    if registry is None:
        raise HubError(HubErrorCode.INTERNAL, "god registry is not available")
    return registry


def _optional(container: ServiceContainer, port_name: str) -> Any:
    return container.get(port_name) if container.contains(port_name) else None


def _map_hub_error(exc: HubError) -> JSONResponse:
    status_code = _STATUS_MAP.get(exc.code, 500)
    return _error_json(status_code, exc.code.value, exc.message)


def _error_json(status_code: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        {"error": {"code": code, "message": message}},
        status_code=status_code,
        headers=_NO_STORE,
    )
