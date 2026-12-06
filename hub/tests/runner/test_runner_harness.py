"""h17: gods on local CLI harnesses. A fake CLI stands in for `claude`; no network."""

from __future__ import annotations

import asyncio
import ctypes
import json
import logging
import os
import sys
import time
import tomllib
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

import pytest

from aigod.contracts.config import HubRunnerConfig, RunnerConfig
from aigod.core.app import build_app
from aigod.core.config import load_hub_config
from aigod.core.testing import TEST_GOD_TOKEN_ENV, FixedClock, make_test_config_dir
from aigod.events.subscriptions import read_recent
from aigod.runner.budget import Budget
from aigod.runner.harness import (
    CliGodLoop,
    CliModelConfig,
    harness_env,
    mcp_config,
    render_argv,
    run_harness,
)
from aigod.runner.loop import GodLoop, publish_stop

FAKE_CLI = Path(__file__).with_name("harness_fake_cli.py")
ROUTINE = "fake-cli:sonnet"
MAJOR = "fake-cli:opus"
GOD_TOKEN = "harness-test-god-token"
START = datetime(2026, 12, 5, tzinfo=UTC)
REPO_ROOT = Path(__file__).resolve().parents[3]


def fake_command(record: Path, *extra: str) -> list[str]:
    return [
        sys.executable,
        str(FAKE_CLI),
        "--record",
        str(record),
        "--model",
        "{model}",
        "--mcp-config",
        "{mcp_config}",
        "--url",
        "{mcp_url}",
        "--token-env",
        "{token_env}",
        "--system-prompt-file",
        "{system_prompt_file}",
        *extra,
    ]


def cli_model(record: Path, *extra: str, **fields) -> CliModelConfig:
    return CliModelConfig(adapter="cli", command=fake_command(record, *extra), **fields)


def runner(**fields) -> RunnerConfig:
    values = {
        "enabled": True,
        "mode": "cli_mcp",
        "routine_model": ROUTINE,
        "major_model": MAJOR,
        "think_every_s": 20,
        "max_calls_per_episode": 3,
    }
    values.update(fields)
    return RunnerConfig(**values)


def runs(record: Path) -> list[dict]:
    path = record / "runs.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _exists(path: str) -> bool:
    return Path(path).exists()


@pytest.fixture
def record(tmp_path) -> Path:
    folder = tmp_path / "record"
    folder.mkdir()
    return folder


@pytest.fixture
def harness_app(tmp_path, monkeypatch, config_dir, bridge):
    directory = make_test_config_dir(tmp_path)
    monkeypatch.setenv(TEST_GOD_TOKEN_ENV, GOD_TOKEN)
    config = load_hub_config(config_dir / "hub.toml")
    config.hub.episodes_dir = str(tmp_path / "episodes")
    config.hub.data_dir = str(tmp_path / "data")
    config.tts.engine = "null"
    app = build_app(config, config_dir=directory)
    app.container.set("bridge_port", bridge)
    app.container.set("clock", FixedClock(START))
    return app


class Sleeps:
    def __init__(self) -> None:
        self.calls: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)
        await asyncio.sleep(0)


def make_cli_loop(app, models, *, config=None, god_id="ignis", slots=None, sleep=None, **kwargs):
    container = app.container
    budget = Budget(0, {}, {}, container.get("episode").path / "runner_usage.jsonl")
    slots = slots or {model: asyncio.Semaphore(cfg.max_parallel) for model, cfg in models.items()}
    return CliGodLoop(
        container,
        god_id,
        config or runner(),
        models,
        slots,
        budget,
        mcp_url="http://127.0.0.1:8730/mcp",
        sleep=sleep or Sleeps(),
        **kwargs,
    )


def events(app):
    path = app.container.get("episode").path / "events.jsonl"
    return read_recent(path, after_seq=None, limit=100, min_importance=0)


def stopped(app):
    return [event.params for event in events(app) if event.type == "runner_stopped"]


def usage_rows(app):
    path = app.container.get("episode").path / "runner_usage.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


# --- argv, MCP config and environment -------------------------------------------------


def test_render_argv_replaces_every_placeholder_and_keeps_other_braces() -> None:
    argv = render_argv(
        ["cli", "--model={model}", "{mcp_config}", "{mcp_url}", "{token_env}", "{x}", "{"],
        {
            "model": "sonnet",
            "mcp_config": "/tmp/mcp.json",
            "mcp_url": "http://h/mcp",
            "token_env": "AIGOD_TOKEN_IGNIS",
        },
    )
    assert argv == [
        "cli",
        "--model=sonnet",
        "/tmp/mcp.json",
        "http://h/mcp",
        "AIGOD_TOKEN_IGNIS",
        "{x}",
        "{",
    ]


async def test_wake_renders_argv_and_writes_mcp_config_without_token(harness_app, record):
    models = {ROUTINE: cli_model(record), MAJOR: cli_model(record)}
    loop = make_cli_loop(harness_app, models)
    identity = harness_app.container.get("god_registry").get("ignis")
    assert await loop.wake(identity)

    [run] = runs(record)
    argv = run["argv"]
    assert argv[argv.index("--model") + 1] == "sonnet"
    assert argv[argv.index("--url") + 1] == "http://127.0.0.1:8730/mcp"
    assert argv[argv.index("--token-env") + 1] == TEST_GOD_TOKEN_ENV
    config_path = Path(argv[argv.index("--mcp-config") + 1])
    assert config_path.parent == Path(run["cwd"])
    assert run["cwd_listing"] == ["mcp.json", "system_prompt.md"]
    assert not _exists(run["cwd"]), "the temp folder is deleted after the wake"

    text = run["mcp_config"]
    assert GOD_TOKEN not in text
    server = json.loads(text)["mcpServers"]["worldbox"]
    assert server == {
        "type": "http",
        "url": "http://127.0.0.1:8730/mcp",
        "headers": {"Authorization": "Bearer ${" + TEST_GOD_TOKEN_ENV + "}"},
    }
    assert "worldbox MCP server" in run["system_prompt"]
    context = json.loads(run["stdin"])
    assert context["whoami"]["god_id"] == "ignis"
    [row] = usage_rows(harness_app)
    assert row == {"god_id": "ignis", "model": ROUTINE, "usd_delta": "0"}


def test_mcp_config_names_the_variable_only() -> None:
    config = mcp_config("http://127.0.0.1:8730/mcp", "AIGOD_TOKEN_IGNIS")
    header = config["mcpServers"]["worldbox"]["headers"]["Authorization"]
    assert header == "Bearer ${AIGOD_TOKEN_IGNIS}"


BASE_ENV = {
    "PATH": "/bin",
    "OPENAI_API_KEY": "v",
    "ANTHROPIC_API_KEY": "v",
    "ANTHROPIC_AUTH_TOKEN": "v",
    "ANTHROPIC_BASE_URL": "v",
    "CLAUDE_CODE_USE_BEDROCK": "1",
    "CLAUDE_CODE_USE_VERTEX": "1",
    "WORLDBOX_MCP_TOKEN": "v",
    "OBS_PASSWORD": "v",
    "TWITCH_TOKEN": "v",
    "YOUTUBE_API_KEY": "v",
    "AIGOD_DASHBOARD_TOKEN": "v",
    "AIGOD_TOKEN_MIRA": "v",
    "AIGOD_TOKEN_IGNIS": "own",
    "OTHER_GOD_TOKEN": "v",
    "MY_SECRET": "v",
    "HOME": "/home/u",
}


def test_harness_env_strips_credentials_and_other_tokens() -> None:
    env, stripped = harness_env(
        BASE_ENV,
        own_token_env="AIGOD_TOKEN_IGNIS",
        env_strip=["my_secret"],
        env_set={"CLAUDE_CONFIG_DIR": "/profiles/gods"},
        also_strip=["AIGOD_TOKEN_IGNIS", "OTHER_GOD_TOKEN"],
    )
    assert env == {
        "PATH": "/bin",
        "HOME": "/home/u",
        "AIGOD_TOKEN_IGNIS": "own",
        "CLAUDE_CONFIG_DIR": "/profiles/gods",
    }
    assert stripped == sorted(set(BASE_ENV) - {"PATH", "HOME", "AIGOD_TOKEN_IGNIS"})
    planner_env, _ = harness_env(BASE_ENV, own_token_env=None)
    assert not any(name.startswith("AIGOD_") for name in planner_env)


async def test_wake_environment_reaches_the_cli_stripped(harness_app, record, monkeypatch, caplog):
    for name in BASE_ENV:
        if name not in {"PATH", "HOME"}:
            monkeypatch.setenv(name, "secret-value-" + name.lower())
    models = {
        ROUTINE: cli_model(
            record, env_set={"CLAUDE_CONFIG_DIR": str(record)}, env_strip=["MY_SECRET"]
        ),
        MAJOR: cli_model(record),
    }
    loop = make_cli_loop(harness_app, models, also_strip=["OTHER_GOD_TOKEN", TEST_GOD_TOKEN_ENV])
    caplog.set_level(logging.INFO)
    assert await loop.wake(harness_app.container.get("god_registry").get("ignis"))

    names = {name.upper() for name in runs(record)[0]["env_names"]}
    assert TEST_GOD_TOKEN_ENV in names and "CLAUDE_CONFIG_DIR" in names and "PATH" in names
    for gone in set(BASE_ENV) - {"PATH", "HOME", "AIGOD_TOKEN_IGNIS"}:
        assert gone not in names
    assert "AIGOD_TOKEN_IGNIS" not in names, "another god's AIGOD_* token is removed"
    assert "OPENAI_API_KEY" in caplog.text, "stripped names are logged"
    assert "secret-value" not in caplog.text and GOD_TOKEN not in caplog.text


# --- model choice, timeout and caps ---------------------------------------------------


@pytest.mark.parametrize(("importance", "expected"), [(10, "sonnet"), (70, "opus")])
async def test_model_is_chosen_once_per_wake(harness_app, record, importance, expected):
    models = {ROUTINE: cli_model(record), MAJOR: cli_model(record)}
    loop = make_cli_loop(harness_app, models)
    identity = harness_app.container.get("god_registry").get("ignis")
    loop._subscribe()
    await harness_app.container.get("event_bus").publish_hub("king_killed", importance=importance)
    assert await loop.wake(identity)
    argv = runs(record)[0]["argv"]
    assert argv[argv.index("--model") + 1] == expected
    assert usage_rows(harness_app)[0]["model"] == f"fake-cli:{expected}"


def _alive(pid: int) -> bool:
    if sys.platform == "win32":
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, pid)
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
            return code.value == 259
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


async def _wait_for(predicate, limit_s=20.0):
    deadline = time.monotonic() + limit_s
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.05)


async def test_timeout_kills_the_process_tree(tmp_path, record):
    pidfile = tmp_path / "grandchild.pid"
    argv = render_argv(fake_command(record, "--sleep", "60", "--grandchild", str(pidfile)), {})
    started = time.monotonic()
    result = await run_harness(argv, cwd=tmp_path, env=dict(os.environ), stdin=b"{}", timeout_s=3)
    assert result.timed_out and not result.stopped
    assert time.monotonic() - started < 30
    grandchild = int(pidfile.read_text(encoding="utf-8"))
    await _wait_for(lambda: not _alive(grandchild), limit_s=10)
    assert not (record / "ends.jsonl").exists()


async def test_action_cap_kills_after_n_god_actions(harness_app, record, caplog):
    models = {
        ROUTINE: cli_model(record, "--sleep", "60", max_actions_per_wake=2),
        MAJOR: cli_model(record),
    }
    loop = make_cli_loop(harness_app, models)
    identity = harness_app.container.get("god_registry").get("ignis")
    bus = harness_app.container.get("event_bus")
    caplog.set_level(logging.INFO)
    wake = asyncio.create_task(loop.wake(identity))
    await _wait_for(lambda: bool(runs(record)))
    await bus.publish_hub("god_action", caused_by="aqua", params={"tool": "cast"})
    await bus.publish_hub("god_action", caused_by="ignis", params={"tool": "cast"})
    await asyncio.sleep(0.3)
    assert not wake.done(), "one action and another god's action do not reach the cap"
    await bus.publish_hub("god_action", caused_by="ignis", params={"tool": "cast"})
    assert await asyncio.wait_for(wake, 20) is True
    assert "stopped after 2 actions" in caplog.text
    assert not (record / "ends.jsonl").exists()


async def test_call_cap_stops_and_survives_a_restart(harness_app, record):
    models = {ROUTINE: cli_model(record), MAJOR: cli_model(record)}
    sleeps = Sleeps()
    loop = make_cli_loop(harness_app, models, config=runner(max_calls_per_episode=2), sleep=sleeps)
    await asyncio.wait_for(loop.run(), 60)
    assert len(runs(record)) == 2
    assert sleeps.calls == [20]
    assert [row["usd_delta"] for row in usage_rows(harness_app)] == ["0", "0"]
    [params] = stopped(harness_app)
    assert params["reason"] == "call_cap" and params["god_id"] == "ignis"

    again = make_cli_loop(harness_app, models, config=runner(max_calls_per_episode=2))
    assert again.calls == 2
    await asyncio.wait_for(again.run(), 20)
    assert len(runs(record)) == 2, "a restarted hub does not wake the god again"
    assert [p["reason"] for p in stopped(harness_app)] == ["call_cap", "call_cap"]

    more = make_cli_loop(harness_app, models, config=runner(max_calls_per_episode=3))
    assert more.calls == 2


async def test_max_parallel_one_serializes_two_gods(harness_app, record, monkeypatch):
    monkeypatch.setenv("AIGOD_H17_SECOND_GOD", "second-god-token")
    gods_file = harness_app.container.config_dir / "gods.toml"
    with gods_file.open("a", encoding="utf-8") as stream:
        stream.write(
            '\n[[god]]\nid = "aqua"\nrole = "god"\npersona = "benevolent_gardener"\n'
            'token_env = "AIGOD_H17_SECOND_GOD"\n'
        )
    app = build_app(harness_app.config, config_dir=gods_file.parent, episode_slug="parallel")
    app.container.set("bridge_port", harness_app.container.get("bridge_port"))
    app.container.set("clock", FixedClock(START))
    models = {ROUTINE: cli_model(record, "--sleep", "0.8"), MAJOR: cli_model(record)}
    slots = {ROUTINE: asyncio.Semaphore(1), MAJOR: asyncio.Semaphore(1)}
    registry = app.container.get("god_registry")
    loops = [make_cli_loop(app, models, god_id=god, slots=slots) for god in ("ignis", "aqua")]
    await asyncio.gather(*(loop.wake(registry.get(loop.god_id)) for loop in loops))
    ends = [
        json.loads(line)
        for line in (record / "ends.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    first, second = sorted(ends, key=lambda item: item["started"])
    assert second["started"] >= first["ended"]
    tokens = [{n.upper() for n in run["env_names"]} for run in runs(record)]
    assert all(
        ("AIGOD_H17_SECOND_GOD" in names) != (TEST_GOD_TOKEN_ENV in names) for names in tokens
    ), "each god sees only its own token variable"


async def test_failed_wakes_back_off_then_stop_with_harness(harness_app, record, caplog):
    models = {
        ROUTINE: cli_model(record, "--exit", "3", "--noise", "MODEL-OUTPUT-XYZ"),
        MAJOR: cli_model(record),
    }
    sleeps = Sleeps()
    loop = make_cli_loop(harness_app, models, config=runner(max_calls_per_episode=50), sleep=sleeps)
    await asyncio.wait_for(loop.run(), 60)
    assert sleeps.calls == [30, 60, 120, 240]
    assert [p["reason"] for p in stopped(harness_app)] == ["harness"]
    assert "exited with code 3" in caplog.text
    assert "MODEL-OUTPUT-XYZ" not in caplog.text


async def test_missing_executable_at_wake_stops_with_config(harness_app, record):
    model = CliModelConfig(adapter="cli", command=["aigod-no-such-cli-h17", "{mcp_config}"])
    loop = make_cli_loop(harness_app, {ROUTINE: model, MAJOR: model})
    await asyncio.wait_for(loop.run(), 20)
    assert [p["reason"] for p in stopped(harness_app)] == ["config"]
    assert usage_rows(harness_app) == []


# --- service startup ------------------------------------------------------------------


def cli_table(model: str, command: list[str], extra: str = "") -> str:
    return f'[models."{model}"]\nadapter = "cli"\ncommand = {json.dumps(command)}\n{extra}\n'


API_TABLE = (
    '[models."test:api"]\napi_key_env = "OPENAI_API_KEY"\n'
    "input_usd_per_million = 0.01\noutput_usd_per_million = 0.02\nmax_input_tokens = 10000\n"
)


def write_gods(app, *runner_lines: str, second: str | None = None) -> None:
    gods_file = app.container.config_dir / "gods.toml"
    text = gods_file.read_text(encoding="utf-8")
    text += "runner = { " + ", ".join(runner_lines) + " }\n"
    if second is not None:
        text += second
    gods_file.write_text(text, encoding="utf-8")


CLI_RUNNER = (
    "enabled = true",
    'mode = "cli_mcp"',
    f'routine_model = "{ROUTINE}"',
    f'major_model = "{MAJOR}"',
    "think_every_s = 20",
    "max_calls_per_episode = 5",
)


def loops_of(app):
    return [
        task.__self__
        for task in app.container.task_factories
        if isinstance(getattr(task, "__self__", None), GodLoop)
    ]


def rebuild(app, slug):
    return build_app(app.config, config_dir=app.container.config_dir, episode_slug=slug)


@pytest.mark.parametrize("episode", [None, 0])
def test_episode_budget_zero_is_fine_with_only_cli_gods(harness_app, record, episode):
    app = harness_app
    write_gods(app, *CLI_RUNNER)
    app.config.runner = None if episode is None else HubRunnerConfig(episode_budget_usd=episode)
    command = fake_command(record)
    (app.container.config_dir / "models.toml").write_text(
        cli_table(ROUTINE, command) + cli_table(MAJOR, command), encoding="utf-8"
    )
    [loop] = loops_of(rebuild(app, "cli-only"))
    assert isinstance(loop, CliGodLoop) and loop.god_id == "ignis"
    assert loop.mcp_url == f"http://{app.config.hub.host}:{app.config.hub.port}/mcp"


def test_episode_budget_zero_is_refused_with_an_api_god(harness_app, record, monkeypatch, caplog):
    app = harness_app
    monkeypatch.setenv("AIGOD_H17_API_GOD", "api-god-token")
    monkeypatch.setenv("OPENAI_API_KEY", "stub-key")
    second = (
        '\n[[god]]\nid = "aqua"\nrole = "god"\npersona = "benevolent_gardener"\n'
        'token_env = "AIGOD_H17_API_GOD"\n'
        'runner = { enabled = true, routine_model = "test:api", major_model = "test:api", '
        "budget_usd = 1.0, think_every_s = 20 }\n"
    )
    write_gods(app, *CLI_RUNNER, second=second)
    app.config.runner = HubRunnerConfig(episode_budget_usd=0)
    command = fake_command(record)
    (app.container.config_dir / "models.toml").write_text(
        cli_table(ROUTINE, command) + cli_table(MAJOR, command) + API_TABLE, encoding="utf-8"
    )
    assert loops_of(rebuild(app, "api-refused")) == []
    assert "episode_budget_usd" in caplog.text


def test_mcp_external_starts_no_loop(harness_app, caplog, monkeypatch):
    app = harness_app
    caplog.set_level(logging.INFO)
    write_gods(app, "enabled = true", 'mode = "mcp_external"')
    fresh = rebuild(app, "external")
    assert loops_of(fresh) == []
    assert "Runner ignis is driven by an external MCP client" in caplog.text
    assert "is unset" not in caplog.text

    monkeypatch.delenv(TEST_GOD_TOKEN_ENV)
    rebuild(app, "external-no-token")
    assert f"{TEST_GOD_TOKEN_ENV} is unset" in caplog.text


@pytest.mark.parametrize(
    ("routine_extra", "command_kind", "message"),
    [
        ("input_usd_per_million = 1.0", "fake", "zero prices"),
        ('api_key_env = "ANTHROPIC_API_KEY"', "fake", "no api_key_env"),
        ("", "no_mcp_config", "needs {mcp_config}"),
        ("", "missing", "was not found"),
        ("api_table", "fake", 'needs an adapter = "cli" table'),
        ('env_set = { ANTHROPIC_API_KEY = "x" }', "fake", "env_set may not set"),
        ('env_set = { CLAUDE_CONFIG_DIR = "CHOOSE_PATH" }', "fake", "CHOOSE_ placeholder"),
    ],
)
async def test_cli_config_errors_stop_the_god_with_config(
    harness_app, record, caplog, routine_extra, command_kind, message
):
    app = harness_app
    write_gods(app, *CLI_RUNNER)
    command = fake_command(record)
    routine_command = {
        "fake": command,
        "no_mcp_config": [sys.executable, str(FAKE_CLI)],
        "missing": ["aigod-no-such-cli-h17", "{mcp_config}"],
    }[command_kind]
    if routine_extra == "api_table":
        routine = API_TABLE.replace("test:api", ROUTINE)
    else:
        routine = cli_table(ROUTINE, routine_command, routine_extra)
    (app.container.config_dir / "models.toml").write_text(
        routine + cli_table(MAJOR, command), encoding="utf-8"
    )
    fresh = rebuild(app, "cli-config")
    assert loops_of(fresh) == []
    assert message in caplog.text
    [notify] = [
        task
        for task in fresh.container.task_factories
        if isinstance(task, partial) and task.func is publish_stop
    ]
    await notify()
    [params] = stopped(fresh)
    assert params["reason"] == "config" and params["god_id"] == "ignis"


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"max_calls_per_episode": None}, "max_calls_per_episode"),
        ({"think_every_s": None}, "think_every_s"),
        ({"mode": "mcp_external"}, "mcp_external runner takes no"),
        ({"mode": "api", "budget_usd": 1}, "applies only to mode cli_mcp"),
    ],
)
def test_runner_config_mode_rules(fields, message) -> None:
    values = {
        "enabled": True,
        "mode": "cli_mcp",
        "routine_model": ROUTINE,
        "major_model": MAJOR,
        "think_every_s": 20,
        "max_calls_per_episode": 3,
    }
    values.update(fields)
    values = {key: value for key, value in values.items() if value is not None}
    with pytest.raises(ValueError, match=message):
        RunnerConfig(**values)


def test_runner_config_defaults_stay_api() -> None:
    config = RunnerConfig(
        enabled=True, routine_model="a:b", major_model="a:b", budget_usd=1, think_every_s=5
    )
    assert config.mode == "api" and config.max_calls_per_episode is None
    assert RunnerConfig(enabled=True, mode="mcp_external").routine_model is None
    assert (
        RunnerConfig(
            enabled=True,
            mode="cli_mcp",
            **{
                "routine_model": "x:y",
                "major_model": "x:y",
                "think_every_s": 1,
                "max_calls_per_episode": 1,
            },
        ).budget_usd
        == 0
    )


def _uncommented(path: Path, start: str) -> str:
    lines = path.read_text(encoding="utf-8").splitlines()
    begin = next(i for i, line in enumerate(lines) if line.startswith(start))
    block = []
    for line in lines[begin:]:
        if not line.startswith("#") or line.strip() == "#":
            break
        block.append(line[2:] if line.startswith("# ") else line[1:])
    return "\n".join(block)


def test_example_harness_tables_and_gods_parse() -> None:
    models = REPO_ROOT / "config" / "models.example.toml"
    assert models.read_text(encoding="utf-8") == (
        REPO_ROOT / "hub" / "src" / "aigod" / "runner" / "models.example.toml"
    ).read_text(encoding="utf-8")
    for model in ("claude-cli:sonnet", "claude-cli:opus", "codex-cli:CHOOSE_MODEL"):
        table = tomllib.loads(_uncommented(models, f'# [models."{model}"]'))
        config = CliModelConfig.model_validate(table["models"][model])
        assert config.planner_command is not None
        if model.startswith("claude"):
            assert "{mcp_config}" in config.command and "--tools" in config.command
            assert config.env_set == {"CLAUDE_CONFIG_DIR": "CHOOSE_PATH"}
            assert "--json-schema" in config.planner_command

    gods = REPO_ROOT / "config" / "gods.example.toml"
    sol = tomllib.loads(_uncommented(gods, '# id = "sol"').replace('id = "sol"', ""))
    umbra = tomllib.loads(_uncommented(gods, '# id = "umbra"').replace('id = "umbra"', ""))
    assert RunnerConfig.model_validate(sol["runner"]).mode == "cli_mcp"
    assert RunnerConfig.model_validate(umbra["runner"]).mode == "mcp_external"
