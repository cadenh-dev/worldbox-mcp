"""Dashboard REST API and static serving tests (o06-dashboard)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from itertools import count
from pathlib import Path
from typing import Any

import pytest
from fakes.client import FakeBridgeClient
from fakes.fake_world import FakeWorld
from starlette.testclient import TestClient

from aigod.contracts.common import Role
from aigod.contracts.config import HubConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Attribution, Event, EventSource
from aigod.contracts.logs import ActionRecord, Via
from aigod.contracts.studio import CharacterSheet
from aigod.core.app import HubApp, build_app
from aigod.core.testing import FixedClock, write_test_importance
from aigod.overlay.tokens import DASHBOARD_TOKEN_ENV, OVERLAY_TOKEN_ENV

WALL = datetime(2026, 12, 4, 15, 0, 0, tzinfo=UTC)
DASHBOARD_TOKEN = "o06-dashboard-token"
OVERLAY_TOKEN = "o06-overlay-token"
_COUNTER = count(1)

GODS_TOML = """\
[[god]]
id = "ignis"
role = "god"
token_env = "O06_IGNIS_TOKEN"
patron_kingdom = 1
persona = "trickster"
mana = { start = 120, max = 300, regen_per_year = 10 }

[god.runner]
enabled = true
routine_model = "deepseek:deepseek-chat"
major_model = "deepseek:deepseek-chat"
budget_usd = 2.5
think_every_s = 20

[[god]]
id = "mira"
role = "god"
token_env = "O06_MIRA_TOKEN"
persona = "gardener"
mana = { start = 80, max = 200, regen_per_year = 5 }

[[god]]
id = "chronos"
role = "narrator"
token_env = "O06_CHRONOS_TOKEN"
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


def _build_hub(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bridge: Any,
    *,
    dashboard_token: str | None = DASHBOARD_TOKEN,
    overlay_token: str | None = OVERLAY_TOKEN,
    gods_toml: str = GODS_TOML,
    with_balance: bool = True,
) -> HubApp:
    n = next(_COUNTER)
    cfg_dir = tmp_path / f"config-{n}"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "gods.toml").write_text(gods_toml, encoding="utf-8")
    if with_balance:
        (cfg_dir / "balance.toml").write_text(BALANCE_TOML, encoding="utf-8")
    write_test_importance(cfg_dir)

    monkeypatch.setenv("O06_IGNIS_TOKEN", "o06-ignis-token")
    monkeypatch.setenv("O06_MIRA_TOKEN", "o06-mira-token")
    monkeypatch.setenv("O06_CHRONOS_TOKEN", "o06-chronos-token")
    monkeypatch.setenv("O06_BRIDGE_TOKEN", "o06-bridge-token")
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
            "bridge": {"url": "http://127.0.0.1:8723", "token_env": "O06_BRIDGE_TOKEN"},
            "game": {"dir": str(tmp_path / "game"), "stats_db": str(tmp_path / "stats.s3db")},
            "events": {"poll_interval_s": 60.0},
            "snapshots": {"every_years": 25, "keep": 12, "pre_destructive": True},
            "obs": {"enabled": False, "url": "ws://127.0.0.1:4455", "password_env": "OBS_PASSWORD"},
            "tts": {"engine": "kokoro", "live_playback": False},
            "images": {"backend": "local_file"},
        }
    )
    app = build_app(config, episode_slug=f"o06-{n}", config_dir=cfg_dir)
    app.container.set("bridge_port", bridge)
    app.container.set("clock", FixedClock(WALL, rec=12.5))
    return app


def _auth(token: str = DASHBOARD_TOKEN) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _write_sheet(data_dir: Path, god_id: str, name: str, color_hex: str) -> None:
    folder = data_dir / "gods" / god_id
    folder.mkdir(parents=True, exist_ok=True)
    sheet = CharacterSheet(
        god_id=god_id,
        name=name,
        title="The First Flame",
        domain="fire",
        personality="bold",
        appearance_prompt="flame deity",
        color_hex=color_hex,
        voice={"engine": "kokoro", "voice_id": "am_adam", "speed": 1.0, "pitch": 0.0},
        catchphrases=["Burn bright."],
        portraits={},
        created_with={"image_backend": "local_file", "model": "test"},
        version=1,
    )
    (folder / "character.json").write_text(sheet.model_dump_json(), encoding="utf-8")


def _make_event(seq: int, year: int, text: str = "something happened") -> Event:
    return Event(
        seq=seq,
        type="king_killed",
        source=EventSource.game,
        year=year,
        game_time=float(year * 10),
        wall_time=WALL + timedelta(seconds=seq),
        rec_time=float(seq),
        x=10,
        y=20,
        kingdom_ids=[1],
        actor_ids=[2],
        text=text,
        params={},
        caused_by="ignis",
        attribution=Attribution.direct,
        importance=70,
    )


def _make_action(
    seq: int,
    god_id: str,
    *,
    role: Role = Role.god,
    tokens_in: int | None = None,
    tokens_out: int | None = None,
    usd: float | None = None,
) -> ActionRecord:
    return ActionRecord(
        seq=seq,
        god_id=god_id,
        role=role,
        tool="cast",
        args={"power_id": "bless"},
        intent="test",
        ok=True,
        error_code=None,
        cost=5,
        mana_after=100,
        year=10,
        wall_time=WALL + timedelta(seconds=seq),
        rec_time=float(seq),
        latency_ms=12,
        via=Via.runner,
        model="deepseek:deepseek-chat",
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        usd=usd,
    )


class FailingBridge:
    """Bridge port double whose calls fail with a HubError."""

    def __init__(self, code: HubErrorCode = HubErrorCode.BRIDGE_UNAVAILABLE) -> None:
        self.code = code

    async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        del name, args
        raise HubError(self.code, "bridge unreachable")

    async def health(self) -> dict[str, Any]:
        raise HubError(self.code, "bridge unreachable")


# --- Auth tests ---


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("GET", "/api/state", None),
        ("GET", "/api/events", None),
        ("GET", "/api/decisions", None),
        ("GET", "/api/costs", None),
        ("GET", "/api/time_requests", None),
        ("POST", "/api/control", {"action": "pause"}),
    ],
)
def test_auth_without_configured_token_returns_503(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bridge: FakeBridgeClient,
    method: str,
    path: str,
    body: dict[str, Any] | None,
) -> None:
    app = _build_hub(tmp_path, monkeypatch, bridge, dashboard_token=None)
    with TestClient(app.http) as client:
        resp = client.request(method, path, json=body, headers=_auth("anything"))
    assert resp.status_code == 503
    assert resp.json() == {
        "error": {"code": "UNAUTHORIZED", "message": "AIGOD_DASHBOARD_TOKEN is not set"}
    }


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer wrong-token"},
        {"Authorization": f"Bearer {OVERLAY_TOKEN}"},
        {"Authorization": f"Basic {DASHBOARD_TOKEN}"},
    ],
)
def test_auth_rejects_missing_wrong_or_overlay_token(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bridge: FakeBridgeClient,
    headers: dict[str, str],
) -> None:
    app = _build_hub(tmp_path, monkeypatch, bridge)
    with TestClient(app.http) as client:
        resp = client.get("/api/state", headers=headers)
        query_only = client.get(f"/api/state?token={DASHBOARD_TOKEN}")
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "UNAUTHORIZED"
    assert query_only.status_code == 401


def test_auth_accepts_dashboard_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bridge: FakeBridgeClient
) -> None:
    app = _build_hub(tmp_path, monkeypatch, bridge)
    with TestClient(app.http) as client:
        resp = client.get("/api/state", headers=_auth())
    assert resp.status_code == 200


# --- /api/state tests ---


def test_state_includes_disabled_god_sheet_fallback_narrator_mana_and_time(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bridge: FakeBridgeClient,
    fake_world: FakeWorld,
) -> None:
    fake_world.year = 42
    fake_world.game_time = 420.5
    fake_world.paused = True
    fake_world.speed_id = "x5"
    fake_world.age_id = "age_chaos"

    app = _build_hub(tmp_path, monkeypatch, bridge)
    _write_sheet(Path(app.config.hub.data_dir), "ignis", "Ignis Prime", "#E8572A")
    app.container.get("god_registry").disable("mira")

    with TestClient(app.http) as client:
        resp = client.get("/api/state", headers=_auth())

    assert resp.status_code == 200
    body = resp.json()
    by_id = {god["god_id"]: god for god in body["gods"]}
    assert set(by_id) == {"ignis", "mira", "chronos"}

    assert by_id["ignis"]["name"] == "Ignis Prime"
    assert by_id["ignis"]["color_hex"] == "#E8572A"
    assert by_id["ignis"]["mana"] == 120
    assert by_id["ignis"]["mana_max"] == 300
    assert by_id["ignis"]["patron_kingdom_id"] == 1
    assert by_id["ignis"]["enabled"] is True

    assert by_id["mira"]["name"] == "mira"
    assert by_id["mira"]["color_hex"] == "#888888"
    assert by_id["mira"]["mana"] == 80
    assert by_id["mira"]["mana_max"] == 200
    assert by_id["mira"]["enabled"] is False

    assert by_id["chronos"]["role"] == "narrator"
    assert by_id["chronos"]["mana"] == 0
    assert by_id["chronos"]["mana_max"] == 0

    assert body["time"]["year"] == 42
    assert body["time"]["game_time"] == 420.5
    assert body["time"]["paused"] is True
    assert body["time"]["speed_id"] == "x5"
    assert body["time"]["age_id"] == "age_chaos"
    assert body["time"]["rec_time"] == 12.5
    assert body["episode"]["episode_id"] == app.container.get("episode").record.episode_id


@pytest.mark.asyncio
async def test_state_time_falls_back_when_bridge_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _build_hub(tmp_path, monkeypatch, FailingBridge())
    bus = app.container.get("event_bus")

    # Empty events (or only year-0 hub events) -> year 0 (unknown) and paused False.
    with TestClient(app.http) as client:
        empty_resp = client.get("/api/state", headers=_auth())
        assert empty_resp.status_code == 200
        assert empty_resp.json()["time"]["year"] == 0
        assert empty_resp.json()["time"]["paused"] is False

        # With events -> newest known year, paused False.
        await bus.publish(_make_event(1, 15))
        await bus.publish(_make_event(2, 77))
        await bus.publish(_make_event(3, 0))
        resp = client.get("/api/state", headers=_auth())

    assert resp.status_code == 200
    time_data = resp.json()["time"]
    assert time_data["year"] == 77
    assert time_data["game_time"] == 770.0
    assert time_data["paused"] is False
    assert time_data["speed_id"] is None
    assert time_data["age_id"] is None


# --- /api/events and /api/decisions paging tests ---


def test_events_paging_oldest_first_and_bounds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bridge: FakeBridgeClient
) -> None:
    app = _build_hub(tmp_path, monkeypatch, bridge)
    bus = app.container.get("event_bus")

    async def publish_five() -> None:
        for i in range(1, 6):
            await bus.publish(_make_event(i, 10 + i, f"ev-{i}"))

    with TestClient(app.http) as client:
        client.get("/healthz")
        existing = client.get("/api/events?after=0&limit=500", headers=_auth()).json()["events"]
        base_seq = existing[-1]["seq"] if existing else 0
        client.portal.call(publish_five)

        page1 = client.get(f"/api/events?after={base_seq}&limit=2", headers=_auth())
        page2 = client.get(f"/api/events?after={base_seq + 2}&limit=2", headers=_auth())
        page3 = client.get(f"/api/events?after={base_seq + 4}&limit=2", headers=_auth())
        bad_after = client.get("/api/events?after=-1", headers=_auth())
        bad_limit_zero = client.get("/api/events?limit=0", headers=_auth())
        bad_limit_high = client.get("/api/events?limit=501", headers=_auth())
        bad_text = client.get("/api/events?after=abc", headers=_auth())

    assert page1.status_code == 200
    assert [e["seq"] for e in page1.json()["events"]] == [base_seq + 1, base_seq + 2]
    assert page1.json()["has_more"] is True

    assert page2.status_code == 200
    assert [e["seq"] for e in page2.json()["events"]] == [base_seq + 3, base_seq + 4]
    assert page2.json()["has_more"] is True

    assert page3.status_code == 200
    assert [e["seq"] for e in page3.json()["events"]] == [base_seq + 5]
    assert page3.json()["has_more"] is False

    for bad in (bad_after, bad_limit_zero, bad_limit_high, bad_text):
        assert bad.status_code == 400
        assert bad.json()["error"]["code"] == "BAD_ARGS"


@pytest.mark.asyncio
async def test_decisions_paging_oldest_first_and_bounds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bridge: FakeBridgeClient
) -> None:
    app = _build_hub(tmp_path, monkeypatch, bridge)
    log = app.container.get("decision_log")
    for seq in range(1, 6):
        await log.record(_make_action(seq, "ignis"))

    with TestClient(app.http) as client:
        page1 = client.get("/api/decisions?after=0&limit=3", headers=_auth())
        page2 = client.get("/api/decisions?after=3&limit=3", headers=_auth())
        bad = client.get("/api/decisions?limit=501", headers=_auth())

    assert page1.status_code == 200
    assert [d["seq"] for d in page1.json()["decisions"]] == [1, 2, 3]
    assert page1.json()["has_more"] is True

    assert page2.status_code == 200
    assert [d["seq"] for d in page2.json()["decisions"]] == [4, 5]
    assert page2.json()["has_more"] is False

    assert bad.status_code == 400
    assert bad.json()["error"]["code"] == "BAD_ARGS"


# --- /api/costs and /api/time_requests tests ---


@pytest.mark.asyncio
async def test_costs_sums_and_budget_usd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bridge: FakeBridgeClient
) -> None:
    app = _build_hub(tmp_path, monkeypatch, bridge)
    log = app.container.get("decision_log")
    await log.record(_make_action(1, "ignis", tokens_in=100, tokens_out=40, usd=0.012))
    await log.record(_make_action(2, "ignis", tokens_in=50, tokens_out=10, usd=0.008))
    await log.record(_make_action(3, "mira"))

    with TestClient(app.http) as client:
        resp = client.get("/api/costs", headers=_auth())

    assert resp.status_code == 200
    by_id = {row["god_id"]: row for row in resp.json()["costs"]}
    assert by_id["ignis"]["tokens_in"] == 150
    assert by_id["ignis"]["tokens_out"] == 50
    assert by_id["ignis"]["usd"] == pytest.approx(0.02)
    assert by_id["ignis"]["budget_usd"] == 2.5
    assert by_id["mira"] == {
        "god_id": "mira",
        "usd": 0.0,
        "tokens_in": 0,
        "tokens_out": 0,
        "budget_usd": None,
        "billing": "none",
        "tokens_cache_read": 0,
        "tokens_cache_write": 0,
        "wakes": None,
        "wakes_unreported": 0,
        "notional_usd": None,
    }


@pytest.mark.asyncio
async def test_time_requests_lists_pending_oldest_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bridge: FakeBridgeClient
) -> None:
    app = _build_hub(tmp_path, monkeypatch, bridge)
    timectl = app.container.get("timectl")
    clock: FixedClock = app.container.get("clock")

    req1 = timectl.new_request(
        god_id="ignis", action="pause", speed_id=None, reason="need to think"
    )
    await timectl.enqueue(req1)
    clock.advance(5)
    req2 = timectl.new_request(
        god_id="mira", action="set_speed", speed_id="x10", reason="fast forward"
    )
    await timectl.enqueue(req2)

    with TestClient(app.http) as client:
        resp = client.get("/api/time_requests", headers=_auth())

    assert resp.status_code == 200
    items = resp.json()["requests"]
    assert [item["request_id"] for item in items] == [req1.request_id, req2.request_id]
    assert items[0]["action"] == "pause"
    assert items[0]["reason"] == "need to think"
    assert items[1]["action"] == "speed"
    assert items[1]["speed_id"] == "x10"


# --- /api/control tests ---


@pytest.mark.asyncio
async def test_control_actions_and_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bridge: FakeBridgeClient,
    fake_world: FakeWorld,
) -> None:
    app = _build_hub(tmp_path, monkeypatch, bridge)
    timectl = app.container.get("timectl")
    registry = app.container.get("god_registry")

    # Record calls on timectl.apply_direct and resolve to verify `by="human"`.
    calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []
    orig_apply = timectl.apply_direct
    orig_resolve = timectl.resolve

    async def spy_apply(*args: Any, **kwargs: Any) -> dict[str, Any]:
        calls.append(("apply_direct", args, kwargs))
        return await orig_apply(*args, **kwargs)

    async def spy_resolve(*args: Any, **kwargs: Any) -> None:
        calls.append(("resolve", args, kwargs))
        await orig_resolve(*args, **kwargs)

    monkeypatch.setattr(timectl, "apply_direct", spy_apply)
    monkeypatch.setattr(timectl, "resolve", spy_resolve)

    req_approve = timectl.new_request(
        god_id="ignis", action="set_speed", speed_id="x20", reason=None
    )
    await timectl.enqueue(req_approve)
    req_reject = timectl.new_request(god_id="mira", action="set_speed", speed_id="x40", reason=None)
    await timectl.enqueue(req_reject)

    with TestClient(app.http) as client:
        r_pause = client.post("/api/control", json={"action": "pause"}, headers=_auth())
        assert r_pause.status_code == 200
        assert r_pause.json()["ok"] is True
        assert fake_world.paused is True

        r_resume = client.post("/api/control", json={"action": "resume"}, headers=_auth())
        assert r_resume.status_code == 200
        assert fake_world.paused is False

        r_speed = client.post(
            "/api/control", json={"action": "speed", "speed_id": "x10"}, headers=_auth()
        )
        assert r_speed.status_code == 200
        assert fake_world.speed_id == "x10"

        r_kill = client.post(
            "/api/control", json={"action": "kill_god", "god_id": "ignis"}, headers=_auth()
        )
        assert r_kill.status_code == 200
        assert not registry.is_enabled("ignis")

        r_revive = client.post(
            "/api/control", json={"action": "revive_god", "god_id": "ignis"}, headers=_auth()
        )
        assert r_revive.status_code == 200
        assert registry.is_enabled("ignis")

        r_approve = client.post(
            "/api/control",
            json={"action": "approve", "request_id": req_approve.request_id},
            headers=_auth(),
        )
        assert r_approve.status_code == 200
        assert fake_world.speed_id == "x20"

        r_reject = client.post(
            "/api/control",
            json={"action": "reject", "request_id": req_reject.request_id},
            headers=_auth(),
        )
        assert r_reject.status_code == 200
        assert timectl.pending() == []

        # Error cases
        r_kill_human = client.post(
            "/api/control", json={"action": "kill_god", "god_id": "human"}, headers=_auth()
        )
        assert r_kill_human.status_code == 400
        assert r_kill_human.json()["error"]["code"] == "BAD_ARGS"

        r_unknown_god = client.post(
            "/api/control", json={"action": "kill_god", "god_id": "nobody"}, headers=_auth()
        )
        assert r_unknown_god.status_code == 404
        assert r_unknown_god.json()["error"]["code"] == "NOT_FOUND"

        r_unknown_revive = client.post(
            "/api/control", json={"action": "revive_god", "god_id": "nobody"}, headers=_auth()
        )
        assert r_unknown_revive.status_code == 404

        r_unknown_req = client.post(
            "/api/control", json={"action": "approve", "request_id": "missing"}, headers=_auth()
        )
        assert r_unknown_req.status_code == 404
        assert r_unknown_req.json()["error"]["code"] == "NOT_FOUND"

        r_bad_body = client.post(
            "/api/control", json={"action": "pause", "extra": 1}, headers=_auth()
        )
        assert r_bad_body.status_code == 400
        assert r_bad_body.json()["error"]["code"] == "BAD_ARGS"

        r_bad_json = client.post("/api/control", content="{bad", headers=_auth())
        assert r_bad_json.status_code == 400
        assert r_bad_json.json()["error"]["code"] == "BAD_ARGS"

        r_bad_speed = client.post(
            "/api/control", json={"action": "speed", "speed_id": "warp"}, headers=_auth()
        )
        assert r_bad_speed.status_code == 400
        assert r_bad_speed.json()["error"]["code"] == "BAD_ARGS"

    assert calls[:5] == [
        ("apply_direct", ("pause", None), {"by": "human"}),
        ("apply_direct", ("resume", None), {"by": "human"}),
        ("apply_direct", ("set_speed", "x10"), {"by": "human"}),
        ("resolve", (req_approve.request_id, True), {"by": "human"}),
        ("resolve", (req_reject.request_id, False), {"by": "human"}),
    ]


def test_control_maps_bridge_unavailable_and_game_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    down_app = _build_hub(tmp_path, monkeypatch, FailingBridge(HubErrorCode.BRIDGE_UNAVAILABLE))
    with TestClient(down_app.http) as client:
        r_down = client.post("/api/control", json={"action": "pause"}, headers=_auth())
    assert r_down.status_code == 503
    assert r_down.json()["error"]["code"] == "BRIDGE_UNAVAILABLE"

    rejected_app = _build_hub(tmp_path, monkeypatch, FailingBridge(HubErrorCode.GAME_REJECTED))
    with TestClient(rejected_app.http) as client:
        r_rej = client.post("/api/control", json={"action": "pause"}, headers=_auth())
    assert r_rej.status_code == 409
    assert r_rej.json()["error"]["code"] == "GAME_REJECTED"


# --- Static dashboard serving tests ---


def test_dashboard_static_files_served(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bridge: FakeBridgeClient
) -> None:
    app = _build_hub(tmp_path, monkeypatch, bridge)
    with TestClient(app.http) as client:
        html = client.get("/dashboard/")
        js = client.get("/dashboard/dashboard.js")
        css = client.get("/dashboard/dashboard.css")

    assert html.status_code == 200
    assert "./dashboard.css" in html.text
    assert "./dashboard.js" in html.text
    assert "http://" not in html.text
    assert "https://" not in html.text
    for speed_id in ("slow_mo", "x1", "x2", "x3", "x4", "x5", "x10", "x15", "x20", "x40"):
        assert f'value="{speed_id}"' in html.text

    assert js.status_code == 200
    assert "../shared/ws.js" in js.text
    assert css.status_code == 200
    assert json.dumps("ok")
