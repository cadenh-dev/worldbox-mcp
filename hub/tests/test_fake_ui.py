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


class _Flaky:
    """Bridge wrapper that raises for chosen calls."""

    def __init__(self, bridge, failures):
        self.bridge = bridge
        self.failures = failures

    async def call(self, command, args):
        for matches, message in self.failures:
            if matches(command, args):
                raise RuntimeError(message)
        return await self.bridge.call(command, args)


def _is_restore(command, args):
    return command == "aigod_ui_set" and args.get("main_hidden") is False


def _is_armies_on(command, args):
    return command == "aigod_ui_set" and args.get("layers") == {"armies": True}


@pytest.fixture
def g11_ui(hub_dir, monkeypatch):
    monkeypatch.syspath_prepend(str(hub_dir))
    from livecheck.checks import g11_ui

    monkeypatch.setattr(g11_ui, "SETTLE_SECONDS", 0)
    return g11_ui


async def test_livecheck_restores(bridge, g11_ui):
    original = await bridge.call("aigod_ui_set", {"layers": {"cities": True}})
    steps = await g11_ui.run(bridge, lambda question: True)
    assert all(passed for _, passed, _ in steps)
    assert [name for name, _, _ in steps][-3:] == ["direct switch", "display mode kept", "restored"]
    assert len(steps) == 2 * len(LAYERS) + 4
    assert await bridge.call("aigod_ui_get", {}) == original


async def test_livecheck_keeps_original_error_when_restore_fails(bridge, g11_ui):
    flaky = _Flaky(bridge, [(_is_armies_on, "body failed"), (_is_restore, "restore failed hard")])
    with pytest.raises(RuntimeError, match="body failed") as error:
        await g11_ui.run(flaky, lambda question: True)
    assert any("restore failed" in note for note in error.value.__notes__)


async def test_livecheck_reports_restore_failure_without_asking(bridge, g11_ui):
    questions = []

    def ask(question):
        questions.append(question)
        return True

    flaky = _Flaky(bridge, [(_is_restore, "no route")])
    steps = await g11_ui.run(flaky, ask)
    name, passed, detail = steps[-1]
    assert (name, passed) == ("restored", False)
    assert "restore failed" in detail and "no route" in detail
    assert not any("starting view" in question for question in questions)
