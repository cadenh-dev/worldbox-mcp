"""x18: `GET /api/costs` billing, harness tokens and wakes; the dashboard cost panel."""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from itertools import count
from pathlib import Path
from typing import Any

import pytest
from fakes.client import FakeBridgeClient
from starlette.testclient import TestClient

from aigod.contracts.api import ApiCost
from aigod.contracts.common import Role
from aigod.contracts.config import HubConfig
from aigod.contracts.logs import ActionRecord, Via
from aigod.core.app import HubApp, build_app
from aigod.core.testing import FixedClock, write_test_importance
from aigod.overlay.tokens import DASHBOARD_TOKEN_ENV, OVERLAY_TOKEN_ENV
from aigod.runner.harness_usage import HarnessUsageLog, HarnessUsageRecord, parse_claude_result

WALL = datetime(2026, 12, 6, 15, 0, 0, tzinfo=UTC)
DASHBOARD_TOKEN = "x18-dashboard-token"
OVERLAY_TOKEN = "x18-overlay-token"
REPO_ROOT = Path(__file__).resolve().parents[3]
DASHBOARD = REPO_ROOT / "overlay" / "dashboard"
_COUNTER = count(1)

GODS_TOML = """\
[[god]]
id = "ignis"
role = "god"
token_env = "X18_IGNIS_TOKEN"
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
token_env = "X18_MIRA_TOKEN"
persona = "gardener"
mana = { start = 80, max = 200, regen_per_year = 5 }

[god.runner]
enabled = true
mode = "cli_mcp"
routine_model = "claude-cli:sonnet"
major_model = "claude-cli:opus"
think_every_s = 20
max_calls_per_episode = 4

[[god]]
id = "umbra"
role = "god"
token_env = "X18_UMBRA_TOKEN"
persona = "shadow"
mana = { start = 60, max = 200, regen_per_year = 5 }

[god.runner]
enabled = true
mode = "mcp_external"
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


def build_hub(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bridge: Any, *, gods_toml: str = GODS_TOML
) -> HubApp:
    n = next(_COUNTER)
    cfg_dir = tmp_path / f"config-{n}"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "gods.toml").write_text(gods_toml, encoding="utf-8")
    (cfg_dir / "balance.toml").write_text(BALANCE_TOML, encoding="utf-8")
    write_test_importance(cfg_dir)

    for name in ("IGNIS", "MIRA", "UMBRA"):
        monkeypatch.setenv(f"X18_{name}_TOKEN", f"x18-{name.lower()}-token")
    monkeypatch.setenv("X18_BRIDGE_TOKEN", "x18-bridge-token")
    monkeypatch.setenv(DASHBOARD_TOKEN_ENV, DASHBOARD_TOKEN)
    monkeypatch.delenv(OVERLAY_TOKEN_ENV, raising=False)

    config = HubConfig.model_validate(
        {
            "hub": {
                "host": "127.0.0.1",
                "port": 8730,
                "episodes_dir": str(tmp_path / f"episodes-{n}"),
                "data_dir": str(tmp_path / f"data-{n}"),
            },
            "bridge": {"url": "http://127.0.0.1:8723", "token_env": "X18_BRIDGE_TOKEN"},
            "game": {"dir": str(tmp_path / "game"), "stats_db": str(tmp_path / "stats.s3db")},
            "events": {"poll_interval_s": 60.0},
            "snapshots": {"every_years": 25, "keep": 12, "pre_destructive": True},
            "obs": {"enabled": False, "url": "ws://127.0.0.1:4455", "password_env": "OBS_PASSWORD"},
            "tts": {"engine": "kokoro", "live_playback": False},
            "images": {"backend": "local_file"},
        }
    )
    app = build_app(config, episode_slug=f"x18-{n}", config_dir=cfg_dir)
    app.container.set("bridge_port", bridge)
    app.container.set("clock", FixedClock(WALL, rec=12.5))
    return app


def auth() -> dict[str, str]:
    return {"Authorization": f"Bearer {DASHBOARD_TOKEN}"}


def make_action(
    seq: int,
    god_id: str,
    *,
    tokens_in: int | None = None,
    tokens_out: int | None = None,
    usd: float | None = None,
) -> ActionRecord:
    return ActionRecord(
        seq=seq,
        god_id=god_id,
        role=Role.god,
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


def harness_row(**fields: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "god_id": "mira",
        "model": "claude-cli:sonnet",
        "wall_time": "2026-12-06T14:59:00Z",
        "outcome": "ok",
        "reported": True,
        "tokens_in": 500,
        "tokens_out": 120,
        "tokens_cache_read": 300,
        "tokens_cache_write": 40,
        "num_turns": 2,
        "notional_usd": "0.01",
    }
    values.update(fields)
    return values


def write_harness_rows(app: HubApp, *rows: dict[str, Any]) -> None:
    log = HarnessUsageLog(app.container.get("episode").path / "harness_usage.jsonl")
    for fields in rows:
        log.append(HarnessUsageRecord.model_validate(fields))


def costs_of(client: TestClient) -> list[dict[str, Any]]:
    response = client.get("/api/costs", headers=auth())
    assert response.status_code == 200
    return response.json()["costs"]


# --- rows -----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_costs_rows_billing_tokens_wakes_notional_and_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bridge: FakeBridgeClient
) -> None:
    app = build_hub(tmp_path, monkeypatch, bridge)
    log = app.container.get("decision_log")
    await log.record(make_action(1, "ignis", tokens_in=100, tokens_out=40, usd=0.012))
    await log.record(make_action(2, "ignis", tokens_in=50, tokens_out=10, usd=0.008))
    write_harness_rows(
        app,
        harness_row(),
        harness_row(
            reported=False,
            tokens_in=0,
            tokens_out=0,
            tokens_cache_read=0,
            tokens_cache_write=0,
            notional_usd=None,
            num_turns=None,
        ),
        harness_row(god_id="zephyr", tokens_in=7, tokens_out=8, notional_usd="0.01"),
    )

    with TestClient(app.http) as client:
        rows = costs_of(client)

    assert [row["god_id"] for row in rows] == [
        "ignis",
        "mira",
        "umbra",
        "zephyr",
    ], "decision-log gods, then cli_mcp/mcp_external registry gods, then harness-only ids"

    by_id = {row["god_id"]: row for row in rows}
    ignis = by_id["ignis"]
    assert ignis["billing"] == "api"
    assert (ignis["tokens_in"], ignis["tokens_out"]) == (150, 50)
    assert (ignis["tokens_cache_read"], ignis["tokens_cache_write"]) == (0, 0)
    assert ignis["wakes"] is None and ignis["wakes_unreported"] == 0
    assert ignis["notional_usd"] is None
    assert ignis["usd"] == pytest.approx(0.02)
    assert ignis["budget_usd"] == 2.5

    mira = by_id["mira"]
    assert mira["billing"] == "subscription"
    assert (mira["tokens_in"], mira["tokens_out"]) == (500, 120)
    assert (mira["tokens_cache_read"], mira["tokens_cache_write"]) == (300, 40)
    assert mira["wakes"] == 2 and mira["wakes_unreported"] == 1
    assert mira["notional_usd"] == pytest.approx(0.01)
    assert mira["usd"] == 0.0, "notional USD is never billed"

    umbra = by_id["umbra"]
    assert umbra["billing"] == "external"
    assert (umbra["tokens_in"], umbra["tokens_out"]) == (0, 0)
    assert (umbra["tokens_cache_read"], umbra["tokens_cache_write"]) == (0, 0)
    assert umbra["wakes"] is None and umbra["wakes_unreported"] == 0
    assert umbra["notional_usd"] is None
    assert umbra["usd"] == 0.0

    zephyr = by_id["zephyr"]
    assert zephyr["billing"] == "none", "an id that left the registry and billed nothing"
    assert zephyr["wakes"] == 1
    assert (zephyr["tokens_in"], zephyr["tokens_out"]) == (7, 8)
    assert (zephyr["tokens_cache_read"], zephyr["tokens_cache_write"]) == (300, 40)
    assert zephyr["notional_usd"] == pytest.approx(0.01)


@pytest.mark.parametrize("god_id", ["mira", "umbra"])
def test_non_api_billing_ignores_configured_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bridge: FakeBridgeClient, god_id: str
) -> None:
    config = GODS_TOML.replace('mode = "cli_mcp"', 'mode = "cli_mcp"\nbudget_usd = 1')
    config = config.replace('mode = "mcp_external"', 'mode = "mcp_external"\nbudget_usd = 1')
    app = build_hub(tmp_path, monkeypatch, bridge, gods_toml=config)

    with TestClient(app.http) as client:
        rows = costs_of(client)

    assert {row["god_id"]: row["budget_usd"] for row in rows}[god_id] is None


@pytest.mark.asyncio
async def test_costs_without_a_harness_file_keep_todays_numbers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bridge: FakeBridgeClient
) -> None:
    app = build_hub(tmp_path, monkeypatch, bridge)
    await app.container.get("decision_log").record(make_action(1, "ignis", usd=0.5))
    assert not (app.container.get("episode").path / "harness_usage.jsonl").exists()

    with TestClient(app.http) as client:
        rows = costs_of(client)

    by_id = {row["god_id"]: row for row in rows}
    mira = by_id["mira"]
    assert mira["billing"] == "subscription"
    assert (mira["tokens_in"], mira["tokens_out"]) == (0, 0)
    assert mira["wakes"] is None and mira["wakes_unreported"] == 0
    assert mira["notional_usd"] is None
    assert by_id["ignis"]["usd"] == pytest.approx(0.5)


@pytest.mark.asyncio
async def test_decision_sums_add_to_the_harness_sums(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bridge: FakeBridgeClient
) -> None:
    app = build_hub(tmp_path, monkeypatch, bridge)
    await app.container.get("decision_log").record(
        make_action(1, "mira", tokens_in=5, tokens_out=6, usd=0.25)
    )
    write_harness_rows(app, harness_row())

    with TestClient(app.http) as client:
        rows = costs_of(client)

    mira = {row["god_id"]: row for row in rows}["mira"]
    assert mira["billing"] == "subscription"
    assert (mira["tokens_in"], mira["tokens_out"]) == (505, 126)
    assert mira["usd"] == pytest.approx(0.25)


@pytest.mark.asyncio
@pytest.mark.parametrize("killed", [False, True], ids=["disabled", "killed"])
async def test_a_disabled_runner_is_billing_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bridge: FakeBridgeClient, killed: bool
) -> None:
    disabled = GODS_TOML.replace(
        'enabled = true\nmode = "cli_mcp"', 'enabled = false\nmode = "cli_mcp"'
    )
    assert disabled != GODS_TOML
    app = build_hub(tmp_path, monkeypatch, bridge, gods_toml=GODS_TOML if killed else disabled)
    if killed:
        app.container.get("god_registry").disable("mira")
    write_harness_rows(app, harness_row())

    with TestClient(app.http) as client:
        rows = costs_of(client)

    mira = {row["god_id"]: row for row in rows}["mira"]
    assert mira["billing"] == "none"
    assert mira["wakes"] == 1
    assert (mira["tokens_in"], mira["tokens_out"]) == (500, 120)
    assert mira["notional_usd"] == pytest.approx(0.01)


@pytest.mark.parametrize("legacy", [False, True], ids=["cli-result", "legacy-log"])
def test_costs_with_two_huge_notional_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bridge: FakeBridgeClient, legacy: bool
) -> None:
    app = build_hub(tmp_path, monkeypatch, bridge)
    notional = "1e308"
    if not legacy:
        usage = parse_claude_result(
            b'{"type":"result","usage":{"input_tokens":500},"total_cost_usd":1e308}'
        )
        assert usage is not None
        assert usage.tokens_in == 500
        assert usage.notional_usd is None
        notional = usage.notional_usd
    row = harness_row(notional_usd=notional)
    write_harness_rows(app, row, row)

    with TestClient(app.http) as client:
        rows = costs_of(client)

    mira = {row["god_id"]: row for row in rows}["mira"]
    assert mira["wakes"] == 2
    assert mira["tokens_in"] == 1000
    assert mira["notional_usd"] is None


def test_costs_skip_a_bad_middle_line(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bridge: FakeBridgeClient,
    caplog: pytest.LogCaptureFixture,
) -> None:
    app = build_hub(tmp_path, monkeypatch, bridge)
    write_harness_rows(app, harness_row())
    path = app.container.get("episode").path / "harness_usage.jsonl"
    with path.open("ab") as stream:
        stream.write(b"{broken\n")
    write_harness_rows(app, harness_row(tokens_in=3, notional_usd="0.02"))

    with TestClient(app.http) as client:
        rows = costs_of(client)
        assert costs_of(client) == rows

    mira = {row["god_id"]: row for row in rows}["mira"]
    assert mira["tokens_in"] == 503
    assert mira["wakes"] == 2
    assert mira["notional_usd"] == pytest.approx(0.03)
    warnings = [
        record
        for record in caplog.records
        if record.levelno == logging.WARNING and record.name == "aigod.runner.harness_usage"
    ]
    assert len(warnings) == 1


@pytest.mark.asyncio
async def test_costs_without_an_episode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bridge: FakeBridgeClient
) -> None:
    app = build_hub(tmp_path, monkeypatch, bridge)
    await app.container.get("decision_log").record(make_action(1, "ignis", usd=0.5))
    monkeypatch.delitem(app.container._ports, "episode")

    rows = costs_of(TestClient(app.http))

    by_id = {row["god_id"]: row for row in rows}
    assert by_id["ignis"]["usd"] == pytest.approx(0.5)
    assert by_id["mira"]["wakes"] is None
    assert by_id["mira"]["notional_usd"] is None


# --- the contract body ----------------------------------------------------------------


def test_an_old_api_cost_body_still_validates() -> None:
    cost = ApiCost.model_validate(
        {"god_id": "ignis", "usd": 0.5, "tokens_in": 10, "tokens_out": 5, "budget_usd": None}
    )
    assert cost.billing == "api"
    assert (cost.tokens_cache_read, cost.tokens_cache_write) == (0, 0)
    assert cost.wakes is None and cost.wakes_unreported == 0
    assert cost.notional_usd is None


def test_the_valid_fixture_shows_the_new_fields() -> None:
    fixture = json.loads(
        (REPO_ROOT / "hub/tests/fixtures/contracts/valid/ApiCost.json").read_text(encoding="utf-8")
    )
    assert fixture["billing"] == "subscription"
    assert fixture["notional_usd"] == 1.25
    assert (fixture["wakes"], fixture["wakes_unreported"]) == (2, 1)


# --- the dashboard cost panel ---------------------------------------------------------


def test_cost_table_header_lists_the_new_columns() -> None:
    html = (DASHBOARD / "index.html").read_text(encoding="utf-8")
    table = html.split('<table class="costs-table">', 1)[1].split("</thead>", 1)[0]
    headers = re.findall(r"<th[^>]*>([^<]+)</th>", table)
    assert [header.strip() for header in headers] == [
        "God",
        "Billing",
        "Tokens in",
        "Tokens out",
        "Cache (read / write)",
        "Wakes",
        "USD",
        "Budget",
    ]


def test_render_costs_uses_text_content_and_shows_billing() -> None:
    js = (DASHBOARD / "dashboard.js").read_text(encoding="utf-8")
    start = js.index("function renderCosts(")
    end = js.index("\nfunction budgetClass(", start)
    body = js[start:end]
    assert "innerHTML" not in body
    for needle in (
        "billing-badge",
        "Object.hasOwn(billingLabels, row.billing)",
        "colSpan = 8",
        "without usage",
        "notional · not billed",
        "not visible to the hub",
        " · ~$",
    ):
        assert needle in body


def test_dashboard_js_passes_node_check() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not on PATH")
    result = subprocess.run(
        [node, "--check", str(DASHBOARD / "dashboard.js")],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr
