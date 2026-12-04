"""Event tools (h09): subscriptions, buffers, long polls, and the stored log.

Every test drives the handlers through `ToolSpec.params` and `ToolSpec.handler`,
the way the pipeline does, so the argument bounds and the result shapes are the
real ones. The compact event shape is checked field by field.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter
from typing import Any

import pytest
from pydantic import ValidationError

from aigod.contracts.common import Role
from aigod.contracts.config import GodConfig, HubConfig, ImportanceConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.app import build_app
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode
from aigod.core.testing import TEST_GOD_TOKEN_ENV, FixedClock, make_test_config_dir
from aigod.events.bus import InMemoryEventBus
from aigod.gods.permissions import can_use
from aigod.gods.registry import GodIdentity
from aigod.tools import ToolContext, ToolResult, load_all

WALL = datetime(2026, 12, 4, 12, 0, 0, tzinfo=UTC)
IMPORTANCE = ImportanceConfig(importance={}, attribution={})
EVENT_TOOLS = {"subscribe", "unsubscribe", "wait_events", "recent_events"}
COMPACT_FIELDS = {"seq", "type", "year", "text", "x", "y", "caused_by", "importance"}
GOD_TOKEN = "h09-test-god"


@pytest.fixture
def registry():
    return load_all()


@pytest.fixture
def episode(tmp_path) -> Episode:
    return Episode.create(tmp_path, "live", now=WALL)


@pytest.fixture
def bus(episode: Episode) -> InMemoryEventBus:
    return InMemoryEventBus(episode, IMPORTANCE, clock_of=lambda: FixedClock(WALL, rec=3.0))


@pytest.fixture
def box(bus: InMemoryEventBus, episode: Episode) -> ServiceContainer:
    """The ports the event tools read: the bus, the episode, and the clock."""
    container = ServiceContainer()
    container.set("event_bus", bus)
    container.set("episode", episode)
    container.set("clock", FixedClock(WALL, rec=3.0))
    return container


def context(box: ServiceContainer, god_id: str = "ignis") -> ToolContext:
    """A caller over `box`. These handlers never touch the bridge."""
    config = GodConfig(id=god_id, role=Role.god, token_env="AIGOD_H09_TEST", persona="tester")
    return ToolContext(
        god=GodIdentity(god_id=god_id, role=Role.god, patron_kingdom_id=None, config=config),
        container=box,
        episode=box.get("episode"),
        clock=FixedClock(WALL, rec=3.0),
        bridge=None,  # type: ignore[arg-type]
    )


async def run(registry, ctx: ToolContext, name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Validate like the pipeline does, then call the handler."""
    spec = registry.get(name)
    result: ToolResult = await spec.handler(ctx, spec.params.model_validate(args))
    return result.data


async def publish(
    bus: InMemoryEventBus,
    event_type: str = "king_killed",
    *,
    text: str = "a king died",
    **fields: Any,
) -> None:
    await bus.publish_hub(event_type, text=text, **fields)


# --- registration ---------------------------------------------------------------------------


def test_the_four_tools_are_free_and_open_to_every_role(registry) -> None:
    for name in EVENT_TOOLS:
        spec = registry.get(name)
        assert spec.group == "events"
        assert spec.acting is False
        assert spec.roles is None
        assert spec.price_key is None
        assert all(can_use(role, spec) for role in Role)


def test_no_event_tool_takes_an_intent(registry) -> None:
    for name in EVENT_TOOLS:
        assert "intent" not in registry.get(name).input_schema().get("properties", {})


# --- subscribe and unsubscribe --------------------------------------------------------------


async def test_subscribe_returns_an_id_and_the_count(registry, box) -> None:
    ctx = context(box)
    first = await run(registry, ctx, "subscribe", {"filter": {"min_importance": 40}})
    assert first == {"subscription_id": "s1", "subscription_count": 1}
    second = await run(registry, ctx, "subscribe", {})
    assert second == {"subscription_id": "s2", "subscription_count": 2}


async def test_subscribe_without_a_filter_takes_everything(registry, box, bus) -> None:
    ctx = context(box)
    await run(registry, ctx, "subscribe", {})
    await publish(bus, "city_new", importance=25)
    result = await run(registry, ctx, "wait_events", {"timeout_s": 1})
    assert result["count"] == 1


async def test_the_sixth_subscription_is_refused(registry, box) -> None:
    ctx = context(box)
    for index in range(5):
        assert (await run(registry, ctx, "subscribe", {}))["subscription_id"] == f"s{index + 1}"
    with pytest.raises(HubError) as error:
        await run(registry, ctx, "subscribe", {})
    assert error.value.code == HubErrorCode.RATE_LIMITED
    assert error.value.detail["max"] == 5
    assert len(error.value.detail["subscriptions"]) == 5


async def test_an_unsubscribe_makes_room_for_a_new_subscription(registry, box) -> None:
    ctx = context(box)
    for _ in range(5):
        await run(registry, ctx, "subscribe", {})
    await run(registry, ctx, "unsubscribe", {"subscription_id": "s1"})
    received = await run(registry, ctx, "subscribe", {})
    assert received == {"subscription_id": "s6", "subscription_count": 5}


async def test_unsubscribe_stops_delivery_and_drops_the_buffer(registry, box, bus) -> None:
    ctx = context(box)
    subscription_id = (await run(registry, ctx, "subscribe", {}))["subscription_id"]
    await publish(bus, "king_killed", importance=70)
    await run(registry, ctx, "unsubscribe", {"subscription_id": subscription_id})
    with pytest.raises(HubError) as error:
        await run(
            registry, ctx, "wait_events", {"subscription_id": subscription_id, "timeout_s": 0}
        )
    assert error.value.code == HubErrorCode.NOT_FOUND
    await run(registry, ctx, "subscribe", {})
    assert (await run(registry, ctx, "wait_events", {"timeout_s": 0}))["events"] == []


async def test_another_gods_subscription_is_not_found(registry, box) -> None:
    ignis, grug = context(box, "ignis"), context(box, "grug")
    subscription_id = (await run(registry, ignis, "subscribe", {}))["subscription_id"]
    for name, args in (
        ("wait_events", {"subscription_id": subscription_id, "timeout_s": 0}),
        ("unsubscribe", {"subscription_id": subscription_id}),
    ):
        with pytest.raises(HubError) as error:
            await run(registry, grug, name, args)
        assert error.value.code == HubErrorCode.NOT_FOUND
    assert (await run(registry, ignis, "unsubscribe", {"subscription_id": subscription_id}))["ok"]


# --- wait_events ----------------------------------------------------------------------------


async def test_wait_returns_buffered_events_at_once(registry, box, bus) -> None:
    ctx = context(box)
    await run(registry, ctx, "subscribe", {})
    await publish(bus, "king_killed", importance=70)
    start = perf_counter()
    result = await run(registry, ctx, "wait_events", {"timeout_s": 5})
    assert perf_counter() - start < 1.0
    assert result["timed_out"] is False
    assert result["count"] == 1
    assert result["events"][0]["type"] == "king_killed"


async def test_wait_times_out_with_an_empty_list(registry, box) -> None:
    ctx = context(box)
    await run(registry, ctx, "subscribe", {})
    start = perf_counter()
    result = await run(registry, ctx, "wait_events", {"timeout_s": 0.05})
    assert perf_counter() - start < 1.0
    assert result == {"events": [], "count": 0, "timed_out": True}


async def test_wait_returns_as_soon_as_an_event_arrives(registry, box, bus) -> None:
    ctx = context(box)
    await run(registry, ctx, "subscribe", {})
    waiter = asyncio.create_task(run(registry, ctx, "wait_events", {"timeout_s": 5}))
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert not waiter.done()
    await publish(bus, "king_killed", importance=70)
    result = await asyncio.wait_for(waiter, timeout=2)
    assert result["count"] == 1
    assert result["timed_out"] is False


async def test_a_wait_does_not_stop_the_event_loop(registry, box, bus) -> None:
    ctx = context(box)
    await run(registry, ctx, "subscribe", {})
    waiter = asyncio.create_task(run(registry, ctx, "wait_events", {"timeout_s": 5}))
    ticks = 0

    async def tick() -> None:
        nonlocal ticks
        for _ in range(5):
            await asyncio.sleep(0)
            ticks += 1

    await tick()
    assert ticks == 5
    waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter


async def test_buffered_events_survive_between_calls(registry, box, bus) -> None:
    ctx = context(box)
    await run(registry, ctx, "subscribe", {})
    await publish(bus, "king_killed", importance=70)
    await publish(bus, "city_new", importance=25)
    first = await run(registry, ctx, "wait_events", {"timeout_s": 0, "max": 1})
    second = await run(registry, ctx, "wait_events", {"timeout_s": 0})
    assert first["count"] == 1 and second["count"] == 1
    assert first["events"][0]["seq"] < second["events"][0]["seq"]
    assert (await run(registry, ctx, "wait_events", {"timeout_s": 0}))["events"] == []


async def test_wait_without_a_subscription_is_not_found(registry, box) -> None:
    with pytest.raises(HubError) as error:
        await run(registry, context(box), "wait_events", {"timeout_s": 0})
    assert error.value.code == HubErrorCode.NOT_FOUND
    assert "subscribe" in error.value.message


async def test_wait_by_subscription_id_returns_only_that_feed(registry, box, bus) -> None:
    ctx = context(box)
    await run(registry, ctx, "subscribe", {"filter": {"types": ["king_*"]}})
    cities = (await run(registry, ctx, "subscribe", {"filter": {"types": ["city_*"]}}))[
        "subscription_id"
    ]
    await publish(bus, "king_killed", importance=70)
    await publish(bus, "city_new", importance=25)
    only_cities = await run(
        registry, ctx, "wait_events", {"subscription_id": cities, "timeout_s": 0}
    )
    assert [event["type"] for event in only_cities["events"]] == ["city_new"]
    rest = await run(registry, ctx, "wait_events", {"timeout_s": 0})
    assert [event["type"] for event in rest["events"]] == ["king_killed"]


# --- filters --------------------------------------------------------------------------------


async def test_a_subscription_filter_matches_importance(registry, box, bus) -> None:
    ctx = context(box)
    await run(registry, ctx, "subscribe", {"filter": {"min_importance": 60}})
    await publish(bus, "city_new", importance=25)
    await publish(bus, "king_killed", importance=70)
    result = await run(registry, ctx, "wait_events", {"timeout_s": 0})
    assert [event["type"] for event in result["events"]] == ["king_killed"]


async def test_a_subscription_filter_matches_near(registry, box, bus) -> None:
    ctx = context(box)
    await run(registry, ctx, "subscribe", {"filter": {"near": {"x": 10, "y": 10, "r": 5}}})
    await publish(bus, "city_new", importance=25, x=30, y=30)
    await publish(bus, "city_new", importance=25, x=12, y=12)
    await publish(bus, "city_new", importance=25, x=10, y=8)
    await publish(bus, "city_new", importance=25)
    result = await run(registry, ctx, "wait_events", {"timeout_s": 0})
    assert [(event["x"], event["y"]) for event in result["events"]] == [(12, 12), (10, 8)]


async def test_a_subscription_filter_matches_types_kingdoms_and_sources(registry, box, bus) -> None:
    ctx = context(box)
    await run(
        registry,
        ctx,
        "subscribe",
        {"filter": {"types": ["king_*"], "kingdom_ids": [12], "sources": ["hub"]}},
    )
    await publish(bus, "king_killed", importance=70, kingdom_ids=[12])
    await publish(bus, "king_killed", importance=70, kingdom_ids=[7])
    await publish(bus, "city_new", importance=25, kingdom_ids=[12])
    result = await run(registry, ctx, "wait_events", {"timeout_s": 0})
    assert [event["seq"] for event in result["events"]] == [1]


# --- two gods -------------------------------------------------------------------------------


async def test_two_gods_have_independent_buffers(registry, box, bus) -> None:
    ignis, grug = context(box, "ignis"), context(box, "grug")
    await run(registry, ignis, "subscribe", {})
    await run(registry, grug, "subscribe", {"filter": {"min_importance": 60}})
    await publish(bus, "king_killed", importance=70)
    await publish(bus, "city_new", importance=25)
    ignis_events = await run(registry, ignis, "wait_events", {"timeout_s": 0})
    grug_events = await run(registry, grug, "wait_events", {"timeout_s": 0})
    assert [event["type"] for event in ignis_events["events"]] == ["king_killed", "city_new"]
    assert [event["type"] for event in grug_events["events"]] == ["king_killed"]


# --- the 500 event bound --------------------------------------------------------------------


async def test_a_gods_buffer_keeps_the_newest_500_events(registry, box, bus) -> None:
    ctx = context(box)
    await run(registry, ctx, "subscribe", {})
    for index in range(510):
        await publish(bus, "city_new", text=f"event {index}", importance=25)
    seen: list[dict[str, Any]] = []
    while True:
        page = await run(registry, ctx, "wait_events", {"timeout_s": 0, "max": 50})
        if not page["events"]:
            break
        seen += page["events"]
    assert len(seen) == 500
    assert seen[0]["seq"] == 11
    assert seen[-1]["seq"] == 510


# --- the compact shape ----------------------------------------------------------------------


async def test_events_reach_models_compact(registry, box, bus) -> None:
    ctx = context(box)
    await run(registry, ctx, "subscribe", {})
    await publish(
        bus,
        "king_killed",
        text="King Bob of Aletalda was killed by Grug",
        importance=70,
        x=12,
        y=80,
        caused_by="ignis",
        kingdom_ids=[12],
        actor_ids=[5531],
        params={"special1": "Aletalda"},
    )
    event = (await run(registry, ctx, "wait_events", {"timeout_s": 0}))["events"][0]
    assert set(event) == COMPACT_FIELDS
    assert event == {
        "seq": 1,
        "type": "king_killed",
        "year": 0,
        "text": "King Bob of Aletalda was killed by Grug",
        "x": 12,
        "y": 80,
        "caused_by": "ignis",
        "importance": 70,
    }


# --- recent_events --------------------------------------------------------------------------


async def test_recent_events_skips_events_below_the_default_importance(registry, box, bus) -> None:
    ctx = context(box)
    await publish(bus, "city_new", importance=25)
    await publish(bus, "king_killed", importance=70)
    result = await run(registry, ctx, "recent_events", {})
    assert [event["type"] for event in result["events"]] == ["king_killed"]
    assert result["next_after_seq"] == 2
    assert set(result["events"][0]) == COMPACT_FIELDS


async def test_recent_events_returns_the_newest_matches(registry, box, bus) -> None:
    ctx = context(box)
    for importance in (25, 45, 70):
        await publish(bus, "city_new", importance=importance)
    result = await run(registry, ctx, "recent_events", {"min_importance": 0, "limit": 2})
    assert [event["importance"] for event in result["events"]] == [45, 70]
    assert result["count"] == 2 and result["next_after_seq"] == 3


async def test_after_seq_pages_forward_without_gaps(registry, box, bus) -> None:
    ctx = context(box)
    for _ in range(3):
        await publish(bus, "king_killed", importance=70)
    first = await run(registry, ctx, "recent_events", {"after_seq": 0, "limit": 2})
    assert [event["seq"] for event in first["events"]] == [1, 2]
    assert first["next_after_seq"] == 2
    second = await run(registry, ctx, "recent_events", {"after_seq": first["next_after_seq"]})
    assert [event["seq"] for event in second["events"]] == [3]
    assert (await run(registry, ctx, "recent_events", {"after_seq": 3}))["events"] == []


async def test_recent_events_needs_no_subscription(registry, box, bus) -> None:
    await publish(bus, "king_killed", importance=70)
    result = await run(registry, context(box), "recent_events", {})
    assert result["count"] == 1


# --- argument bounds ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("wait_events", {"timeout_s": 60.5}),
        ("wait_events", {"timeout_s": -1}),
        ("wait_events", {"max": 51}),
        ("wait_events", {"max": 0}),
        ("recent_events", {"limit": 51}),
        ("recent_events", {"limit": 0}),
        ("recent_events", {"after_seq": -1}),
        ("recent_events", {"min_importance": 101}),
        ("subscribe", {"filter": {"min_importance": 101}}),
        ("subscribe", {"filter": {"near": {"x": 1, "y": 1, "r": -1}}}),
        ("subscribe", {"filter": {"sources": ["wind"]}}),
        ("subscribe", {"filter": {"unknown": 1}}),
    ],
)
def test_out_of_range_arguments_are_rejected(registry, name, args) -> None:
    with pytest.raises(ValidationError):
        registry.get(name).params.model_validate(args)


def test_the_limits_themselves_are_accepted(registry) -> None:
    wait = registry.get("wait_events").params.model_validate({"timeout_s": 60, "max": 50})
    assert (wait.timeout_s, wait.max) == (60, 50)
    recent = registry.get("recent_events").params.model_validate({"limit": 50})
    assert (recent.limit, recent.min_importance) == (50, 40)
    assert registry.get("recent_events").params.model_validate({}).limit == 20


# --- a hub without an event bus -------------------------------------------------------------


async def test_a_hub_without_an_event_bus_refuses_to_subscribe(registry, episode) -> None:
    container = ServiceContainer()
    container.set("episode", episode)
    with pytest.raises(HubError) as error:
        await run(registry, context(container), "subscribe", {})
    assert error.value.code == HubErrorCode.NOT_FOUND
    assert "event bus" in error.value.message


# --- pipeline: the store lives on the container ---------------------------------------------


@pytest.fixture
def hub_app(tmp_path: Path, monkeypatch, bridge):
    """A hub app with the real event bus, a fake game bridge, and one god."""
    cfg_dir = make_test_config_dir(tmp_path)
    monkeypatch.setenv("AIGOD_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv(TEST_GOD_TOKEN_ENV, GOD_TOKEN)
    monkeypatch.setenv("H09_BRIDGE_TOKEN", "h09-test-bridge")
    config = HubConfig.model_validate(
        {
            "hub": {
                "host": "127.0.0.1",
                "port": 8730,
                "episodes_dir": str(tmp_path / "episodes"),
                "data_dir": str(tmp_path / "data"),
            },
            "bridge": {"url": "http://127.0.0.1:8723", "token_env": "H09_BRIDGE_TOKEN"},
            "game": {"dir": str(tmp_path / "game"), "stats_db": str(tmp_path / "stats.s3db")},
            "events": {"poll_interval_s": 1.0},
            "snapshots": {"every_years": 25, "keep": 12, "pre_destructive": True},
            "obs": {"enabled": False, "url": "ws://127.0.0.1:4455", "password_env": "OBS_PASSWORD"},
            "tts": {"engine": "kokoro", "live_playback": False},
            "images": {"backend": "local_file"},
        }
    )
    app = build_app(config, episode_slug="events-test", config_dir=cfg_dir)
    app.container.set("bridge_port", bridge)
    return app


@pytest.fixture
def piped(hub_app):
    """The hub's bus and a call through the real tool pipeline."""
    identity = hub_app.container.get("god_registry").get("ignis")
    pipeline = hub_app.container.get("tool_pipeline")

    async def call(tool: str, args: dict[str, Any]) -> ToolResult:
        return await pipeline.call(identity, tool, args, via="runner")

    return hub_app.container.get("event_bus"), call


async def test_a_subscription_survives_between_pipeline_calls(piped) -> None:
    bus, call = piped
    subscribed = await call("subscribe", {"filter": {"min_importance": 60}})
    assert subscribed.data["subscription_id"] == "s1"
    await bus.publish_hub("king_killed", text="a king died", importance=70)
    polled = await call("wait_events", {"timeout_s": 0})
    assert polled.data["count"] == 1
    assert polled.data["events"][0]["type"] == "king_killed"


async def test_out_of_range_arguments_are_bad_args_through_the_pipeline(piped) -> None:
    _bus, call = piped
    with pytest.raises(HubError) as error:
        await call("wait_events", {"timeout_s": 61})
    assert error.value.code == HubErrorCode.BAD_ARGS
