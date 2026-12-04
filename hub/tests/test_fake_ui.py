import pytest
from fakes.handlers.aigod_ui import LAYERS

from aigod.contracts.errors import HubError


async def test_switch_and_clear(bridge):
    off = dict.fromkeys(LAYERS, False)
    for name in LAYERS:
        expected = {"main_hidden": True, "layers": {**off, name: True}}
        args = {"main_hidden": True, "layers": {name: True}}
        assert await bridge.call("aigod_ui_set", args) == expected
        assert await bridge.call("aigod_ui_set", {"layers": None, "main_hidden": None}) == expected
        assert await bridge.call("aigod_ui_get", {}) == expected
    assert (await bridge.call("aigod_ui_set", {"layers": off}))["layers"] == off


@pytest.mark.parametrize(
    "layers,code",
    [
        ({"cities": True, "armies": True}, "BAD_ARGS"),
        ({"cities": False, "clans": None}, "BAD_ARGS"),
        ({"cities": 1}, "BAD_ARGS"),
        ([], "BAD_ARGS"),
        ({"kingdms": True}, "UNKNOWN_ASSET"),
    ],
)
async def test_atomic_rejection(bridge, layers, code):
    before = await bridge.call("aigod_ui_set", {"layers": {"cities": True}})
    with pytest.raises(HubError) as error:
        await bridge.call("aigod_ui_set", {"main_hidden": True, "layers": layers})
    assert error.value.detail["bridge_code"] == code
    if code == "UNKNOWN_ASSET":
        assert error.value.detail["did_you_mean"][0] == "kingdoms"
    assert await bridge.call("aigod_ui_get", {}) == before


@pytest.mark.parametrize("command", ["aigod_ui_get", "aigod_ui_set"])
async def test_world_required(bridge, fake_world, command):
    fake_world.loading = True
    with pytest.raises(HubError, match="no world loaded") as error:
        await bridge.call(command, {})
    assert error.value.detail["bridge_code"] == "GAME_REJECTED"


async def test_livecheck_restores(bridge, hub_dir, monkeypatch):
    monkeypatch.syspath_prepend(str(hub_dir))
    from livecheck.checks import g11_ui

    original = await bridge.call("aigod_ui_set", {"layers": {"cities": True}})
    steps = await g11_ui.run(bridge, lambda question: True)
    assert all(passed for _, passed, _ in steps)
    assert len(steps) == 2 * len(LAYERS) + 2
    assert await bridge.call("aigod_ui_get", {}) == original
