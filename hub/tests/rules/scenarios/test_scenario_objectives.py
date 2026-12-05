"""The `objectives` tool (E3 r05): the scenario and the running scoreboard."""

from __future__ import annotations

from pathlib import Path

import pytest
from scenarios_support import TESTLAND, call, make_scenario_hub, tick

from aigod.contracts.common import Role
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.app import HubApp


@pytest.fixture
def balance(config_dir: Path) -> Path:
    return config_dir / "balance.toml"


@pytest.fixture
def hub(tmp_path, monkeypatch, bridge, balance) -> HubApp:
    return make_scenario_hub(
        tmp_path,
        monkeypatch,
        bridge,
        balance,
        scenario_id="testland",
        scenario=TESTLAND,
    )


def test_objectives_is_a_free_read_only_rule_tool(hub) -> None:
    spec = hub.container.get("tool_registry").get("objectives")

    assert spec.group == "rules"
    assert spec.acting is False
    assert spec.price_key is None
    assert spec.roles == frozenset(Role)
    assert spec.params.model_fields == {}  # no arguments


async def test_objectives_shows_the_scenario_and_the_scoreboard(hub) -> None:
    await tick(hub, 1)

    payload = await call(hub, "ignis", "objectives")

    assert payload == {
        "scenario_id": "testland",
        "title": "Testland",
        "years_left": 5,
        "finished": False,
        "scoreboard": [
            {
                "god_id": "ignis",
                "points": 0,
                "rank": 1,
                "objectives": [{"objective_id": "survive", "points": 0, "achieved": False}],
            },
            {
                "god_id": "nix",
                "points": 0,
                "rank": 2,
                "objectives": [{"objective_id": "survive", "points": 0, "achieved": False}],
            },
        ],
    }


async def test_years_left_counts_down_and_stops_at_zero(hub) -> None:
    await tick(hub, 1)
    assert (await call(hub, "ignis", "objectives"))["years_left"] == 5

    await tick(hub, 4)
    assert (await call(hub, "ignis", "objectives"))["years_left"] == 2

    await tick(hub, 6)
    payload = await call(hub, "ignis", "objectives")
    assert payload["years_left"] == 0
    assert payload["finished"] is True
    assert payload["scoreboard"][0]["rank"] == 1


async def test_every_role_can_read_the_objectives(hub) -> None:
    payload = await call(hub, "watcher", "objectives")

    assert payload["scenario_id"] == "testland"
    assert [row["god_id"] for row in payload["scoreboard"]] == ["ignis", "nix"]


async def test_an_episode_without_a_scenario_is_not_found(
    tmp_path, monkeypatch, bridge, balance
) -> None:
    plain = make_scenario_hub(tmp_path, monkeypatch, bridge, balance)

    with pytest.raises(HubError) as raised:
        await call(plain, "ignis", "objectives")

    assert raised.value.code == HubErrorCode.NOT_FOUND
