"""Human-god REST API tests (`GET /api/human/tools`, `POST /api/human/act`, r07)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from itertools import count
from pathlib import Path
from typing import Any

import httpx
import pytest
from fakes.client import FakeBridgeClient
from pydantic import BaseModel

from aigod.api import service as api_service
from aigod.api.human import service as human_service
from aigod.contracts.common import ContractModel, Role
from aigod.contracts.config import HubConfig, ManaPool
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.logs import ActionRecord, Via
from aigod.core.app import HubApp, build_app
from aigod.core.config import load_balance
from aigod.core.episode import JsonlWriter
from aigod.core.testing import FixedClock, write_test_importance
from aigod.mana.ledger import MANA_LOG_NAME, ManaLedger
from aigod.overlay.tokens import DASHBOARD_TOKEN_ENV, OVERLAY_TOKEN_ENV
from aigod.tools import ToolResult, ToolSpec

WALL = datetime(2026, 12, 5, 2, 0, 0, tzinfo=UTC)
DASHBOARD_TOKEN = "r07-dashboard-token"
OVERLAY_TOKEN = "r07-overlay-token"
_COUNTER = count(1)

GODS_TOML = """\
[[god]]
id = "ignis"
role = "god"
token_env = "R07_IGNIS_TOKEN"
patron_kingdom = 1
persona = "trickster"
mana = { start = 120, max = 300, regen_per_year = 10 }

[[god]]
id = "chronos"
role = "narrator"
token_env = "R07_CHRONOS_TOKEN"
persona = "chronicler"
"""

BALANCE_TOML = """\
[tiers]
free = 0
minor = 5
moderate = 20
major = 50
cataclysm = 120

[power_tiers]
"bless*" = "minor"

[tool_tiers]
observe = "free"
speak = "free"

[modifiers]
radius_cost_per_unit = 2
pulses_cost_per_10 = 1
patron_discount = 0.5
rival_patron_multiplier = 2.0

[cooldowns_s]
cataclysm = 120
major = 30

[destructive]
powers = ["tsar_bomba"]
"""


class EmptyArgs(ContractModel):
    """Empty parameters model for test tools."""


class FailingBridge:
    """Bridge port double whose calls fail with a HubError."""

    def __init__(self, code: HubErrorCode = HubErrorCode.BRIDGE_UNAVAILABLE) -> None:
        self.code = code

    async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        del name, args
        raise HubError(self.code, "bridge unreachable")

    async def health(self) -> dict[str, Any]:
        raise HubError(self.code, "bridge unreachable")


def _build_hub(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bridge: Any,
    *,
    dashboard_token: str | None = DASHBOARD_TOKEN,
    overlay_token: str | None = OVERLAY_TOKEN,
) -> tuple[HubApp, Path]:
    n = next(_COUNTER)
    cfg_dir = tmp_path / f"config-{n}"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "gods.toml").write_text(GODS_TOML, encoding="utf-8")
    (cfg_dir / "balance.toml").write_text(BALANCE_TOML, encoding="utf-8")
    write_test_importance(cfg_dir)

    monkeypatch.setenv("R07_IGNIS_TOKEN", "r07-ignis-token")
    monkeypatch.setenv("R07_CHRONOS_TOKEN", "r07-chronos-token")
    monkeypatch.setenv("R07_BRIDGE_TOKEN", "r07-bridge-token")
    if dashboard_token is None:
        monkeypatch.delenv(DASHBOARD_TOKEN_ENV, raising=False)
    else:
        monkeypatch.setenv(DASHBOARD_TOKEN_ENV, dashboard_token)
    if overlay_token is None:
        monkeypatch.delenv(OVERLAY_TOKEN_ENV, raising=False)
    else:
        monkeypatch.setenv(OVERLAY_TOKEN_ENV, overlay_token)

    config = HubConfig.model_validate(
        {
            "hub": {
                "host": "127.0.0.1",
                "port": 8730,
                "episodes_dir": str(tmp_path / f"episodes-{n}"),
                "data_dir": str(tmp_path / f"data-{n}"),
            },
            "bridge": {"url": "http://127.0.0.1:8723", "token_env": "R07_BRIDGE_TOKEN"},
            "game": {"dir": str(tmp_path / "game"), "stats_db": str(tmp_path / "stats.s3db")},
            "events": {"poll_interval_s": 60.0},
            "snapshots": {"every_years": 25, "keep": 12, "pre_destructive": True},
            "obs": {"enabled": False, "url": "ws://127.0.0.1:4455", "password_env": "OBS_PASSWORD"},
            "tts": {"engine": "kokoro", "live_playback": False},
            "images": {"backend": "local_file"},
        }
    )
    app = build_app(config, episode_slug=f"r07-{n}", config_dir=cfg_dir)
    app.container.set("bridge_port", bridge)
    app.container.set("clock", FixedClock(WALL, rec=12.5))
    return app, cfg_dir


def _auth(token: str = DASHBOARD_TOKEN) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _client(app: HubApp) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app.http),
        base_url="http://test",
    )


def _read_decisions(app: HubApp) -> list[ActionRecord]:
    path = Path(app.container.get("episode").path) / "decisions.jsonl"
    if not path.is_file():
        return []
    return [
        ActionRecord.model_validate_json(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


# --- Service & Auth ---


def test_service_priority_and_route_registration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bridge: FakeBridgeClient
) -> None:
    assert human_service.PRIORITY == 23
    assert human_service.PRIORITY > api_service.PRIORITY
    app, _ = _build_hub(tmp_path, monkeypatch, bridge)
    paths = {route.path for route in app.http.routes}
    assert "/api/human/tools" in paths
    assert "/api/human/act" in paths


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("GET", "/api/human/tools", None),
        ("POST", "/api/human/act", {"tool": "world_overview", "args": {}}),
    ],
)
async def test_routes_return_503_when_dashboard_token_not_configured(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bridge: FakeBridgeClient,
    method: str,
    path: str,
    body: dict[str, Any] | None,
) -> None:
    app, _ = _build_hub(tmp_path, monkeypatch, bridge, dashboard_token=None)
    async with _client(app) as client:
        resp = await client.request(method, path, json=body, headers=_auth("anything"))
    assert resp.status_code == 503
    assert resp.headers.get("cache-control") == "no-store"
    assert resp.json() == {
        "error": {"code": "UNAUTHORIZED", "message": "AIGOD_DASHBOARD_TOKEN is not set"}
    }


async def test_tools_returns_503_when_human_identity_is_none(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bridge: FakeBridgeClient,
) -> None:
    app, _ = _build_hub(tmp_path, monkeypatch, bridge)
    registry = app.container.get("god_registry")
    monkeypatch.setattr(registry, "human_identity", lambda: None)
    async with _client(app) as client:
        resp = await client.get("/api/human/tools", headers=_auth())
    assert resp.status_code == 503
    assert resp.json() == {
        "error": {"code": "UNAUTHORIZED", "message": "AIGOD_DASHBOARD_TOKEN is not set"}
    }


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("GET", "/api/human/tools", None),
        ("POST", "/api/human/act", {"tool": "world_overview", "args": {}}),
    ],
)
@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer wrong-token"},
        {"Authorization": f"Bearer {OVERLAY_TOKEN}"},
        {"Authorization": f"Basic {DASHBOARD_TOKEN}"},
    ],
)
async def test_routes_return_401_without_valid_dashboard_token(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bridge: FakeBridgeClient,
    method: str,
    path: str,
    body: dict[str, Any] | None,
    headers: dict[str, str],
) -> None:
    app, _ = _build_hub(tmp_path, monkeypatch, bridge)
    async with _client(app) as client:
        resp = await client.request(method, path, json=body, headers=headers)
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "UNAUTHORIZED"


# --- GET /api/human/tools ---


async def test_tools_lists_only_human_tools_sorted_with_input_schema(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bridge: FakeBridgeClient
) -> None:
    app, _ = _build_hub(tmp_path, monkeypatch, bridge)
    god_registry = app.container.get("god_registry")
    tool_registry = app.container.get("tool_registry")
    human = god_registry.human_identity()
    assert human is not None

    expected_specs = sorted(
        tool_registry.list_for(human),
        key=lambda spec: (spec.group, spec.name),
    )

    async with _client(app) as client:
        resp = await client.get("/api/human/tools", headers=_auth())

    assert resp.status_code == 200
    assert resp.headers.get("cache-control") == "no-store"
    tools = resp.json()["tools"]
    assert [(t["group"], t["name"]) for t in tools] == [(s.group, s.name) for s in expected_specs]
    returned_names = {t["name"] for t in tools}
    assert "request_time_change" not in returned_names
    assert "create_character" not in returned_names
    assert "cast" in returned_names
    assert "world_overview" in returned_names

    for item, spec in zip(tools, expected_specs, strict=True):
        assert set(item) == {
            "name",
            "group",
            "description",
            "acting",
            "price_key",
            "input_schema",
        }
        assert item["description"] == spec.description
        assert item["acting"] is spec.acting
        assert item["price_key"] == spec.price_key
        assert item["input_schema"] == spec.input_schema()


async def test_tools_group_filter_and_unknown_group(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bridge: FakeBridgeClient
) -> None:
    app, _ = _build_hub(tmp_path, monkeypatch, bridge)
    async with _client(app) as client:
        all_resp = await client.get("/api/human/tools?group=", headers=_auth())
        obs_resp = await client.get("/api/human/tools?group=observe", headers=_auth())
        unknown_resp = await client.get("/api/human/tools?group=does_not_exist", headers=_auth())

    assert all_resp.status_code == 200
    assert obs_resp.status_code == 200
    assert unknown_resp.status_code == 200

    all_tools = all_resp.json()["tools"]
    obs_tools = obs_resp.json()["tools"]
    assert len(all_tools) > len(obs_tools) > 0
    assert all(t["group"] == "observe" for t in obs_tools)
    assert [t["name"] for t in obs_tools] == sorted(t["name"] for t in obs_tools)
    assert unknown_resp.json() == {"tools": []}


# --- POST /api/human/act ---


async def test_act_free_tool_succeeds_and_logs_action_record_via_dashboard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bridge: FakeBridgeClient
) -> None:
    app, _ = _build_hub(tmp_path, monkeypatch, bridge)
    tool_registry = app.container.get("tool_registry")

    async def free_handler(_ctx: Any, _args: BaseModel) -> ToolResult:
        return ToolResult({"status": "ok"})

    tool_registry.add(
        ToolSpec(
            name="r07_free_act",
            group="act",
            description="Free acting test tool.",
            params=EmptyArgs,
            roles=frozenset({Role.human}),
            acting=True,
            price_key=None,
            handler=free_handler,
        )
    )

    async with _client(app) as client:
        obs_resp = await client.post(
            "/api/human/act",
            json={"tool": "world_overview"},
            headers=_auth(),
        )
        act_resp = await client.post(
            "/api/human/act",
            json={"tool": "r07_free_act", "args": {"intent": "free check"}},
            headers=_auth(),
        )

    assert obs_resp.status_code == 200
    obs_body = obs_resp.json()
    assert obs_body["ok"] is True
    assert obs_body["tool"] == "world_overview"
    assert obs_body["image_count"] == 0
    assert isinstance(obs_body["result"], dict)

    assert act_resp.status_code == 200
    assert act_resp.json() == {
        "ok": True,
        "tool": "r07_free_act",
        "result": {"status": "ok", "mana_left": 0},
        "image_count": 0,
    }

    records = _read_decisions(app)
    assert len(records) == 1
    assert records[0].god_id == "human"
    assert records[0].role == Role.human
    assert records[0].tool == "r07_free_act"
    assert records[0].via == Via.dashboard
    assert records[0].intent == "free check"
    assert records[0].cost == 0
    assert records[0].ok is True


async def test_act_acting_tool_runs_pipeline_and_publishes_god_action(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bridge: FakeBridgeClient
) -> None:
    app, _ = _build_hub(tmp_path, monkeypatch, bridge)
    bus = app.container.get("event_bus")

    async with bus.subscribe(lambda e: e.type == "god_action") as sub:
        async with _client(app) as client:
            resp = await client.post(
                "/api/human/act",
                json={
                    "tool": "cast",
                    "args": {"power_id": "bless", "x": 12, "y": 15, "intent": "bless city"},
                },
                headers=_auth(),
            )
        published = await sub.__anext__()

    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["tool"] == "cast"
    assert body["image_count"] == 0

    assert published.type == "god_action"
    assert published.caused_by == "human"
    assert published.params["tool"] == "cast"

    records = _read_decisions(app)
    assert len(records) == 1
    assert records[0].god_id == "human"
    assert records[0].via == Via.dashboard
    assert records[0].intent == "bless city"


async def test_act_human_uses_mana_false_charges_no_mana(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bridge: FakeBridgeClient
) -> None:
    app, _ = _build_hub(tmp_path, monkeypatch, bridge)
    ledger: ManaLedger = app.container.get("mana_ledger")

    async with _client(app) as client:
        resp = await client.post(
            "/api/human/act",
            json={"tool": "cast", "args": {"power_id": "bless", "x": 10, "y": 10}},
            headers=_auth(),
        )

    assert resp.status_code == 200
    assert resp.json()["result"]["mana_left"] == 0
    assert await ledger.balance("human") == 0
    records = _read_decisions(app)
    assert records[0].cost == 0


async def test_act_human_uses_mana_true_charges_human_pool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bridge: FakeBridgeClient
) -> None:
    app, cfg_dir = _build_hub(tmp_path, monkeypatch, bridge)
    balance = load_balance(cfg_dir / "balance.toml")
    episode = app.container.get("episode")
    human_pool = ManaPool(start=100, max=200, regen_per_year=10)
    ledger = ManaLedger(
        balance,
        app.container.get("god_registry"),
        writer=JsonlWriter(Path(episode.path) / MANA_LOG_NAME),
        bus=app.container.get("event_bus"),
        clock=app.container.get("clock"),
        human_uses_mana=True,
        human_pool=human_pool,
    )
    app.container.set("mana_ledger", ledger)

    async with _client(app) as client:
        resp = await client.post(
            "/api/human/act",
            json={"tool": "cast", "args": {"power_id": "bless", "x": 10, "y": 10}},
            headers=_auth(),
        )

    assert resp.status_code == 200
    # bless is tier "minor" = 5 in BALANCE_TOML
    assert resp.json()["result"]["mana_left"] == 95
    assert await ledger.balance("human") == 95
    records = _read_decisions(app)
    assert records[0].cost == 5
    assert records[0].mana_after == 95


@pytest.mark.parametrize(
    "raw_body",
    [
        b"not-json",
        b"[]",
        b"null",
        b'"text"',
        b"123",
        json.dumps({}).encode(),
        json.dumps({"tool": ""}).encode(),
        json.dumps({"tool": "   "}).encode(),
        json.dumps({"tool": "x" * 65}).encode(),
        json.dumps({"tool": "world_overview", "unknown_key": 1}).encode(),
        json.dumps({"tool": "world_overview", "args": "not-an-object"}).encode(),
        json.dumps({"tool": "world_overview", "args": None}).encode(),
    ],
)
async def test_act_bad_body_returns_400_bad_args(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bridge: FakeBridgeClient,
    raw_body: bytes,
) -> None:
    app, _ = _build_hub(tmp_path, monkeypatch, bridge)
    async with _client(app) as client:
        resp = await client.post(
            "/api/human/act",
            content=raw_body,
            headers={**_auth(), "Content-Type": "application/json"},
        )
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "BAD_ARGS"


async def test_act_bad_tool_args_returns_400_bad_args(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bridge: FakeBridgeClient
) -> None:
    app, _ = _build_hub(tmp_path, monkeypatch, bridge)
    async with _client(app) as client:
        resp = await client.post(
            "/api/human/act",
            json={"tool": "cast", "args": {"power_id": "bless"}},
            headers=_auth(),
        )
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "BAD_ARGS"


async def test_act_unknown_tool_returns_404_not_found(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bridge: FakeBridgeClient
) -> None:
    app, _ = _build_hub(tmp_path, monkeypatch, bridge)
    async with _client(app) as client:
        resp = await client.post(
            "/api/human/act",
            json={"tool": "no_such_tool", "args": {}},
            headers=_auth(),
        )
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "NOT_FOUND"


async def test_act_forbidden_role_returns_403(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bridge: FakeBridgeClient
) -> None:
    app, _ = _build_hub(tmp_path, monkeypatch, bridge)
    async with _client(app) as client:
        resp = await client.post(
            "/api/human/act",
            json={"tool": "request_time_change", "args": {"action": "pause"}},
            headers=_auth(),
        )
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "FORBIDDEN_ROLE"


async def test_act_game_rejected_returns_409(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bridge: FakeBridgeClient,
) -> None:
    app, _ = _build_hub(tmp_path, monkeypatch, bridge)
    async with _client(app) as client:
        resp = await client.post(
            "/api/human/act",
            json={
                "tool": "set_law",
                "args": {"law_id": "world_law_cursed_world", "enabled": False},
            },
            headers=_auth(),
        )
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "GAME_REJECTED"


async def test_act_bridge_unavailable_returns_503(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, _ = _build_hub(tmp_path, monkeypatch, FailingBridge(HubErrorCode.BRIDGE_UNAVAILABLE))
    async with _client(app) as client:
        resp = await client.post(
            "/api/human/act",
            json={"tool": "world_overview", "args": {}},
            headers=_auth(),
        )
    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "BRIDGE_UNAVAILABLE"


async def test_act_insufficient_mana_returns_409(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bridge: FakeBridgeClient
) -> None:
    app, cfg_dir = _build_hub(tmp_path, monkeypatch, bridge)
    balance = load_balance(cfg_dir / "balance.toml")
    episode = app.container.get("episode")
    ledger = ManaLedger(
        balance,
        app.container.get("god_registry"),
        writer=JsonlWriter(Path(episode.path) / MANA_LOG_NAME),
        human_uses_mana=True,
        human_pool=ManaPool(start=2, max=200, regen_per_year=10),
    )
    app.container.set("mana_ledger", ledger)

    async with _client(app) as client:
        resp = await client.post(
            "/api/human/act",
            json={"tool": "cast", "args": {"power_id": "bless", "x": 10, "y": 10}},
            headers=_auth(),
        )

    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "INSUFFICIENT_MANA"


@pytest.mark.parametrize(
    ("code", "expected_status"),
    [
        (HubErrorCode.NOT_YOUR_TURN, 409),
        (HubErrorCode.COOLDOWN, 409),
        (HubErrorCode.BUDGET_EXCEEDED, 409),
        (HubErrorCode.RATE_LIMITED, 429),
    ],
)
async def test_act_additional_hub_error_status_mapping(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bridge: FakeBridgeClient,
    code: HubErrorCode,
    expected_status: int,
) -> None:
    app, _ = _build_hub(tmp_path, monkeypatch, bridge)
    tool_registry = app.container.get("tool_registry")

    async def fail_handler(_ctx: Any, _args: BaseModel) -> ToolResult:
        raise HubError(code, "simulated failure")

    tool_registry.add(
        ToolSpec(
            name=f"r07_fail_{code.value.lower()}",
            group="observe",
            description="Error mapping test tool.",
            params=EmptyArgs,
            roles=frozenset({Role.human}),
            acting=False,
            price_key=None,
            handler=fail_handler,
        )
    )

    async with _client(app) as client:
        resp = await client.post(
            "/api/human/act",
            json={"tool": f"r07_fail_{code.value.lower()}"},
            headers=_auth(),
        )

    assert resp.status_code == expected_status
    assert resp.json() == {"error": {"code": code.value, "message": "simulated failure"}}


async def test_act_unexpected_exception_returns_500_without_traceback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bridge: FakeBridgeClient
) -> None:
    app, _ = _build_hub(tmp_path, monkeypatch, bridge)
    tool_registry = app.container.get("tool_registry")

    async def crash_handler(_ctx: Any, _args: BaseModel) -> ToolResult:
        raise RuntimeError("secret-internal-detail")

    tool_registry.add(
        ToolSpec(
            name="r07_crash_tool",
            group="observe",
            description="Crash test tool.",
            params=EmptyArgs,
            roles=frozenset({Role.human}),
            acting=False,
            price_key=None,
            handler=crash_handler,
        )
    )

    async with _client(app) as client:
        resp1 = await client.post(
            "/api/human/act",
            json={"tool": "r07_crash_tool"},
            headers=_auth(),
        )

    pipeline = app.container.get("tool_pipeline")

    async def pipeline_crash(*_args: Any, **_kwargs: Any) -> ToolResult:
        raise RuntimeError("pipeline-boom-secret")

    monkeypatch.setattr(pipeline, "call", pipeline_crash)

    async with _client(app) as client:
        resp2 = await client.post(
            "/api/human/act",
            json={"tool": "world_overview"},
            headers=_auth(),
        )

    for resp, secret in ((resp1, "secret-internal-detail"), (resp2, "pipeline-boom-secret")):
        assert resp.status_code == 500
        assert resp.json()["error"]["code"] == "INTERNAL"
        assert "Traceback" not in resp.text
        assert "RuntimeError" not in resp.text
        assert secret not in resp.text


async def test_act_images_are_counted_not_returned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bridge: FakeBridgeClient
) -> None:
    app, _ = _build_hub(tmp_path, monkeypatch, bridge)
    tool_registry = app.container.get("tool_registry")

    async def image_handler(_ctx: Any, _args: BaseModel) -> ToolResult:
        return ToolResult(
            {"caption": "world"},
            images=[b"FAKE_PNG_ONE", b"FAKE_PNG_TWO"],
        )

    tool_registry.add(
        ToolSpec(
            name="r07_img_tool",
            group="observe",
            description="Image test tool.",
            params=EmptyArgs,
            roles=frozenset({Role.human}),
            acting=False,
            price_key=None,
            handler=image_handler,
        )
    )

    async with _client(app) as client:
        look_resp = await client.post(
            "/api/human/act",
            json={"tool": "look"},
            headers=_auth(),
        )
        custom_resp = await client.post(
            "/api/human/act",
            json={"tool": "r07_img_tool"},
            headers=_auth(),
        )

    assert look_resp.status_code == 200
    look_body = look_resp.json()
    assert look_body["ok"] is True
    assert look_body["image_count"] == 1
    assert "images" not in look_body

    assert custom_resp.status_code == 200
    assert custom_resp.json() == {
        "ok": True,
        "tool": "r07_img_tool",
        "result": {"caption": "world"},
        "image_count": 2,
    }
    assert "FAKE_PNG" not in custom_resp.text
