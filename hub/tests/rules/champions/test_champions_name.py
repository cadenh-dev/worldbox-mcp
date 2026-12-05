"""`name_champion`: rename, traits, marker, event, state, money and validation (E3 r06)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from champions_support import (
    ALLY_ACTOR,
    IGNIS_ACTOR,
    NIX_ACTOR,
    FailingBridge,
    bad,
    bad_direct,
    balance,
    call,
    champion_row,
    decisions,
    direct,
    events_of,
    kill,
    mana_rows,
    manager,
    markers,
    stored,
)

from aigod.contracts.common import Role
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.gods.permissions import can_use

# --- registration ---------------------------------------------------------------------------


async def test_the_champion_tools_are_registered_in_the_rules_group(hub) -> None:
    registry = hub.container.get("tool_registry")
    naming = registry.get("name_champion")
    assert naming.group == "rules"
    assert naming.acting is True  # passes the turn gate and is logged
    assert naming.price_key == "name_champion"  # `[tool_tiers] name_champion = "major"`
    assert naming.roles is None  # the rules group: god and human
    command = registry.get("command_champion")
    assert command.acting is True
    assert command.price_key == "command_champion"
    listing = registry.get("champions")
    assert listing.group == "rules"
    assert listing.acting is False
    assert listing.price_key is None
    assert listing.roles == frozenset(Role)
    for name in ("name_champion", "command_champion"):
        spec = registry.get(name)
        assert can_use(Role.god, spec)
        assert can_use(Role.human, spec)
        assert not can_use(Role.observer, spec)
        assert not can_use(Role.narrator, spec)
        assert "intent" in spec.input_schema()["properties"]


async def test_an_observer_cannot_name_or_command_but_can_list(hub) -> None:
    await bad(
        hub,
        "watcher",
        "name_champion",
        {"actor_id": IGNIS_ACTOR, "title": "the Bold"},
        code=HubErrorCode.FORBIDDEN_ROLE,
    )
    await bad(
        hub,
        "watcher",
        "command_champion",
        {"action": "stop"},
        code=HubErrorCode.FORBIDDEN_ROLE,
    )
    assert (await call(hub, "watcher", "champions"))["total"] == 3


# --- naming ---------------------------------------------------------------------------------


async def test_name_champion_renames_favors_buffs_labels_and_publishes(hub, fake_world) -> None:
    assert await balance(hub) == 100  # gods.toml start

    data = await call(
        hub,
        "ignis",
        "name_champion",
        {"actor_id": IGNIS_ACTOR, "title": "  the Bold  ", "traits": ["fast", "strong"]},
    )

    assert data == {
        "actor_id": IGNIS_ACTOR,
        "name": "Cael, the Bold",
        "traits_added": ["fast", "strong"],
        "traits_rejected": [],
        "mana_left": 50,
    }

    actor = fake_world.actor(IGNIS_ACTOR)
    assert actor.name == "Cael, the Bold"
    assert actor.is_favorite is True
    assert {"fast", "strong"} <= set(actor.traits)

    (marker,) = markers(fake_world)
    assert marker["kind"] == "label"
    assert marker["actor_id"] == IGNIS_ACTOR
    assert marker["text"] == "ignis's champion"
    assert marker["color_hex"] == "#FFD700"
    assert marker["duration_s"] == 8.0
    assert marker["god_id"] == "ignis"

    (event,) = events_of(hub, "champion_named")
    assert event["source"] == "rules"
    assert event["caused_by"] == "ignis"
    assert event["year"] == 1
    assert event["actor_ids"] == [IGNIS_ACTOR]
    assert event["text"] == "ignis named Cael, the Bold as its champion"
    assert event["params"] == {
        "god_id": "ignis",
        "actor_id": IGNIS_ACTOR,
        "name": "Cael, the Bold",
        "title": "the Bold",
        "traits": ["fast", "strong"],
    }

    assert stored(hub)["champions"] == {
        "gods": {
            "ignis": {
                "actor_id": IGNIS_ACTOR,
                "name": "Cael, the Bold",
                "title": "the Bold",
                "named_year": 1,
                "state": "alive",
                "fell_year": None,
            }
        },
        "history": [],
    }

    # Charged the `major` tier by the pipeline, once.
    assert await balance(hub) == 50
    (row,) = mana_rows(hub)
    assert (row["god_id"], row["kind"], row["amount"]) == ("ignis", "reserve", 50)
    (record,) = [entry for entry in decisions(hub) if entry["tool"] == "name_champion"]
    assert (record["god_id"], record["ok"], record["cost"], record["via"]) == (
        "ignis",
        True,
        50,
        "mcp",
    )


async def test_the_label_uses_the_character_sheet_name_and_color(hub, monkeypatch, fake_world):
    store = hub.container.get("character_store")
    sheet = SimpleNamespace(name="Ignis", color_hex="#FF8800")
    monkeypatch.setattr(store, "get", lambda god_id: sheet)

    await call(hub, "ignis", "name_champion", {"actor_id": IGNIS_ACTOR, "title": "the Bold"})

    (marker,) = markers(fake_world)
    assert marker["text"] == "Ignis's champion"
    assert marker["color_hex"] == "#FF8800"


async def test_a_long_unit_name_is_cut_to_the_forty_characters_a_rename_takes(
    hub, fake_world
) -> None:
    fake_world.actor(IGNIS_ACTOR).name = "B" * 37

    data = await call(hub, "ignis", "name_champion", {"actor_id": IGNIS_ACTOR, "title": "the Bold"})

    assert len(data["name"]) == 40
    assert data["name"] == ("B" * 37 + ", the Bold")[:40]
    assert fake_world.actor(IGNIS_ACTOR).name == data["name"]


async def test_a_dead_or_unknown_actor_is_bad_args_and_costs_nothing(hub, fake_world) -> None:
    await bad(hub, "ignis", "name_champion", {"actor_id": 999, "title": "the Bold"})
    assert await balance(hub) == 100

    kill(fake_world, IGNIS_ACTOR)
    error = await bad(hub, "ignis", "name_champion", {"actor_id": IGNIS_ACTOR, "title": "the Bold"})
    assert str(IGNIS_ACTOR) in error.message

    assert await balance(hub) == 100  # refunded: nothing was written
    assert stored(hub).get("champions") is None
    assert events_of(hub, "champion_named") == []


async def test_a_failed_actor_set_refunds_the_mana_and_saves_nothing(hub, bridge) -> None:
    hub.container.set("bridge_port", FailingBridge(bridge, "aigod_actor_set"))

    await bad(hub, "ignis", "name_champion", {"actor_id": IGNIS_ACTOR, "title": "the Bold"})

    assert await balance(hub) == 100
    assert [row["kind"] for row in mana_rows(hub)] == ["reserve", "refund"]
    assert stored(hub).get("champions") is None
    assert events_of(hub, "champion_named") == []
    (record,) = [entry for entry in decisions(hub) if entry["tool"] == "name_champion"]
    assert (record["ok"], record["cost"]) == (False, 0)
    hub.container.set("bridge_port", bridge)
    assert (
        await call(hub, "ignis", "name_champion", {"actor_id": IGNIS_ACTOR, "title": "the Bold"})
    )["mana_left"] == 50


@pytest.mark.parametrize(
    ("second_god", "second_actor"),
    [("ignis", ALLY_ACTOR), ("nix", IGNIS_ACTOR)],
    ids=["same-god", "same-actor"],
)
async def test_concurrent_namings_charge_and_save_one_champion(
    hub, bridge, monkeypatch, second_god, second_actor
) -> None:
    # Let both calls reach the naming rule, even for a god with a pending major action.
    ledger = hub.container.get("mana_ledger")
    monkeypatch.setattr(ledger, "_check_cooldown", lambda god_id, tier: None)
    reading_actor = asyncio.Event()
    release_first = asyncio.Event()
    actor_reads = 0
    actor_writes = []
    original_call = bridge.call

    async def interleaved_call(name, args):
        nonlocal actor_reads
        if name == "aigod_actor_get":
            actor_reads += 1
            if actor_reads == 1:
                reading_actor.set()
                await release_first.wait()
        if name == "aigod_actor_set":
            actor_writes.append(args["actor_id"])
        return await original_call(name, args)

    monkeypatch.setattr(bridge, "call", interleaved_call)

    async def second_naming():
        await reading_actor.wait()
        try:
            return await call(
                hub, second_god, "name_champion", {"actor_id": second_actor, "title": "the Second"}
            )
        finally:
            release_first.set()

    first, second = await asyncio.wait_for(
        asyncio.gather(
            call(hub, "ignis", "name_champion", {"actor_id": IGNIS_ACTOR, "title": "the Bold"}),
            second_naming(),
            return_exceptions=True,
        ),
        timeout=5,
    )

    assert first["mana_left"] == 50
    assert isinstance(second, HubError)
    assert second.code == HubErrorCode.GAME_REJECTED
    assert actor_writes == [IGNIS_ACTOR]
    assert await balance(hub, "ignis") == 50
    assert await balance(hub, "nix") == 100
    assert [(r["kind"], r["amount"]) for r in mana_rows(hub)] == [
        ("reserve", 50),
        ("reserve", 50),
        ("refund", 50),
    ]
    assert stored(hub)["champions"]["gods"].keys() == {"ignis"}
    assert stored(hub)["champions"]["gods"]["ignis"]["actor_id"] == IGNIS_ACTOR


async def test_a_failed_save_after_rename_keeps_the_champion_and_charge(
    hub, fake_world, monkeypatch, caplog
) -> None:
    await direct(hub, "nix", "name_champion", {"actor_id": NIX_ACTOR, "title": "the Cruel"})
    previous = stored(hub)["champions"]
    state = hub.container.get("rules_state")

    async def fail_save(episode):
        raise OSError("simulated rules write failure")

    monkeypatch.setattr(state, "asave", fail_save)

    data = await call(hub, "ignis", "name_champion", {"actor_id": IGNIS_ACTOR, "title": "the Bold"})

    assert data["mana_left"] == 50
    assert fake_world.actor(IGNIS_ACTOR).is_favorite
    assert fake_world.actor(IGNIS_ACTOR).name == data["name"]
    row = champion_row(await call(hub, "watcher", "champions"), "ignis")
    assert (row["actor_id"], row["state"]) == (IGNIS_ACTOR, "alive")
    assert stored(hub)["champions"] == previous
    assert state.get("champions") == previous
    (row,) = mana_rows(hub)
    assert (row["kind"], row["amount"]) == ("reserve", 50)
    (record,) = decisions(hub)
    assert (record["ok"], record["cost"]) == (True, 50)
    assert "could not save the champion of ignis" in caplog.text


@pytest.mark.parametrize("command", ["aigod_actor_get", "aigod_actor_set", "aigod_marker_show"])
async def test_cancellation_preserves_the_charge_only_after_rename(
    hub, bridge, fake_world, monkeypatch, command
) -> None:
    entered = asyncio.Event()
    release = asyncio.Event()
    original_call = bridge.call

    async def paused_call(name, args):
        result = await original_call(name, args)
        if name == command:
            entered.set()
            await release.wait()
        return result

    monkeypatch.setattr(bridge, "call", paused_call)
    args = {"actor_id": IGNIS_ACTOR, "title": "the Bold"}
    naming = asyncio.create_task(call(hub, "ignis", "name_champion", args))
    try:
        await asyncio.wait_for(entered.wait(), timeout=5)
        naming.cancel()
        await asyncio.sleep(0)
    finally:
        release.set()

    if command == "aigod_actor_get":
        with pytest.raises(asyncio.CancelledError):
            await naming
        assert await balance(hub) == 100
        assert not fake_world.actor(IGNIS_ACTOR).is_favorite
        assert stored(hub).get("champions") is None
        assert [row["kind"] for row in mana_rows(hub)] == ["reserve", "refund"]
        assert (await call(hub, "ignis", "name_champion", args))["mana_left"] == 50
    else:
        assert (await naming)["mana_left"] == 50
        assert fake_world.actor(IGNIS_ACTOR).is_favorite
        assert stored(hub)["champions"]["gods"]["ignis"]["actor_id"] == IGNIS_ACTOR
        assert [row["kind"] for row in mana_rows(hub)] == ["reserve"]


async def test_one_live_champion_per_god(hub, fake_world) -> None:
    # `direct` keeps the `major` tier cooldown out of the way: this is about the rule.
    await direct(hub, "ignis", "name_champion", {"actor_id": IGNIS_ACTOR, "title": "the Bold"})

    error = await bad_direct(
        hub,
        "ignis",
        "name_champion",
        {"actor_id": ALLY_ACTOR, "title": "the Second"},
        code=HubErrorCode.GAME_REJECTED,
    )

    assert "already have a champion" in error.message
    assert fake_world.actor(ALLY_ACTOR).name == "Gala"  # untouched


async def test_an_actor_can_be_the_champion_of_only_one_god(hub, fake_world) -> None:
    await direct(hub, "ignis", "name_champion", {"actor_id": IGNIS_ACTOR, "title": "the Bold"})

    error = await bad_direct(
        hub,
        "nix",
        "name_champion",
        {"actor_id": IGNIS_ACTOR, "title": "the Cruel"},
        code=HubErrorCode.GAME_REJECTED,
    )

    assert error.detail == {"god_id": "ignis"}
    assert "ignis" in error.message


@pytest.mark.parametrize("title", ["", "   ", "x" * 25, "bad\ntitle"])
async def test_a_bad_title_is_bad_args(hub, title) -> None:
    await bad(hub, "ignis", "name_champion", {"actor_id": IGNIS_ACTOR, "title": title})
    assert await balance(hub) == 100  # refused before any mana was taken


async def test_a_title_of_twenty_four_characters_is_accepted(hub) -> None:
    data = await direct(hub, "ignis", "name_champion", {"actor_id": IGNIS_ACTOR, "title": "t" * 24})
    assert data["name"] == "Cael, " + "t" * 24


@pytest.mark.parametrize(
    "traits",
    [
        ["fast", "strong", "tough", "wise"],
        ["dragon"],
        [""],
    ],
)
async def test_bad_traits_are_bad_args(hub, traits) -> None:
    await bad(
        hub,
        "ignis",
        "name_champion",
        {"actor_id": IGNIS_ACTOR, "title": "the Bold", "traits": traits},
    )


async def test_a_repeated_trait_id_counts_once(hub) -> None:
    data = await direct(
        hub,
        "ignis",
        "name_champion",
        {"actor_id": IGNIS_ACTOR, "title": "the Bold", "traits": ["fast", "fast"]},
    )
    assert data["traits_added"] == ["fast"]


async def test_a_trait_this_game_lacks_is_dropped_and_reported(hub, fake_world) -> None:
    data = await direct(
        hub,
        "ignis",
        "name_champion",
        {"actor_id": IGNIS_ACTOR, "title": "the Bold", "traits": ["regeneration", "fast"]},
    )

    assert data["traits_added"] == ["fast"]
    assert data["traits_rejected"] == [{"id": "regeneration", "reason": "unknown trait"}]
    assert "regeneration" not in fake_world.actor(IGNIS_ACTOR).traits
    assert manager(hub)._catalog is not None  # the catalog is read once per episode


async def test_a_trait_the_game_refuses_is_reported(hub) -> None:
    # The fixture actor 3 already has `wise`, so the game refuses it.
    data = await direct(
        hub,
        "ignis",
        "name_champion",
        {"actor_id": IGNIS_ACTOR, "title": "the Bold", "traits": ["wise", "fast"]},
    )

    assert data["traits_added"] == ["fast"]
    assert data["traits_rejected"] == [{"id": "wise", "reason": "game refused"}]
    assert champion_row(await call(hub, "ignis", "champions"), "ignis")["state"] == "alive"


async def test_a_marker_error_is_logged_not_raised(hub, bridge, fake_world) -> None:
    hub.container.set("bridge_port", FailingBridge(bridge, "aigod_marker_show"))

    data = await call(hub, "ignis", "name_champion", {"actor_id": IGNIS_ACTOR, "title": "the Bold"})

    assert data["name"] == "Cael, the Bold"
    assert await balance(hub) == 50  # the naming happened, so the mana is spent
    assert stored(hub)["champions"]["gods"]["ignis"]["state"] == "alive"
    assert len(events_of(hub, "champion_named")) == 1
    assert markers(fake_world) == []


async def test_a_failed_trait_change_is_reported_not_raised(hub, bridge) -> None:
    hub.container.set("bridge_port", FailingBridge(bridge, "aigod_actor_traits"))

    data = await call(
        hub,
        "ignis",
        "name_champion",
        {"actor_id": IGNIS_ACTOR, "title": "the Bold", "traits": ["fast"]},
    )

    assert data["traits_added"] == []
    assert data["traits_rejected"] == [{"id": "fast", "reason": "trait change failed"}]
    assert stored(hub)["champions"]["gods"]["ignis"]["state"] == "alive"


async def test_a_named_champion_is_reported_by_champions(hub) -> None:
    page = await call(hub, "watcher", "champions")
    assert champion_row(page, "nix")["state"] == "none"

    await direct(hub, "nix", "name_champion", {"actor_id": NIX_ACTOR, "title": "the Cruel"})

    row = champion_row(await call(hub, "watcher", "champions"), "nix")
    assert row["actor_id"] == NIX_ACTOR
    assert row["name"] == "Orla, the Cruel"
    assert row["named_year"] == 1
