"""Exercise runner turns through the real tool pipeline and a fake WorldBox bridge."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime

import pytest
from fakes.scripted_llm import ScriptedLlm

from aigod.contracts.config import HubRunnerConfig, RunnerConfig
from aigod.contracts.ports import LlmResponse, LlmToolCall
from aigod.core.app import build_app
from aigod.core.config import load_hub_config
from aigod.core.testing import TEST_GOD_TOKEN_ENV, FixedClock, make_test_config_dir
from aigod.events.subscriptions import read_recent
from aigod.runner.budget import Budget
from aigod.runner.llm import LlmRequestError, ModelPrice
from aigod.runner.loop import GodLoop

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


async def test_importance_routes_to_major(runner_app):
    loop, fake, identity = make_loop(runner_app, [reply(), reply()])
    await loop.turn(identity)
    await runner_app.container.get("event_bus").publish_hub("king_killed", importance=70)
    await loop.turn(identity)
    assert [request.model for request in fake.requests] == [ROUTINE, MAJOR]
    context = json.loads(fake.requests[-1].messages[1]["content"])
    assert context["new_events"][0]["type"] == "king_killed"


@pytest.mark.parametrize("decision", ["start_war", "prophesy"])
async def test_major_proposals_are_reviewed_before_actions(runner_app, decision):
    proposal = LlmToolCall(id="major-1", name=decision, args={})
    loop, fake, identity = make_loop(runner_app, [reply(cast_call(), proposal), reply()])
    await loop.turn(identity)
    assert [request.model for request in fake.requests] == [ROUTINE, MAJOR]
    assert runner_app.container.get("decision_log").query() == []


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
    [stopped] = [event for event in events(runner_app) if event.type == "BUDGET_EXCEEDED"]
    assert stopped.caused_by == "ignis"
    assert stopped.params == {"code": "BUDGET_EXCEEDED", "scope": scope}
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
            reply(cast_call()),
        ],
        sleep=sleep,
    )
    await loop.turn(identity)
    assert delays == [1, 2]
    assert (clock.now_wall() - START).total_seconds() == 3
    assert fake.requests[1].messages == fake.requests[2].messages == fake.requests[3].messages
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
    previous = loop.subscription_id
    runner_app.container.get("event_subscriptions").unsubscribe("ignis", previous)
    await loop.turn(identity)
    assert loop.subscription_id != previous
    assert len(fake.requests) == 2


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


def test_service_installs_one_loop_and_client_shutdown(runner_app):
    app = runner_app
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
