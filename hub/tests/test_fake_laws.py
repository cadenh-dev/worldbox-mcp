"""`aigod_laws_list`, `aigod_law_set`, `aigod_age_get`, `aigod_age_set` on the fake bridge.

Every result is parsed with the CONTRACTS.md 2.4 model, so a missing or extra key fails
here. The behaviour checks mirror the C# commands: a law that cannot be turned off is
refused with `GAME_REJECTED`, a premium law needs premium, the wheel keeps its slot index
through duplicates and loads, and `when=next` keeps the current age.
"""

from __future__ import annotations

from types import ModuleType
from typing import Any

import pytest
from fakes.client import FakeBridgeClient
from fakes.fake_bridge import DEFAULT_TOKEN, FakeBridgeError, make_app, suggest
from fakes.fake_world import AGES, WORLD_LAWS, FakeWorld
from fakes.handlers.aigod_laws import AGE_SLOTS, PREMIUM_KEY, STATE_KEY
from fakes.world_fixture import make_world
from starlette.applications import Starlette

from aigod.contracts.bridge import (
    AgeChangeResult,
    AgeStatus,
    LawEntry,
    LawSetResult,
    LawsResult,
)
from aigod.contracts.errors import HubError, HubErrorCode

CURSED = "world_law_cursed_world"


async def call(
    app: Starlette,
    name: str,
    args: dict[str, Any] | None = None,
    *,
    token: str | None = DEFAULT_TOKEN,
) -> tuple[int, dict[str, Any]]:
    """One `POST /cmd`. Returns (status, body)."""
    import httpx

    transport = httpx.ASGITransport(app=app)
    headers = {"Authorization": f"Bearer {token}"} if token is not None else {}
    async with httpx.AsyncClient(transport=transport, base_url="http://fake") as client:
        response = await client.post(
            "/cmd", json={"name": name, "args": args or {}}, headers=headers
        )
    return response.status_code, response.json()


@pytest.fixture
def app(fake_world: FakeWorld) -> Starlette:
    return make_app(fake_world)


def law_of(world: FakeWorld, law_id: str) -> Any:
    return next(law for law in world.laws if law.id == law_id)


def wheel(world: FakeWorld) -> list[str]:
    """The eight wheel slots the handler keeps."""
    return list(world.ext[STATE_KEY]["slots"])


# Laws.


async def test_laws_list_has_every_law_with_its_switch(app: Starlette) -> None:
    status, body = await call(app, "aigod_laws_list")
    assert status == 200
    result = LawsResult.model_validate(body["result"])
    # The cursed world law is in the game's catalog, so the fake lists it too.
    assert [law.id for law in result.laws] == [*WORLD_LAWS, CURSED]
    assert all(law.enabled for law in result.laws if law.id != CURSED)
    assert body["result"]["laws"][0] == {"id": WORLD_LAWS[0], "enabled": True}


async def test_laws_list_reports_a_disabled_law(app: Starlette, fake_world: FakeWorld) -> None:
    law_of(fake_world, "world_law_hunger").enabled = False
    _, body = await call(app, "aigod_laws_list")
    status = {law.id: law.enabled for law in LawsResult.model_validate(body["result"]).laws}
    assert status["world_law_hunger"] is False
    assert status["world_law_rebellions"] is True


async def test_law_set_turns_a_law_off_and_on(app: Starlette, fake_world: FakeWorld) -> None:
    status, body = await call(
        app, "aigod_law_set", {"law_id": "world_law_rebellions", "enabled": False}
    )
    assert status == 200
    parsed = LawSetResult.model_validate(body["result"])
    assert parsed.id == "world_law_rebellions"
    assert parsed.enabled is False
    assert law_of(fake_world, "world_law_rebellions").enabled is False

    _, back = await call(app, "aigod_law_set", {"law_id": "world_law_rebellions", "enabled": True})
    assert LawSetResult.model_validate(back["result"]).enabled is True
    assert law_of(fake_world, "world_law_rebellions").enabled is True


async def test_law_set_result_has_exactly_the_contract_keys(
    app: Starlette, fake_world: FakeWorld
) -> None:
    _, body = await call(app, "aigod_law_set", {"law_id": "world_law_rebellions", "enabled": False})
    assert set(body["result"]) == {"id", "enabled"}
    assert fake_world.tick > 0


async def test_law_set_accepts_the_same_value_twice(app: Starlette, fake_world: FakeWorld) -> None:
    """Setting the value a law already has is not an error and changes nothing."""
    before = fake_world.tick
    _, body = await call(app, "aigod_law_set", {"law_id": "world_law_hunger", "enabled": True})
    assert body["result"] == {"id": "world_law_hunger", "enabled": True}
    assert fake_world.tick == before


async def test_the_cursed_world_law_needs_premium(app: Starlette, fake_world: FakeWorld) -> None:
    """Without premium the laws window sends the law to the premium window instead."""
    status, body = await call(app, "aigod_law_set", {"law_id": CURSED, "enabled": True})

    assert (status, body["error"]["code"]) == (422, "GAME_REJECTED")
    assert "premium" in body["error"]["message"]
    assert law_of(fake_world, CURSED).enabled is False


async def test_the_cursed_world_law_turns_on_with_premium(
    app: Starlette, fake_world: FakeWorld
) -> None:
    fake_world.ext[PREMIUM_KEY] = True

    status, body = await call(app, "aigod_law_set", {"law_id": CURSED, "enabled": True})

    assert status == 200
    assert LawSetResult.model_validate(body["result"]) == LawSetResult(id=CURSED, enabled=True)
    assert law_of(fake_world, CURSED).enabled is True


async def test_the_cursed_world_law_can_never_be_turned_off(
    app: Starlette, fake_world: FakeWorld
) -> None:
    fake_world.ext[PREMIUM_KEY] = True
    await call(app, "aigod_law_set", {"law_id": CURSED, "enabled": True})

    status, body = await call(app, "aigod_law_set", {"law_id": CURSED, "enabled": False})

    assert (status, body["error"]["code"]) == (422, "GAME_REJECTED")
    assert "never be turned off" in body["error"]["message"]
    assert law_of(fake_world, CURSED).enabled is True


async def test_unknown_law_is_unknown_asset_with_suggestions(app: Starlette) -> None:
    status, body = await call(
        app, "aigod_law_set", {"law_id": "world_law_rebelions", "enabled": True}
    )
    assert status == 400
    error = body["error"]
    assert error["code"] == "UNKNOWN_ASSET"
    assert error["did_you_mean"] == suggest("world_law_rebelions", [*WORLD_LAWS, CURSED], 5)
    assert "world_law_rebellions" in error["did_you_mean"]


async def test_an_unknown_law_is_unknown_asset_not_game_rejected(app: Starlette) -> None:
    """`world_law_nope` is a typo, not a premium or permanent law."""
    status, body = await call(app, "aigod_law_set", {"law_id": "world_law_nope", "enabled": True})
    assert (status, body["error"]["code"]) == (400, "UNKNOWN_ASSET")


async def test_law_set_needs_a_law_id_and_a_boolean(app: Starlette) -> None:
    assert (await call(app, "aigod_law_set", {"enabled": True}))[1]["error"]["code"] == "BAD_ARGS"
    status, body = await call(app, "aigod_law_set", {"law_id": "world_law_hunger"})
    assert (status, body["error"]["code"]) == (400, "BAD_ARGS")
    status, body = await call(
        app, "aigod_law_set", {"law_id": "world_law_hunger", "enabled": "yes"}
    )
    assert (status, body["error"]["code"]) == (400, "BAD_ARGS")


async def test_law_set_rejects_an_unknown_argument(app: Starlette) -> None:
    status, body = await call(
        app, "aigod_law_set", {"law_id": "world_law_hunger", "enabled": True, "force": True}
    )
    assert (status, body["error"]["code"]) == (400, "BAD_ARGS")


# Ages.


async def test_age_get_reports_the_contract(app: Starlette, fake_world: FakeWorld) -> None:
    fake_world.age_seconds_to_next = 12.5
    fake_world.age_paused = True
    status, body = await call(app, "aigod_age_get")
    assert status == 200
    result = AgeStatus.model_validate(body["result"])
    assert result.current_id == fake_world.age_id == "age_hope"
    assert result.next_id == fake_world.next_age_id == "age_sun"
    assert result.seconds_to_next == 12.5
    assert result.paused is True
    assert set(body["result"]) == {"current_id", "next_id", "seconds_to_next", "paused"}


async def test_age_next_keeps_the_current_age(app: Starlette, fake_world: FakeWorld) -> None:
    before_current = fake_world.age_id
    status, body = await call(app, "aigod_age_set", {"age_id": "age_chaos", "when": "next"})
    assert status == 200
    result = AgeChangeResult.model_validate(body["result"])
    assert result.current_id == before_current
    assert result.next_id == "age_chaos"
    assert fake_world.next_age_id == "age_chaos"


async def test_age_now_starts_the_requested_age(app: Starlette, fake_world: FakeWorld) -> None:
    fake_world.age_seconds_to_next = 20.0
    status, body = await call(app, "aigod_age_set", {"age_id": "age_chaos", "when": "now"})
    assert status == 200
    result = AgeChangeResult.model_validate(body["result"])
    assert result.current_id == "age_chaos"
    assert fake_world.age_id == "age_chaos"
    assert result.next_id != "age_chaos"
    # startNextAge(0.5) leaves half of the age.
    assert fake_world.age_seconds_to_next == pytest.approx(10.0)
    assert set(body["result"]) == {"current_id", "next_id"}


async def test_age_now_then_get_agrees(app: Starlette, fake_world: FakeWorld) -> None:
    await call(app, "aigod_age_set", {"age_id": "age_ice", "when": "now"})
    _, body = await call(app, "aigod_age_get")
    result = AgeStatus.model_validate(body["result"])
    assert result.current_id == "age_ice"


async def test_age_set_requires_when(app: Starlette) -> None:
    """The command's schema marks `when` required, so there is no default mode."""
    status, body = await call(app, "aigod_age_set", {"age_id": "age_sun"})
    assert (status, body["error"]["code"]) == (400, "BAD_ARGS")
    assert "when is required" in body["error"]["message"]


async def test_age_set_leaves_the_wheel_intact(app: Starlette, fake_world: FakeWorld) -> None:
    """Eight slots stay eight, and the next age is always one of them."""
    for age_id in ("age_chaos", "age_ice", "age_ash"):
        await call(app, "aigod_age_set", {"age_id": age_id, "when": "now"})
        _, body = await call(app, "aigod_age_get")
        result = AgeStatus.model_validate(body["result"])
        assert result.current_id in AGES
        assert result.next_id in AGES
        assert len(wheel(fake_world)) == AGE_SLOTS


async def test_the_same_age_twice_keeps_the_slot_index(
    app: Starlette, fake_world: FakeWorld
) -> None:
    """A repeated age is on the wheel twice; the slot, not the age, says where we are."""
    await call(app, "aigod_age_set", {"age_id": "age_hope", "when": "now"})
    second_hope = next(
        slot for slot, age in enumerate(wheel(fake_world)) if slot != 0 and age == "age_hope"
    )
    _, body = await call(app, "aigod_age_set", {"age_id": "age_chaos", "when": "next"})

    expected_slot = (second_hope + 1) % AGE_SLOTS
    assert wheel(fake_world)[expected_slot] == "age_chaos"
    assert AgeChangeResult.model_validate(body["result"]).next_id == "age_chaos"

    _, age = await call(app, "aigod_age_get")
    got = AgeStatus.model_validate(age["result"])
    assert got.current_id == "age_hope"
    assert got.next_id == "age_chaos"


async def test_a_load_realigns_the_wheel(app: Starlette, fake_world: FakeWorld) -> None:
    """An older save can carry a wheel that does not match its own age ids."""
    await call(app, "aigod_age_set", {"age_id": "age_chaos", "when": "now"})
    fake_world.ext[STATE_KEY]["slots"] = ["age_ice"] * AGE_SLOTS
    fake_world.next_age_id = "age_ash"

    _, body = await call(app, "aigod_age_set", {"age_id": "age_moon", "when": "next"})

    assert AgeChangeResult.model_validate(body["result"]).next_id == "age_moon"
    slot = fake_world.ext[STATE_KEY]["slot"]
    assert wheel(fake_world)[slot] == "age_chaos"
    assert wheel(fake_world)[(slot + 1) % AGE_SLOTS] == "age_moon"


async def test_the_wheel_is_saved_world_state(app: Starlette, fake_world: FakeWorld) -> None:
    """The wheel is opted into `saved_ext_keys`, so a save carries it and a load restores it."""
    await call(app, "aigod_age_get")
    assert STATE_KEY in fake_world.saved_ext_keys

    await call(app, "aigod_age_set", {"age_id": "age_chaos", "when": "now"})
    await call(app, "save_world", {"folder": "wheel"})
    await call(app, "aigod_age_set", {"age_id": "age_ice", "when": "now"})
    await call(app, "load_world", {"path": "/saves/wheel"})

    _, body = await call(app, "aigod_age_get")
    assert AgeStatus.model_validate(body["result"]).current_id == "age_chaos"


async def test_age_next_after_a_load_writes_the_right_slot(
    app: Starlette, fake_world: FakeWorld
) -> None:
    """Save, change the ages, load, then set next: the wheel follows the loaded world."""
    await call(app, "aigod_age_set", {"age_id": "age_chaos", "when": "now"})
    saved_slot = fake_world.ext[STATE_KEY]["slot"]
    await call(app, "save_world", {"folder": "ages"})
    await call(app, "aigod_age_set", {"age_id": "age_dark", "when": "now"})
    await call(app, "aigod_age_set", {"age_id": "age_moon", "when": "now"})
    await call(app, "aigod_age_set", {"age_id": "age_ash", "when": "now"})
    await call(app, "load_world", {"path": "/saves/ages"})

    _, body = await call(app, "aigod_age_set", {"age_id": "age_sun", "when": "next"})

    assert AgeChangeResult.model_validate(body["result"]).current_id == "age_chaos"
    assert wheel(fake_world)[saved_slot] == "age_chaos"
    assert wheel(fake_world)[(saved_slot + 1) % AGE_SLOTS] == "age_sun"
    assert fake_world.ext[STATE_KEY]["slot"] == saved_slot


async def test_the_wheel_realigns_when_the_world_next_age_changed(
    app: Starlette, fake_world: FakeWorld
) -> None:
    """The wheel's next slot must hold `next_age_id`, or the two disagree."""
    await call(app, "aigod_age_get")
    slot = fake_world.ext[STATE_KEY]["slot"]
    fake_world.next_age_id = "age_wonders"

    await call(app, "aigod_age_get")

    assert wheel(fake_world)[(slot + 1) % AGE_SLOTS] == "age_wonders"


async def test_the_wheel_realigns_to_the_empty_age_placeholder(
    app: Starlette, fake_world: FakeWorld
) -> None:
    """An empty next slot reports `age_unknown`; the wheel must say the same."""
    await call(app, "aigod_age_get")
    slot = fake_world.ext[STATE_KEY]["slot"]
    fake_world.next_age_id = "age_unknown"

    _, body = await call(app, "aigod_age_get")

    assert wheel(fake_world)[(slot + 1) % AGE_SLOTS] == "age_unknown"
    assert AgeStatus.model_validate(body["result"]).next_id == "age_unknown"


async def test_age_set_rejects_unknown_age_with_suggestions(
    app: Starlette,
) -> None:
    status, body = await call(app, "aigod_age_set", {"age_id": "age_choas", "when": "now"})
    assert status == 400
    assert body["error"]["code"] == "UNKNOWN_ASSET"
    assert "age_chaos" in body["error"]["did_you_mean"]
    assert len(body["error"]["did_you_mean"]) <= 5


async def test_age_set_rejects_the_placeholder_age(app: Starlette) -> None:
    """`age_unknown` is the empty-slot placeholder, so the game would pick a random age."""
    status, body = await call(app, "aigod_age_set", {"age_id": "age_unknown", "when": "now"})
    assert status == 400
    assert body["error"]["code"] == "BAD_ARGS"
    assert "placeholder" in body["error"]["message"]


async def test_age_set_needs_an_age_and_a_known_when(app: Starlette) -> None:
    assert (await call(app, "aigod_age_set", {"when": "now"}))[1]["error"]["code"] == "BAD_ARGS"
    status, body = await call(app, "aigod_age_set", {"age_id": "age_chaos", "when": "later"})
    assert (status, body["error"]["code"]) == (400, "BAD_ARGS")
    assert "next" in body["error"]["message"]


async def test_age_set_accepts_both_when_values(app: Starlette, fake_world: FakeWorld) -> None:
    for when in ("next", "now"):
        status, _ = await call(app, "aigod_age_set", {"age_id": "age_sun", "when": when})
        assert status == 200, when


# World and metadata.


@pytest.mark.parametrize(
    "name",
    ["aigod_laws_list", "aigod_law_set", "aigod_age_get", "aigod_age_set"],
)
async def test_every_command_needs_a_world(
    app: Starlette, fake_world: FakeWorld, name: str
) -> None:
    fake_world.world_loaded = False
    args = {
        "aigod_law_set": {"law_id": "world_law_hunger", "enabled": True},
        "aigod_age_set": {"age_id": "age_chaos", "when": "now"},
    }.get(name, {})
    status, body = await call(app, name, args)
    assert (status, body["error"]["code"]) == (422, "GAME_REJECTED"), name
    assert body["error"]["message"] == "no world loaded"


async def test_every_command_needs_a_token(app: Starlette) -> None:
    for name in ("aigod_laws_list", "aigod_age_get"):
        status, body = await call(app, name, token="wrong")
        assert (status, body["error"]["code"]) == (401, "UNAUTHORIZED"), name


async def test_capabilities_lists_the_law_and_age_commands(app: Starlette) -> None:
    import httpx

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://fake") as client:
        response = await client.get(
            "/capabilities", headers={"Authorization": f"Bearer {DEFAULT_TOKEN}"}
        )
    commands = {command["name"]: command for command in response.json()["commands"]}
    assert commands["aigod_laws_list"]["category"] == "read"
    assert commands["aigod_law_set"]["category"] == "action"
    assert commands["aigod_age_get"]["category"] == "read"
    assert commands["aigod_age_set"]["category"] == "action"
    assert commands["aigod_law_set"]["schema"]["required"] == ["law_id", "enabled"]
    assert commands["aigod_age_set"]["schema"]["properties"]["when"]["enum"] == ["next", "now"]
    assert commands["aigod_age_set"]["schema"]["required"] == ["age_id", "when"]


async def test_laws_and_the_current_age_survive_save_and_load(
    app: Starlette, fake_world: FakeWorld
) -> None:
    """Law switches and the age id are world state, so a save restores them."""
    await call(app, "aigod_law_set", {"law_id": "world_law_hunger", "enabled": False})
    await call(app, "aigod_age_set", {"age_id": "age_chaos", "when": "now"})
    await call(app, "save_world", {"folder": "laws"})
    await call(app, "aigod_law_set", {"law_id": "world_law_hunger", "enabled": True})
    await call(app, "aigod_age_set", {"age_id": "age_ice", "when": "now"})
    await call(app, "load_world", {"path": "/saves/laws"})

    _, laws = await call(app, "aigod_laws_list")
    assert {law.id: law.enabled for law in LawsResult.model_validate(laws["result"]).laws}[
        "world_law_hunger"
    ] is False
    _, age = await call(app, "aigod_age_get")
    assert AgeStatus.model_validate(age["result"]).current_id == "age_chaos"


async def test_the_client_maps_an_unknown_law_to_bad_args(bridge: FakeBridgeClient) -> None:
    with pytest.raises(HubError) as caught:
        await bridge.call("aigod_law_set", {"law_id": "world_law_nope", "enabled": True})
    assert caught.value.code is HubErrorCode.BAD_ARGS
    assert caught.value.detail["bridge_code"] == "UNKNOWN_ASSET"
    assert caught.value.detail["did_you_mean"]


async def test_the_client_reads_laws_and_ages(bridge: FakeBridgeClient) -> None:
    laws = await bridge.call("aigod_laws_list", {})
    assert LawsResult.model_validate(laws).laws
    age = await bridge.call("aigod_age_get", {})
    assert AgeStatus.model_validate(age).current_id


def test_the_fixture_world_keeps_laws_and_ages() -> None:
    """The handler modules and the fixture agree on the catalogs they share."""
    world = make_world(seed=1)
    assert [law.id for law in world.laws] == WORLD_LAWS
    assert world.age_id == AGES[0]
    assert FakeBridgeError("BAD_ARGS", "x").code == "BAD_ARGS"
    assert LawEntry(id="world_law_hunger", enabled=True).enabled


# The live check, run against the fake bridge instead of the game.


@pytest.fixture
def g05_laws(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    import importlib
    from pathlib import Path

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    return importlib.import_module("livecheck.checks.g05_laws")


async def test_the_live_check_passes_against_the_fake(
    g05_laws: ModuleType, bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    questions: list[str] = []

    def ask(question: str) -> bool:
        questions.append(question)
        return True

    steps = await g05_laws.run(bridge, ask)

    assert all(passed for _, passed, detail in steps if not detail.startswith("skipped")), steps
    # Three visual prompts: law off, law on, the current age.
    assert len(questions) == 3
    # Every prompt says the window has to be reopened: an open window does not refresh.
    assert questions[0].startswith("Close and reopen the laws window.")
    assert questions[1].startswith("Close and reopen the laws window.")
    assert questions[2].startswith("Close and reopen the age window.")
    # The age moved, and the check says it cannot be put back exactly.
    assert any("cannot be restored exactly" in detail for _, _, detail in steps)
    # `when=next` ran and echoed the age that was queued.
    assert any(
        name.startswith("aigod_age_set age_") and name.endswith(" next") for name, _, _ in steps
    )
    # The law ends the run the way the check found it.
    assert law_of(fake_world, g05_laws.LAW_ID).enabled is True


async def test_the_live_check_restores_the_law_when_a_step_fails(
    g05_laws: ModuleType, bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    """A failure while the law is off still puts it back the way the check found it."""
    law_of(fake_world, g05_laws.LAW_ID).enabled = True
    real_call = bridge.call
    law_sets = 0

    async def failing_on_toggle(name: str, args: dict[str, Any] | None = None) -> Any:
        nonlocal law_sets
        if name == "aigod_law_set" and args is not None and args.get("law_id") == g05_laws.LAW_ID:
            law_sets += 1
            if law_sets == 2:
                # Turning the law back on fails, so it stays off into the finally block.
                raise HubError(HubErrorCode.INTERNAL, "boom", {"bridge_code": "GAME_CRASH"})
        return await real_call(name, args)

    bridge.call = failing_on_toggle  # type: ignore[method-assign]
    steps = await g05_laws.run(bridge, lambda _: True)

    assert any(name == f"{g05_laws.LAW_ID} on" and not passed for name, passed, _ in steps), steps
    assert any(name == f"{g05_laws.LAW_ID} restored" and passed for name, passed, _ in steps), steps
    assert law_of(fake_world, g05_laws.LAW_ID).enabled is True


async def test_the_live_check_picks_another_age_when_chaos_is_current(
    g05_laws: ModuleType, bridge: FakeBridgeClient
) -> None:
    await bridge.call("aigod_age_set", {"age_id": g05_laws.AGE_NOW, "when": "now"})

    steps = await g05_laws.run(bridge, lambda _: True)

    moved = [name for name, _, _ in steps if name.startswith("aigod_age_set age_")]
    assert f"aigod_age_set {g05_laws.AGE_FALLBACK} now" in moved
    assert all(passed for _, passed, _ in steps), steps
