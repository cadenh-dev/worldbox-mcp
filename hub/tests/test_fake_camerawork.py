"""The fake camera commands (g10) behave like the contract in CONTRACTS.md section 2.9."""

import pytest
from fakes.fake_bridge import discover_handlers
from fakes.handlers import aigod_camerawork as camera

from aigod.contracts.errors import HubError

COMMANDS = [
    "aigod_camera_get",
    "aigod_camera_move",
    "aigod_camera_follow",
    "aigod_camera_stop",
    "aigod_camera_shake",
    "aigod_camera_fit_world",
]
VALID_ARGS = {
    "aigod_camera_get": {},
    "aigod_camera_move": {"x": 10, "y": 10},
    "aigod_camera_follow": {"actor_id": 1},
    "aigod_camera_stop": {},
    "aigod_camera_shake": {"strength": 0.5, "duration_s": 1},
    "aigod_camera_fit_world": {},
}


class Clock:
    """A clock the test steps by hand."""

    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    fake = Clock()
    monkeypatch.setattr(camera, "clock", fake)
    return fake


async def rejected(bridge, command, args):
    with pytest.raises(HubError) as error:
        await bridge.call(command, args)
    return error.value


async def test_get_reports_every_contract_key(bridge, fake_world, clock):
    state = await bridge.call("aigod_camera_get", {})
    assert state == {
        "x": fake_world.width / 2 - 0.5,
        "y": fake_world.height / 2 - 0.5,
        "zoom": 105.0,
        "follow_actor_id": None,
        "moving": False,
    }


async def test_move_glides_with_ease_in_out_and_reports_moving(bridge, clock):
    await bridge.call("aigod_camera_move", {"x": 0, "y": 0, "zoom": 20, "duration_s": 0})
    result = await bridge.call("aigod_camera_move", {"x": 40, "y": 20, "zoom": 60, "duration_s": 4})
    assert result == {"started": True, "eta_s": 4.0}
    state = await bridge.call("aigod_camera_get", {})
    assert (state["x"], state["y"], state["zoom"], state["moving"]) == (0, 0, 20, True)

    clock.now += 1  # progress 0.25, in_out eases to 0.0625
    state = await bridge.call("aigod_camera_get", {})
    assert state["x"] == pytest.approx(2.5)
    assert state["y"] == pytest.approx(1.25)
    assert state["zoom"] == pytest.approx(22.5)
    assert state["moving"] is True

    clock.now += 1  # halfway
    state = await bridge.call("aigod_camera_get", {})
    assert (state["x"], state["y"], state["zoom"]) == pytest.approx((20, 10, 40))

    clock.now += 2
    state = await bridge.call("aigod_camera_get", {})
    assert (state["x"], state["y"], state["zoom"], state["moving"]) == (40, 20, 60, False)


@pytest.mark.parametrize(
    ("ease", "progress"), [("linear", 0.25), ("in_out", 0.0625), ("out", 0.578125)]
)
async def test_move_ease_curves(bridge, clock, ease, progress):
    await bridge.call("aigod_camera_move", {"x": 0, "y": 0, "duration_s": 0})
    await bridge.call("aigod_camera_move", {"x": 80, "y": 0, "duration_s": 4, "ease": ease})
    clock.now += 1
    assert (await bridge.call("aigod_camera_get", {}))["x"] == pytest.approx(80 * progress)


async def test_move_defaults_and_zero_duration(bridge, clock):
    result = await bridge.call("aigod_camera_move", {"x": 30, "y": 31})
    assert result == {"started": True, "eta_s": 2.0}
    assert (await bridge.call("aigod_camera_get", {}))["moving"] is True
    result = await bridge.call("aigod_camera_move", {"x": 5, "y": 6, "duration_s": 0})
    assert result["eta_s"] == 0.0
    state = await bridge.call("aigod_camera_get", {})
    assert (state["x"], state["y"], state["moving"]) == (5, 6, False)


async def test_move_without_zoom_keeps_zoom_and_limits_zoom(bridge, fake_world, clock):
    before = (await bridge.call("aigod_camera_get", {}))["zoom"]
    await bridge.call("aigod_camera_move", {"x": 1, "y": 1, "duration_s": 0})
    assert (await bridge.call("aigod_camera_get", {}))["zoom"] == before
    await bridge.call("aigod_camera_move", {"x": 1, "y": 1, "zoom": 1, "duration_s": 0})
    assert (await bridge.call("aigod_camera_get", {}))["zoom"] == camera.MIN_ZOOM
    await bridge.call("aigod_camera_move", {"x": 1, "y": 1, "zoom": 9999, "duration_s": 0})
    assert (await bridge.call("aigod_camera_get", {}))["zoom"] == int(fake_world.width * 1.1)


async def test_move_accepts_the_map_edge_and_rejects_beyond(bridge, fake_world):
    edge = {"x": -0.5, "y": fake_world.height - 0.5, "duration_s": 0}
    await bridge.call("aigod_camera_move", edge)
    state = await bridge.call("aigod_camera_get", {})
    assert (state["x"], state["y"]) == (-0.5, fake_world.height - 0.5)
    for args, axis, size in (
        ({"x": -0.51, "y": 0}, "x", fake_world.width),
        ({"x": 0, "y": fake_world.height - 0.4}, "y", fake_world.height),
        ({"x": fake_world.width, "y": 0}, "x", fake_world.width),
    ):
        error = await rejected(bridge, "aigod_camera_move", args)
        assert error.detail["bridge_code"] == "OUT_OF_BOUNDS"
        assert f"{axis} {args[axis]:g} is outside the map (-0.5 .. {size - 0.5:g})" in str(error)


@pytest.mark.parametrize(
    ("command", "args"),
    [
        ("aigod_camera_move", {"y": 1}),
        ("aigod_camera_move", {"x": 1}),
        ("aigod_camera_move", {"x": "1", "y": 1}),
        ("aigod_camera_move", {"x": True, "y": 1}),
        ("aigod_camera_move", {"x": 1, "y": 1, "zoom": -1}),
        ("aigod_camera_move", {"x": 1, "y": 1, "duration_s": 30.5}),
        ("aigod_camera_move", {"x": 1, "y": 1, "duration_s": -1}),
        ("aigod_camera_move", {"x": 1, "y": 1, "ease": "bounce"}),
        ("aigod_camera_move", {"x": 1, "y": 1, "ease": 3}),
        ("aigod_camera_move", {"x": 1, "y": 1, "speed": 3}),
        ("aigod_camera_get", {"x": 1}),
        ("aigod_camera_stop", {"x": 1}),
        ("aigod_camera_follow", {}),
        ("aigod_camera_follow", {"actor_id": 1.5}),
        ("aigod_camera_follow", {"actor_id": 1, "zoom": -2}),
        ("aigod_camera_follow", {"actor_id": 1, "extra": 1}),
        ("aigod_camera_shake", {"duration_s": 1}),
        ("aigod_camera_shake", {"strength": 0.5}),
        ("aigod_camera_shake", {"strength": 1.1, "duration_s": 1}),
        ("aigod_camera_shake", {"strength": -0.1, "duration_s": 1}),
        ("aigod_camera_shake", {"strength": 0.5, "duration_s": 5.1}),
        ("aigod_camera_fit_world", {"duration_s": 31}),
        ("aigod_camera_fit_world", {"zoom": 1}),
    ],
)
async def test_bad_args(bridge, command, args):
    error = await rejected(bridge, command, args)
    assert error.detail["bridge_code"] == "BAD_ARGS"


async def test_bad_args_change_nothing(bridge, clock):
    await bridge.call("aigod_camera_move", {"x": 20, "y": 20, "duration_s": 3})
    before = await bridge.call("aigod_camera_get", {})
    await rejected(bridge, "aigod_camera_move", {"x": 1, "y": 1, "ease": "bounce"})
    await rejected(bridge, "aigod_camera_follow", {"actor_id": 99999})
    assert await bridge.call("aigod_camera_get", {}) == before


async def test_follow_puts_the_camera_on_the_actor(bridge, fake_world, clock):
    actor = next(actor for actor in fake_world.actors if actor.alive)
    assert await bridge.call("aigod_camera_follow", {"actor_id": actor.id}) == {"following": True}
    state = await bridge.call("aigod_camera_get", {})
    assert state["follow_actor_id"] == actor.id
    assert (state["x"], state["y"]) == (actor.x, actor.y)
    assert state["moving"] is False

    actor.x, actor.y = actor.x + 3, actor.y + 2
    state = await bridge.call("aigod_camera_get", {})
    assert (state["x"], state["y"]) == (actor.x, actor.y)


async def test_follow_zoom_is_limited_and_optional(bridge, fake_world, clock):
    actor = fake_world.actors[0]
    before = (await bridge.call("aigod_camera_get", {}))["zoom"]
    await bridge.call("aigod_camera_follow", {"actor_id": actor.id})
    assert (await bridge.call("aigod_camera_get", {}))["zoom"] == before
    await bridge.call("aigod_camera_follow", {"actor_id": actor.id, "zoom": 3})
    assert (await bridge.call("aigod_camera_get", {}))["zoom"] == camera.MIN_ZOOM
    await bridge.call("aigod_camera_follow", {"actor_id": actor.id, "zoom": 25})
    assert (await bridge.call("aigod_camera_get", {}))["zoom"] == 25


async def test_follow_ends_when_the_actor_dies(bridge, fake_world, clock):
    actor = fake_world.actors[0]
    await bridge.call("aigod_camera_follow", {"actor_id": actor.id})
    position = (actor.x, actor.y)
    actor.alive = False
    state = await bridge.call("aigod_camera_get", {})
    assert state["follow_actor_id"] is None
    assert (state["x"], state["y"]) == position
    actor.x += 5
    assert (await bridge.call("aigod_camera_get", {}))["x"] == position[0]


@pytest.mark.parametrize("actor_id", [0, -4, 99999])
async def test_follow_unknown_actor_is_not_found(bridge, actor_id):
    error = await rejected(bridge, "aigod_camera_follow", {"actor_id": actor_id})
    assert error.detail["bridge_code"] == "BAD_ARGS"
    assert f"actor {actor_id} not found" in str(error)


async def test_follow_dead_actor_is_not_found(bridge, fake_world):
    actor = fake_world.actors[0]
    actor.alive = False
    error = await rejected(bridge, "aigod_camera_follow", {"actor_id": actor.id})
    assert error.detail["bridge_code"] == "BAD_ARGS"
    assert f"actor {actor.id} not found" in str(error)


async def test_move_cancels_follow_and_follow_cancels_move(bridge, fake_world, clock):
    actor = fake_world.actors[0]
    await bridge.call("aigod_camera_follow", {"actor_id": actor.id})
    await bridge.call("aigod_camera_move", {"x": 12, "y": 12, "duration_s": 2})
    state = await bridge.call("aigod_camera_get", {})
    assert state["follow_actor_id"] is None
    assert state["moving"] is True
    actor.x += 10  # no longer followed
    clock.now += 1
    state = await bridge.call("aigod_camera_get", {})
    assert state["x"] != actor.x

    await bridge.call("aigod_camera_follow", {"actor_id": actor.id})
    state = await bridge.call("aigod_camera_get", {})
    assert (state["follow_actor_id"], state["moving"]) == (actor.id, False)
    clock.now += 10
    assert (await bridge.call("aigod_camera_get", {}))["x"] == actor.x


async def test_new_move_starts_from_the_current_pose(bridge, clock):
    await bridge.call("aigod_camera_move", {"x": 0, "y": 0, "duration_s": 0})
    await bridge.call("aigod_camera_move", {"x": 40, "y": 0, "duration_s": 2, "ease": "linear"})
    clock.now += 1
    await bridge.call("aigod_camera_move", {"x": 0, "y": 0, "duration_s": 2, "ease": "linear"})
    assert (await bridge.call("aigod_camera_get", {}))["x"] == pytest.approx(20)
    clock.now += 1
    assert (await bridge.call("aigod_camera_get", {}))["x"] == pytest.approx(10)


async def test_stop_halts_everything_in_place(bridge, fake_world, clock):
    await bridge.call("aigod_camera_move", {"x": 0, "y": 0, "duration_s": 0})
    await bridge.call("aigod_camera_move", {"x": 40, "y": 0, "duration_s": 4, "ease": "linear"})
    await bridge.call("aigod_camera_shake", {"strength": 1, "duration_s": 5})
    clock.now += 1
    assert await bridge.call("aigod_camera_stop", {}) == {"stopped": True}
    state = await bridge.call("aigod_camera_get", {})
    assert state["x"] == pytest.approx(10)
    assert state["moving"] is False
    assert camera.camera_state(fake_world)["shake"] is None
    clock.now += 10
    assert (await bridge.call("aigod_camera_get", {}))["x"] == pytest.approx(10)

    actor = fake_world.actors[0]
    await bridge.call("aigod_camera_follow", {"actor_id": actor.id})
    await bridge.call("aigod_camera_stop", {})
    actor.x += 4
    state = await bridge.call("aigod_camera_get", {})
    assert state["follow_actor_id"] is None
    assert state["x"] != actor.x


async def test_shake_starts_and_never_moves_the_reported_pose(bridge, fake_world, clock):
    before = await bridge.call("aigod_camera_get", {})
    assert await bridge.call("aigod_camera_shake", {"strength": 0.7, "duration_s": 2}) == {
        "started": True
    }
    shake = camera.camera_state(fake_world)["shake"]
    assert (shake["strength"], shake["duration_s"]) == (0.7, 2.0)
    assert await bridge.call("aigod_camera_get", {}) == before
    clock.now += 2
    await bridge.call("aigod_camera_get", {})
    assert camera.camera_state(fake_world)["shake"] is None


async def test_shake_of_nothing_still_starts(bridge, fake_world):
    for args in ({"strength": 0, "duration_s": 1}, {"strength": 1, "duration_s": 0}):
        assert await bridge.call("aigod_camera_shake", args) == {"started": True}
        assert camera.camera_state(fake_world)["shake"] is None


async def test_fit_world_centers_the_map_at_the_fit_zoom(bridge, fake_world, clock):
    await bridge.call("aigod_camera_move", {"x": 0, "y": 0, "zoom": 12, "duration_s": 0})
    assert await bridge.call("aigod_camera_fit_world", {}) == {"started": True}
    assert (await bridge.call("aigod_camera_get", {}))["moving"] is True
    clock.now += 1
    state = await bridge.call("aigod_camera_get", {})
    assert state["moving"] is False
    assert (state["x"], state["y"]) == (fake_world.width / 2 - 0.5, fake_world.height / 2 - 0.5)
    # 96 x 96 on 16:9: the height limits it. Half the map plus the 5% border.
    assert state["zoom"] == pytest.approx(48 * 1.05)

    wide = {"duration_s": 0}
    fake_world.width, fake_world.height = 400, 100
    await bridge.call("aigod_camera_fit_world", wide)
    state = await bridge.call("aigod_camera_get", {})
    # 400 wide on 16:9: the width limits it.
    assert state["zoom"] == pytest.approx(400 / (2 * 16 / 9) * 1.05)
    assert state["zoom"] > fake_world.height / 2


async def test_fit_world_cancels_a_follow(bridge, fake_world, clock):
    await bridge.call("aigod_camera_follow", {"actor_id": fake_world.actors[0].id})
    await bridge.call("aigod_camera_fit_world", {"duration_s": 2})
    state = await bridge.call("aigod_camera_get", {})
    assert (state["follow_actor_id"], state["moving"]) == (None, True)


@pytest.mark.parametrize("command", COMMANDS)
@pytest.mark.parametrize("state", ["loading", "menu"])
async def test_world_required(bridge, fake_world, command, state):
    if state == "loading":
        fake_world.loading = True
    else:
        fake_world.world_loaded = False
    error = await rejected(bridge, command, VALID_ARGS[command])
    assert error.detail["bridge_code"] == "GAME_REJECTED"
    assert "no world loaded" in str(error)


async def test_a_new_world_resets_the_camera(bridge, fake_world, clock):
    await bridge.call("aigod_camera_follow", {"actor_id": fake_world.actors[0].id})
    await bridge.call("aigod_camera_shake", {"strength": 1, "duration_s": 5})
    fake_world.generate(width=64, height=48)
    state = await bridge.call("aigod_camera_get", {})
    assert state == {
        "x": 31.5,
        "y": 23.5,
        "zoom": 70.0,
        "follow_actor_id": None,
        "moving": False,
    }
    assert camera.camera_state(fake_world)["shake"] is None


async def test_loading_a_save_resets_the_camera_too(bridge, fake_world, clock):
    fake_world.save("slot")
    await bridge.call("aigod_camera_move", {"x": 3, "y": 4, "zoom": 30, "duration_s": 0})
    fake_world.load("slot")
    state = await bridge.call("aigod_camera_get", {})
    assert (state["x"], state["y"]) == (fake_world.width / 2 - 0.5, fake_world.height / 2 - 0.5)


def test_handler_module_shape():
    registry = discover_handlers()
    for command in COMMANDS:
        assert command in registry.handlers
        schema = registry.schemas[command]
        assert schema["additionalProperties"] is False
        meta = registry.commands[command]
        assert meta["requires_main_thread"] is True
        assert meta["category"] == ("read" if command == "aigod_camera_get" else "control")
    move = registry.schemas["aigod_camera_move"]
    assert move["required"] == ["x", "y"]
    for axis in ("x", "y"):
        assert move["properties"][axis]["minimum"] == -camera.SCHEMA_LIMIT
    assert registry.schemas["aigod_camera_follow"]["required"] == ["actor_id"]
    assert registry.schemas["aigod_camera_shake"]["required"] == ["strength", "duration_s"]
    assert set(registry.schemas["aigod_camera_move"]["properties"]) == {
        "x",
        "y",
        "zoom",
        "duration_s",
        "ease",
    }


def human(fake_world, answer=lambda question: True):
    """An `ask` that also does what the human is told to do: dragging the map hands it back."""

    def ask(question):
        if "Drag the map" in question:
            state = camera.camera_state(fake_world)
            state["tween"] = None
            state["follow"] = None
        return answer(question)

    return ask


@pytest.fixture
def g10(hub_dir, monkeypatch, clock, fake_world):
    monkeypatch.syspath_prepend(str(hub_dir))
    from livecheck.checks import g10_camerawork

    async def sleep(seconds):
        clock.now += seconds
        for actor in fake_world.actors:
            if actor.id % 2 == 0:  # even ids walk, odd ids stand still
                actor.x += 1

    monkeypatch.setattr(g10_camerawork, "_sleep", sleep)
    return g10_camerawork


async def test_livecheck_passes_and_restores(bridge, fake_world, g10):
    await bridge.call("aigod_camera_move", {"x": 7, "y": 9, "zoom": 33, "duration_s": 0})
    await bridge.call("aigod_ui_set", {"main_hidden": False})
    original = await bridge.call("aigod_camera_get", {})
    questions = []

    def answer(question):
        questions.append(question)
        return True

    steps = await g10.run(bridge, human(fake_world, answer))
    assert all(passed for _, passed, _ in steps), steps
    assert [name for name, _, _ in steps] == [
        "fit_world",
        "glide 3 s",
        "player input cancels glide",
        "follow 10 s",
        "clean plate kept by follow",
        "player input cancels follow",
        "stop",
        "shake",
        "bad input refused",
        "restored",
    ]
    assert not any("no unit was seen walking" in question for question in questions)
    assert await bridge.call("aigod_camera_get", {}) == original
    assert (await bridge.call("aigod_ui_get", {}))["main_hidden"] is False


async def test_livecheck_follows_a_walking_unit(bridge, fake_world, g10):
    followed = []
    real_call = bridge.call

    async def spy(command, args=None):
        if command == "aigod_camera_follow" and args.get("zoom") == 30:
            followed.append(args["actor_id"])
        return await real_call(command, args)

    bridge.call = spy
    await g10.run(bridge, human(fake_world))
    assert followed
    assert fake_world.actor(followed[0]).id % 2 == 0


async def test_livecheck_fails_without_units(bridge, fake_world, g10):
    for actor in fake_world.actors:
        actor.alive = False
    steps = dict(
        (name, (passed, detail)) for name, passed, detail in await g10.run(bridge, lambda q: True)
    )
    assert steps["follow 10 s"][0] is False
    assert "populate" in steps["follow 10 s"][1]
    assert steps["restored"][0] is True


async def test_livecheck_reports_a_human_no(bridge, fake_world, g10):
    ask = human(fake_world, lambda question: "shake for about 2" not in question)
    steps = await g10.run(bridge, ask)
    failed = [name for name, passed, _ in steps if not passed]
    assert failed == ["shake"]


async def test_livecheck_keeps_original_error_when_restore_fails(bridge, g10):
    class Flaky:
        async def call(self, command, args):
            if command == "aigod_camera_shake":
                raise RuntimeError("body failed")
            if command == "aigod_camera_move" and args.get("duration_s") == 0 and args["x"] == 7:
                raise RuntimeError("restore failed hard")
            return await bridge.call(command, args)

    await bridge.call("aigod_camera_move", {"x": 7, "y": 9, "duration_s": 0})
    with pytest.raises(RuntimeError, match="body failed") as error:
        await g10.run(Flaky(), lambda question: True)
    assert any("restore failed" in note for note in error.value.__notes__)
