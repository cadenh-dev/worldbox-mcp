"""Exercise runner turns through the real tool pipeline and a fake WorldBox bridge."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from functools import partial
from unittest.mock import AsyncMock

import pytest
from fakes.scripted_llm import ScriptedLlm

from aigod.contracts.config import HubRunnerConfig, RunnerConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.ports import LlmResponse, LlmToolCall
from aigod.core.app import build_app
from aigod.core.config import load_hub_config
from aigod.core.testing import TEST_GOD_TOKEN_ENV, FixedClock, make_test_config_dir
from aigod.events.subscriptions import SubscriptionStore, read_recent
from aigod.runner import service
from aigod.runner.budget import Budget
from aigod.runner.llm import LlmRequestError, ModelPrice, OpenAICompatClient
from aigod.runner.loop import GodLoop, publish_stop

ROUTINE = "test:routine"
MAJOR = "test:major"
RUNNER = RunnerConfig(
    enabled=True,
    routine_model=ROUTINE,
    major_model=MAJOR,
    budget_usd=2,
    think_every_s=20,
)
PRICE = ModelPrice(
    input_usd_per_million=0,
    output_usd_per_million=1000,
    max_input_tokens=10_000,
)
START = datetime(2026, 12, 4, tzinfo=UTC)


@pytest.fixture
def runner_app(tmp_path, monkeypatch, config_dir, bridge):
    directory = make_test_config_dir(tmp_path)
    monkeypatch.setenv(TEST_GOD_TOKEN_ENV, "runner-test-god")
    config = load_hub_config(config_dir / "hub.toml")
    config.hub.episodes_dir = str(tmp_path / "episodes")
    config.hub.data_dir = str(tmp_path / "data")
    config.tts.engine = "null"
    app = build_app(config, config_dir=directory)
    app.container.set("bridge_port", bridge)
    app.container.set("clock", FixedClock(START))
    return app


def cast_call(call_id="cast-1", **kwargs):
    return LlmToolCall(
        id=call_id, name="cast", args={"power_id": "bless", "x": 30, "y": 31, **kwargs}
    )


def reply(*calls, output_tokens=2):
    return LlmResponse(
        content=None, model=ROUTINE, tokens_in=100, tokens_out=output_tokens, tool_calls=list(calls)
    )


def make_loop(app, script, *, god_cap=2, episode_cap=4, **kwargs):
    fake = ScriptedLlm(script)
    container = app.container
    budget = Budget(
        episode_cap,
        {"ignis": god_cap},
        {ROUTINE: PRICE, MAJOR: PRICE},
        container.get("episode").path / "runner_usage.jsonl",
    )
    loop = GodLoop(container, "ignis", RUNNER, {ROUTINE: fake, MAJOR: fake}, budget, **kwargs)
    return loop, fake, container.get("god_registry").get("ignis")


def events(app):
    path = app.container.get("episode").path / "events.jsonl"
    return read_recent(path, after_seq=None, limit=50, min_importance=0)


def stopped_events(app):
    return [event for event in events(app) if event.type == "runner_stopped"]


async def test_cast_wait_speak_and_record_usage(runner_app, fake_world):
    waiting = LlmToolCall(id="wait-1", name="wait_events", args={"timeout_s": 0})
    speaking = LlmToolCall(id="speak-1", name="speak", args={"text": "The blessing is done."})
    loop, fake, identity = make_loop(
        runner_app,
        [
            reply(cast_call(intent="Help the village")),
            reply(waiting),
            reply(speaking),
            reply(),
        ],
    )
    # A god can opt into low-importance events with a separate tool subscription.
    await loop._call(identity, "subscribe", {})
    async with asyncio.TaskGroup() as tasks:
        queue = runner_app.container.get("speech_queue")
        worker = tasks.create_task(queue.run())
        try:
            await loop.turn(identity)
            await queue.drain()
        finally:
            worker.cancel()

    feedback = fake.requests[2].messages[-1]
    assert feedback["role"] == "tool"
    assert json.loads(feedback["content"])["events"][0]["type"] == "god_action"
    assert any(event.type == "god_spoke" for event in events(runner_app))
    assert [entry["name"] for entry in fake_world.power_log] == ["invoke_power"]
    (row,) = runner_app.container.get("decision_log").query()
    assert row.ok and row.tool == "cast" and row.via == "runner"
    assert (row.intent, row.model, row.tokens_in, row.tokens_out, row.usd) == (
        "Help the village",
        ROUTINE,
        100,
        2,
        0.002,
    )
    tools = {tool["function"]["name"]: tool["function"] for tool in fake.requests[0].tools}
    assert "cast" in tools and "pause" not in tools
    assert "intent" in tools["cast"]["parameters"]["properties"]


@pytest.mark.parametrize(
    ("event_type", "importance"),
    [("king_killed", 70), ("diplomacy_war_ended", 30), ("prophecy_declared", 30)],
)
async def test_major_events_route_to_major(runner_app, event_type, importance):
    loop, fake, identity = make_loop(runner_app, [reply(), reply()])
    await loop.turn(identity)
    await runner_app.container.get("event_bus").publish_hub(event_type, importance=importance)
    await loop.turn(identity)
    assert [request.model for request in fake.requests] == [ROUTINE, MAJOR]
    context = json.loads(fake.requests[-1].messages[1]["content"])
    assert context["new_events"][0]["type"] == event_type


async def test_filtered_event_pages_and_drop_note(runner_app):
    container = runner_app.container
    bus = container.get("event_bus")
    container.set("event_subscriptions", SubscriptionStore(bus, buffer_size=205))
    loop, fake, identity = make_loop(runner_app, [reply(), reply(), reply()])
    await loop.turn(identity)
    for index in range(207):
        await bus.publish_hub("visible", text=str(index), importance=40)
    await bus.publish_hub("filtered", importance=39)
    await loop.turn(identity)
    await loop.turn(identity)
    context = json.loads(fake.requests[1].messages[1]["content"])
    assert [event["text"] for event in context["new_events"]] == [str(i) for i in range(2, 202)]
    assert context["event_note"] == "2 events were dropped from the buffer."
    next_context = json.loads(fake.requests[2].messages[1]["content"])
    assert [event["text"] for event in next_context["new_events"]] == [
        str(i) for i in range(202, 207)
    ]
    assert "event_note" not in next_context


@pytest.mark.parametrize("decision", ["start_war", "prophesy"])
async def test_major_proposals_are_reviewed_before_actions(runner_app, decision):
    proposal = LlmToolCall(id="major-1", name=decision, args={})
    loop, fake, identity = make_loop(runner_app, [reply(cast_call(), proposal), reply()])
    await loop.turn(identity)
    assert [request.model for request in fake.requests] == [ROUTINE, MAJOR]
    assert runner_app.container.get("decision_log").query() == []


async def test_major_follow_up_executes_after_discarding_routine_proposal(runner_app):
    observe = LlmToolCall(id="reused", name="whoami", args={})
    war = LlmToolCall(
        id="reused",
        name="start_war",
        args={"attacker_kingdom_id": 1, "defender_kingdom_id": 3},
    )
    loop, fake, identity = make_loop(
        runner_app, [reply(observe), reply(cast_call(), war), reply(war), reply()]
    )
    await loop.turn(identity)
    assert [request.model for request in fake.requests] == [ROUTINE, ROUTINE, MAJOR, MAJOR]
    assert "completed_tools" in fake.requests[2].messages[1]["content"]
    [record] = runner_app.container.get("decision_log").query()
    assert (record.ok, record.tool, record.model) == (True, "start_war", MAJOR)


@pytest.mark.parametrize(
    ("god_cap", "episode_cap", "scope"), [(0.1, 1, "god"), (1, 0.1, "episode")]
)
async def test_warn_at_eighty_and_stop_at_budget(runner_app, caplog, god_cap, episode_cap, scope):
    delays = []

    async def sleep(seconds):
        delays.append(seconds)

    loop, fake, _ = make_loop(
        runner_app,
        [reply(output_tokens=80), reply(output_tokens=20)],
        god_cap=god_cap,
        episode_cap=episode_cap,
        sleep=sleep,
    )
    await loop.run()
    assert delays == [RUNNER.think_every_s]
    assert [request.max_tokens for request in fake.requests] == [100, 20]
    assert "at least 80%" in caplog.text
    [stopped] = stopped_events(runner_app)
    assert stopped.caused_by == "ignis"
    assert stopped.source == "hub"
    assert stopped.params["god_id"] == "ignis"
    assert stopped.params["reason"] == f"{scope}_budget"
    restarted, _, _ = make_loop(runner_app, [], god_cap=god_cap, episode_cap=episode_cap)
    assert restarted.budget.exhausted("ignis") == scope


async def test_retry_backs_off_and_does_not_repeat_tools(runner_app, fake_world):
    delays = []
    clock = runner_app.container.get("clock")

    async def sleep(seconds):
        delays.append(seconds)
        clock.advance(seconds)

    loop, fake, identity = make_loop(
        runner_app,
        [
            reply(cast_call()),
            LlmRequestError("429", 429),
            LlmRequestError("503", 503),
            reply(),
        ],
        sleep=sleep,
    )
    await loop.turn(identity)
    assert delays == [1, 2]
    assert (clock.now_wall() - START).total_seconds() == 3
    assert fake.requests[1].messages == fake.requests[2].messages == fake.requests[3].messages
    assert json.loads(fake.requests[3].messages[-1]["content"])["ok"]
    assert [entry["name"] for entry in fake_world.power_log] == ["invoke_power"]
    assert len(runner_app.container.get("decision_log").query()) == 1


async def test_six_calls_per_turn_and_single_usage_record(runner_app):
    calls = [cast_call(str(i), x=i + 20) for i in range(8)]
    loop, fake, identity = make_loop(runner_app, [reply(*calls[:3]), reply(*calls[3:])])
    await loop.turn(identity)
    assert len(fake.requests) == 2
    rows = runner_app.container.get("decision_log").query()
    assert [row.args["x"] for row in rows] == list(range(20, 26))
    assert [row.usd for row in rows] == [0.002, None, None, 0.002, None, None]


async def test_context_renders_persona_journal_and_character_prompt(runner_app):
    class Packs:
        def render(self, pack_id, identity, balance):
            return f"Persona: {pack_id} for {identity.god_id} with mana {balance}"

    runner_app.container.set("prompt_packs", Packs())
    runner_app.container.get("journal_store").write_summary("ignis", "Remember the flood.")
    loop, fake, identity = make_loop(runner_app, [reply()])
    await loop.turn(identity)
    system, user = fake.requests[0].messages
    assert "Call create_character first" in system["content"]
    assert "Persona: chaotic_trickster for ignis with mana" in system["content"]
    context = json.loads(user["content"])
    assert context["whoami"]["god_id"] == "ignis"
    assert context["journal"] == "Remember the flood."


async def test_resubscribes_when_subscription_is_lost(runner_app):
    loop, fake, identity = make_loop(runner_app, [reply(), reply()])
    await loop.turn(identity)
    previous = loop._subscription_id
    runner_app.container.get("event_subscriptions").unsubscribe("ignis", previous)
    await loop.turn(identity)
    assert loop._subscription_id != previous
    assert len(fake.requests) == 2


@pytest.mark.parametrize("outcome", ["recovers", "stops", "handled_between", "cancelled"])
async def test_unexpected_turn_failure_recovery_and_stop(runner_app, monkeypatch, caplog, outcome):
    loop, _, _ = make_loop(runner_app, [])
    delays = []

    async def sleep(seconds):
        delays.append(seconds)
        if len(delays) == 4 and outcome == "recovers":
            runner_app.container.get("god_registry").disable("ignis")

    error = RuntimeError("private prompt and key")
    script = {
        "recovers": [error, None, error, None],
        "stops": [error] * 5,
        # A handled failure between unexpected ones does not reset the count.
        "handled_between": [error, HubError(HubErrorCode.BAD_ARGS, "handled"), *[error] * 4],
        "cancelled": [asyncio.CancelledError()],
    }[outcome]
    turn = AsyncMock(side_effect=script)
    monkeypatch.setattr(loop, "turn", turn)
    monkeypatch.setattr(loop, "sleep", sleep)
    if outcome == "cancelled":
        with pytest.raises(asyncio.CancelledError):
            await loop.run()
        assert delays == []
    else:
        await loop.run()
        assert "RuntimeError" in caplog.text
        assert "Traceback" in caplog.text
        assert "private prompt and key" not in caplog.text
    assert turn.await_count == len(script)
    stopped = stopped_events(runner_app)
    if outcome == "handled_between":
        assert delays == [5, RUNNER.think_every_s, 10, 20, 40]
    if outcome in {"stops", "handled_between"}:
        if outcome == "stops":
            assert delays == [5, 10, 20, 40]
        assert [event.params for event in stopped] == [
            {"god_id": "ignis", "reason": "error", "detail": "RuntimeError"}
        ]
    else:
        assert stopped == []
        if outcome == "recovers":
            assert delays == [5, RUNNER.think_every_s, 5, RUNNER.think_every_s]


async def test_skipped_turn_retains_newest_drained_events(runner_app, monkeypatch):
    loop, fake, identity = make_loop(runner_app, [reply(), reply(), reply()])
    await loop.turn(identity)
    bus = runner_app.container.get("event_bus")
    for index in range(200):
        await bus.publish_hub("visible", text=str(index), importance=40)

    with monkeypatch.context() as patch:
        patch.setattr(
            loop.budget,
            "request",
            AsyncMock(side_effect=HubError(HubErrorCode.RATE_LIMITED, "reserved by active calls")),
        )
        with pytest.raises(HubError) as caught:
            await loop.turn(identity)
        assert caught.value.code == HubErrorCode.RATE_LIMITED

    for index in range(200, 205):
        await bus.publish_hub("visible", text=str(index), importance=40)
    await loop.turn(identity)
    await loop.turn(identity)
    context = json.loads(fake.requests[1].messages[1]["content"])
    assert [event["text"] for event in context["new_events"]] == [str(i) for i in range(5, 205)]
    assert context["event_note"] == "5 events were dropped from the buffer."
    next_context = json.loads(fake.requests[2].messages[1]["content"])
    assert next_context["new_events"] == []
    assert "event_note" not in next_context


async def test_six_resubscriptions_at_the_real_subscription_cap(runner_app, monkeypatch):
    loop, fake, identity = make_loop(runner_app, [reply()] * 7)
    store = SubscriptionStore(runner_app.container.get("event_bus"))
    runner_app.container.set("event_subscriptions", store)
    for _ in range(4):
        await loop._call(identity, "subscribe", {})

    wait = store.wait
    stale = False
    replaced = []

    async def wait_after_restart(god_id, subscription_id, **kwargs):
        nonlocal stale
        if stale:
            stale = False
            replaced.append(subscription_id)
            # A stale wait can report NOT_FOUND before the old slot is cleared.
            raise HubError(HubErrorCode.NOT_FOUND, "stale subscription")
        return await wait(god_id, subscription_id, **kwargs)

    monkeypatch.setattr(store, "wait", wait_after_restart)
    await loop.turn(identity)
    assert store.count("ignis") == 5
    for _ in range(6):
        stale = True
        await loop.turn(identity)
        assert store.count("ignis") == 5
    assert len(set(replaced)) == 6
    assert len(fake.requests) == 7


def configure_runner(app, runner):
    gods_file = app.container.config_dir / "gods.toml"
    raw = gods_file.read_text(encoding="utf-8")
    with gods_file.open("w", encoding="utf-8") as stream:
        stream.write(
            raw
            + "\n[god.runner]\n"
            + "enabled = true\n"
            + f'routine_model = "{runner.routine_model}"\n'
            + f'major_model = "{runner.major_model}"\n'
            + f"budget_usd = {runner.budget_usd}\n"
            + f"think_every_s = {runner.think_every_s}\n"
        )


@pytest.mark.parametrize(
    ("episode", "god", "major", "reason"),
    [
        (None, 2, MAJOR, "episode_budget_usd"),
        (0, 2, MAJOR, "episode_budget_usd"),
        (1, 0, MAJOR, "budget_usd"),
        (1, 2, "openai:CHOOSE_MODEL", "CHOOSE_MODEL"),
    ],
)
def test_service_refuses_missing_budget_or_placeholder(
    runner_app, caplog, episode, god, major, reason
):
    app = runner_app
    config = app.config
    if episode is not None:
        config.runner = HubRunnerConfig(episode_budget_usd=episode)
    configure_runner(app, RUNNER.model_copy(update={"budget_usd": god, "major_model": major}))
    fresh = build_app(config, config_dir=app.container.config_dir, episode_slug="refused")
    assert all(
        not isinstance(task.__self__, GodLoop)
        for task in fresh.container.task_factories
        if hasattr(task, "__self__")
    )
    assert reason in caplog.text
    assert fresh.container.contains("tool_pipeline")


def test_service_installs_one_loop_and_client_shutdown(runner_app, monkeypatch):
    app = runner_app
    stub_sdk(monkeypatch)
    configure_runner(app, RUNNER)
    app.config.runner = HubRunnerConfig(episode_budget_usd=4, models_file="custom.toml")
    path = app.container.config_dir / "custom.toml"
    path.write_text(
        "\n".join(
            f'[models."{model}"]\n'
            'api_key_env = "OPENAI_API_KEY"\n'
            "input_usd_per_million = 0.01\n"
            "output_usd_per_million = 0.02\n"
            "max_input_tokens = 10000\n"
            for model in (ROUTINE, MAJOR)
        ),
        encoding="utf-8",
    )
    fresh = build_app(app.config, config_dir=app.container.config_dir, episode_slug="ready")
    [loop] = [
        task.__self__
        for task in fresh.container.task_factories
        if isinstance(getattr(task, "__self__", None), GodLoop)
    ]
    assert loop.god_id == "ignis"
    assert all(client.aclose in fresh.container.shutdown_hooks for client in loop.clients.values())


def stub_sdk(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "stub-key")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "stub-key")

    def import_adapter(name):
        if name == "anthropic":
            raise ImportError("stub missing dependency")

    monkeypatch.setattr(service, "import_module", import_adapter)


def add_second_god(app, monkeypatch):
    monkeypatch.setenv("AIGOD_RUNNER_SECOND_TEST", "stub-second-god")
    gods_file = app.container.config_dir / "gods.toml"
    with gods_file.open("a", encoding="utf-8") as stream:
        stream.write(
            '\n[[god]]\nid = "aqua"\nrole = "god"\npersona = "benevolent_gardener"\n'
            'token_env = "AIGOD_RUNNER_SECOND_TEST"\n'
        )


def model_table(model, *, adapter="openai", key="OPENAI_API_KEY", input_price=0.01):
    return (
        f'[models."{model}"]\n'
        f'adapter = "{adapter}"\n'
        f'api_key_env = "{key}"\n'
        f"input_usd_per_million = {input_price}\n"
        "output_usd_per_million = 0.02\n"
        "max_input_tokens = 10000\n"
    )


@pytest.mark.parametrize("scope", ["god", "episode"])
@pytest.mark.parametrize("fits", [False, True])
async def test_startup_checks_worst_case_turn_against_both_caps(
    runner_app, monkeypatch, scope, fits
):
    app = runner_app
    stub_sdk(monkeypatch)
    # The major model costs $0.01002048 for its maximum input and output.
    cap = 0.010021 if fits else 0.010020
    configure_runner(app, RUNNER.model_copy(update={"budget_usd": cap if scope == "god" else 1}))
    app.config.runner = HubRunnerConfig(episode_budget_usd=cap if scope == "episode" else 1)
    (app.container.config_dir / "models.toml").write_text(
        model_table(ROUTINE) + model_table(MAJOR, input_price=1), encoding="utf-8"
    )
    fresh = build_app(app.config, config_dir=app.container.config_dir, episode_slug="worst-case")
    tasks = fresh.container.task_factories
    loops = [task for task in tasks if isinstance(getattr(task, "__self__", None), GodLoop)]
    if fits:
        assert len(loops) == 1
    else:
        assert loops == []
        [notify] = [
            task for task in tasks if isinstance(task, partial) and task.func is publish_stop
        ]
        await notify()
        [stopped] = stopped_events(fresh)
        assert stopped.params["reason"] == "config"
        assert stopped.caused_by == "ignis"


@pytest.mark.parametrize(
    ("failure", "message"),
    [
        ("table", "no table for test:bad"),
        ("key", "ANTHROPIC_API_KEY is unset"),
        ("sdk", "install the llm extra"),
        ("input_budget", "cannot cover one worst-case turn"),
    ],
)
def test_startup_checks_skip_only_the_failing_god(
    runner_app, monkeypatch, caplog, failure, message
):
    app = runner_app
    stub_sdk(monkeypatch)
    configure_runner(app, RUNNER)
    add_second_god(app, monkeypatch)
    configure_runner(app, RUNNER.model_copy(update={"major_model": "test:bad"}))
    app.config.runner = HubRunnerConfig(episode_budget_usd=4)
    models = model_table(ROUTINE) + model_table(MAJOR)
    if failure == "key":
        monkeypatch.delenv("ANTHROPIC_API_KEY")
        models += model_table("test:bad", adapter="anthropic", key="ANTHROPIC_API_KEY")
    elif failure == "sdk":
        models += model_table("test:bad", adapter="anthropic", key="ANTHROPIC_API_KEY")
    elif failure == "input_budget":
        models += model_table("test:bad", input_price=1000)
    (app.container.config_dir / "models.toml").write_text(models, encoding="utf-8")
    fresh = build_app(app.config, config_dir=app.container.config_dir, episode_slug="preflight")
    loops = [
        task.__self__.god_id
        for task in fresh.container.task_factories
        if isinstance(getattr(task, "__self__", None), GodLoop)
    ]
    assert loops == ["ignis"]
    assert any(
        record.message.startswith("Runner aqua disabled:") and message in record.message
        for record in caplog.records
    )


@pytest.mark.parametrize(
    ("error", "attempts", "backoffs"),
    [
        (LlmRequestError("HTTP 503", 503), 4, [1, 2, 4]),
        (LlmRequestError("HTTP 408", 408), 1, []),
        (LlmRequestError("read timed out", uncertain_charge=True), 1, []),
        (LlmRequestError("connection refused"), 1, []),
        (LlmRequestError("HTTP 400", 400), 1, []),
    ],
)
async def test_transient_provider_failure_skips_turn(runner_app, error, attempts, backoffs):
    delays = []

    async def sleep(seconds):
        delays.append(seconds)
        if delays.count(RUNNER.think_every_s) == 2:
            runner_app.container.get("god_registry").disable("ignis")

    loop, fake, _ = make_loop(
        runner_app, [error] * attempts + [reply()], god_cap=5, episode_cap=5, sleep=sleep
    )
    await loop.run()
    assert len(fake.requests) == attempts + 1
    assert delays == [*backoffs, RUNNER.think_every_s, RUNNER.think_every_s]
    assert stopped_events(runner_app) == []


@pytest.mark.parametrize(
    ("tool", "code"),
    [
        ("whoami", HubErrorCode.UNAUTHORIZED),
        ("wait_events", HubErrorCode.INTERNAL),
        ("subscribe", HubErrorCode.BUDGET_EXCEEDED),
    ],
)
async def test_one_off_context_tool_failure_skips_turn(runner_app, monkeypatch, tool, code):
    delays = []

    async def sleep(seconds):
        delays.append(seconds)
        if len(delays) == 2:
            runner_app.container.get("god_registry").disable("ignis")

    loop, fake, _ = make_loop(runner_app, [reply()], sleep=sleep)
    call = loop._call

    async def fail_once(identity, name, args, **kwargs):
        if name == tool:
            monkeypatch.setattr(loop, "_call", call)
            raise HubError(code, "one-off context failure")
        return await call(identity, name, args, **kwargs)

    if tool == "subscribe":
        store = SubscriptionStore(runner_app.container.get("event_bus"))
        runner_app.container.set("event_subscriptions", store)
        subscribe = store.subscribe

        def fail_to_subscribe_once(god_id, event_filter):
            monkeypatch.setattr(store, "subscribe", subscribe)
            raise HubError(code, "one-off context failure")

        monkeypatch.setattr(store, "subscribe", fail_to_subscribe_once)
    else:
        monkeypatch.setattr(loop, "_call", fail_once)
    await loop.run()
    assert len(fake.requests) == 1
    assert delays == [RUNNER.think_every_s] * 2
    assert stopped_events(runner_app) == []


@pytest.mark.parametrize(
    ("failure", "reason"),
    [
        (401, "auth"),
        (403, "auth"),
        ("key_unset", "auth"),
        (404, "config"),
        ("unknown", "config"),
        ("unwritable", "accounting"),
        ("token_bounds", "accounting"),
    ],
)
async def test_permanent_failures_publish_stop_once(runner_app, monkeypatch, failure, reason):
    async def unexpected_sleep(_seconds):
        pytest.fail("A permanently stopped god must not sleep and retry")

    script = [LlmRequestError(f"HTTP {failure}", failure)] if isinstance(failure, int) else []
    if failure == "token_bounds":
        script = [reply(output_tokens=1025)]
    loop, fake, _ = make_loop(runner_app, script, sleep=unexpected_sleep)
    if failure == "unknown":
        loop.clients = {}
    elif failure == "key_unset":
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        loop.clients = {ROUTINE: OpenAICompatClient(None, "OPENAI_API_KEY", "test")}
    elif failure == "unwritable":
        loop.budget.path.mkdir()
    await loop.run()
    [stopped] = stopped_events(runner_app)
    assert stopped.source == "hub"
    assert stopped.caused_by == stopped.params["god_id"] == "ignis"
    assert stopped.params["reason"] == reason
    assert stopped.params["detail"]
    assert len(fake.requests) == len(script)


async def test_one_god_can_continue_after_another_reaches_its_cap(runner_app, monkeypatch):
    app = runner_app
    add_second_god(app, monkeypatch)
    fresh = build_app(app.config, config_dir=app.container.config_dir, episode_slug="two-gods")
    container = fresh.container
    container.set("bridge_port", app.container.get("bridge_port"))
    budget = Budget(
        0.006,
        {"ignis": 0.002, "aqua": 1},
        {ROUTINE: PRICE},
        container.get("episode").path / "runner_usage.jsonl",
    )
    ignis = ScriptedLlm([reply()])
    aqua = ScriptedLlm([reply(), reply()])
    await GodLoop(container, "ignis", RUNNER, {ROUTINE: ignis}, budget).run()
    [first_stop] = stopped_events(fresh)
    assert first_stop.params["reason"] == "god_budget"
    assert budget.exhausted("aqua") is None

    async def next_turn(_seconds):
        assert budget.exhausted("aqua") is None

    await GodLoop(container, "aqua", RUNNER, {ROUTINE: aqua}, budget, sleep=next_turn).run()
    assert [request.max_tokens for request in aqua.requests] == [4, 2]
    assert [(event.caused_by, event.params["reason"]) for event in stopped_events(fresh)] == [
        ("ignis", "god_budget"),
        ("aqua", "episode_budget"),
    ]
