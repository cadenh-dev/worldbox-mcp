"""Exercise religion stats through the fake bridge's command loader."""

import pytest
from fakes.client import FakeBridgeClient
from fakes.fake_bridge import make_app
from fakes.fake_world import FakeWorld

from aigod.contracts.errors import HubError, HubErrorCode

COMMAND = "aigod_religion_stats"


async def test_religion_stats_lists_and_pages_fixed_religions(fake_world: FakeWorld) -> None:
    async with FakeBridgeClient(make_app(fake_world)) as bridge:
        result = await bridge.call(COMMAND)
        first = await bridge.call(COMMAND, {"limit": 1})
        second = await bridge.call(COMMAND, {"limit": 1, "offset": 1})
        empty = await bridge.call(COMMAND, {"offset": 2})

    first_item, second_item = result["items"]
    assert first_item == {
        "religion_id": 3,
        "name": "Sun Faith",
        "color_hex": "#FFCC00",
        "followers": 12,
        "cities": 2,
        "kingdoms": 1,
        "temples": 2,
    }
    assert second_item["religion_id"] == 9
    assert second_item["color_hex"] is None
    assert result["has_more"] is False
    assert first == {"items": [first_item], "has_more": True}
    assert second == {"items": [second_item], "has_more": False}
    assert empty == {"items": [], "has_more": False}


async def test_religion_stats_filters_and_reports_unknown_id(fake_world: FakeWorld) -> None:
    async with FakeBridgeClient(make_app(fake_world)) as bridge:
        result = await bridge.call(COMMAND, {"religion_id": 9.0, "offset": 2})
        with pytest.raises(HubError) as exc:
            await bridge.call(COMMAND, {"religion_id": 99})

    assert len(result["items"]) == 1
    assert result["items"][0]["religion_id"] == 9
    assert result["has_more"] is False
    assert exc.value.code == HubErrorCode.BAD_ARGS
    assert exc.value.message == "religion 99 not found"


@pytest.mark.parametrize(
    "args", [{"limit": 0}, {"limit": 201}, {"offset": -1}, {"religion_id": "9"}]
)
async def test_religion_stats_rejects_bad_args(fake_world: FakeWorld, args: dict) -> None:
    async with FakeBridgeClient(make_app(fake_world)) as bridge:
        with pytest.raises(HubError) as exc:
            await bridge.call(COMMAND, args)

    assert exc.value.code == HubErrorCode.BAD_ARGS


async def test_religion_stats_requires_a_loaded_world(fake_world: FakeWorld) -> None:
    fake_world.world_loaded = False
    async with FakeBridgeClient(make_app(fake_world)) as bridge:
        with pytest.raises(HubError) as exc:
            await bridge.call(COMMAND)

    assert exc.value.code == HubErrorCode.GAME_REJECTED
    assert exc.value.message == "no world loaded"
