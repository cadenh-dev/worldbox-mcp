"""x18: a cli_mcp wake records the harness's own token usage. A fake CLI; no network."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import sys
import time
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from aigod.contracts.config import RunnerConfig
from aigod.core.app import build_app
from aigod.core.config import load_hub_config
from aigod.core.testing import TEST_GOD_TOKEN_ENV, FixedClock, make_test_config_dir
from aigod.runner.budget import Budget
from aigod.runner.harness import CliGodLoop, CliModelConfig, render_argv, run_harness
from aigod.runner.harness_usage import MAX_STDOUT_BYTES, HarnessUsageLog, read_harness_usage
from aigod.runner.loop import GodLoop

FAKE_CLI = Path(__file__).with_name("harness_fake_cli.py")
ROUTINE = "fake-cli:sonnet"
MAJOR = "fake-cli:opus"
START = datetime(2026, 12, 6, tzinfo=UTC)
MARKER = "MODEL-OUTPUT-MARKER"
USAGE: dict[str, Any] = {
    "type": "result",
    "subtype": "success",
    "is_error": False,
    "result": MARKER,
    "num_turns": 2,
    "total_cost_usd": 0.25,
    "usage": {
        "input_tokens": 11,
        "output_tokens": 22,
        "cache_read_input_tokens": 3,
        "cache_creation_input_tokens": 4,
    },
}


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
        *extra,
    ]


def cli_model(record: Path, *extra: str, **fields: Any) -> CliModelConfig:
    return CliModelConfig(adapter="cli", command=fake_command(record, *extra), **fields)


def usage_args(usage: dict[str, Any] | None = None) -> tuple[str, str]:
    return "--usage", json.dumps(USAGE if usage is None else usage)


def runner(**fields: Any) -> RunnerConfig:
    values: dict[str, Any] = {
        "enabled": True,
        "mode": "cli_mcp",
        "routine_model": ROUTINE,
        "major_model": MAJOR,
        "think_every_s": 20,
        "max_calls_per_episode": 3,
    }
    values.update(fields)
    return RunnerConfig(**values)


def runs(record: Path) -> list[dict[str, Any]]:
    path = record / "runs.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def usage_path(app) -> Path:
    return app.container.get("episode").path / "harness_usage.jsonl"


def rows(app) -> list[Any]:
    return read_harness_usage(usage_path(app))


def runner_usage_rows(app) -> list[dict[str, Any]]:
    path = app.container.get("episode").path / "runner_usage.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


@pytest.fixture
def record(tmp_path: Path) -> Path:
    folder = tmp_path / "record"
    folder.mkdir()
    return folder


@pytest.fixture
def cli_app(tmp_path, monkeypatch, config_dir, bridge):
    directory = make_test_config_dir(tmp_path)
    monkeypatch.setenv(TEST_GOD_TOKEN_ENV, "harness-usage-token")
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


def make_loop(
    app,
    models: dict[str, CliModelConfig],
    *,
    budget: Budget | None = None,
    usage: HarnessUsageLog | None = None,
    config: RunnerConfig | None = None,
    sleep: Sleeps | None = None,
) -> CliGodLoop:
    container = app.container
    budget = budget or Budget(0, {}, {}, container.get("episode").path / "runner_usage.jsonl")
    slots = {model: asyncio.Semaphore(cfg.max_parallel) for model, cfg in models.items()}
    return CliGodLoop(
        container,
        "ignis",
        config or runner(),
        models,
        slots,
        budget,
        mcp_url="http://127.0.0.1:8730/mcp",
        usage_log=usage or HarnessUsageLog(usage_path(app)),
        sleep=sleep or Sleeps(),
    )


def identity(app):
    return app.container.get("god_registry").get("ignis")


async def _wait_for(predicate, limit_s: float = 20.0) -> None:
    deadline = time.monotonic() + limit_s
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.05)


# --- one row per wake ----------------------------------------------------------------


async def test_a_wake_writes_one_row_with_the_reported_usage(cli_app, record) -> None:
    models = {ROUTINE: cli_model(record, *usage_args()), MAJOR: cli_model(record)}
    loop = make_loop(cli_app, models)
    assert await loop.wake(identity(cli_app))

    [row] = rows(cli_app)
    assert row.god_id == "ignis" and row.model == ROUTINE
    assert row.outcome == "ok" and row.reported is True
    assert (row.tokens_in, row.tokens_out) == (11, 22)
    assert (row.tokens_cache_read, row.tokens_cache_write) == (3, 4)
    assert row.num_turns == 2
    assert row.notional_usd == Decimal("0.25")
    assert row.wall_time.tzinfo is not None


async def test_a_cli_that_prints_no_result_is_unreported(cli_app, record) -> None:
    models = {ROUTINE: cli_model(record), MAJOR: cli_model(record)}
    loop = make_loop(cli_app, models)
    assert await loop.wake(identity(cli_app))

    [row] = rows(cli_app)
    assert row.outcome == "ok" and row.reported is False
    assert (row.tokens_in, row.tokens_out) == (0, 0)
    assert row.notional_usd is None


async def test_a_non_zero_exit_keeps_the_printed_tokens(cli_app, record) -> None:
    models = {
        ROUTINE: cli_model(record, *usage_args(), "--exit", "3"),
        MAJOR: cli_model(record),
    }
    loop = make_loop(cli_app, models)
    assert not await loop.wake(identity(cli_app))

    [row] = rows(cli_app)
    assert row.outcome == "error" and row.reported is True
    assert row.tokens_in == 11


async def test_a_wake_keeps_usage_when_a_grandchild_inherits_stdout(
    cli_app, record, tmp_path, caplog
) -> None:
    pidfile = tmp_path / "grandchild.pid"
    models = {
        ROUTINE: cli_model(
            record,
            "--grandchild",
            str(pidfile),
            "--grandchild-sleep",
            "30",
            *usage_args(),
            timeout_s=4.0,
        ),
        MAJOR: cli_model(record),
    }
    loop = make_loop(cli_app, models)
    started = time.monotonic()
    try:
        # Bound the test on the old implementation too, then release its stdout pipe.
        # finish() alone may wait 2 s; leave margin for a loaded machine.
        assert await asyncio.wait_for(loop.wake(identity(cli_app)), 5.0) is True
        assert time.monotonic() - started < 5.0
        [row] = rows(cli_app)
        assert row.outcome == "ok" and row.reported is True
        assert row.tokens_in == 11
        assert "did not exit after kill" not in caplog.text
    finally:
        if pidfile.exists():
            pid = int(pidfile.read_text(encoding="utf-8"))
            os.kill(pid, signal.SIGTERM if sys.platform == "win32" else signal.SIGKILL)


async def test_stdout_overflow_is_drained_and_discarded(cli_app, record, tmp_path) -> None:
    chunks = MAX_STDOUT_BYTES // (64 * 1024) + 2
    args = ("--stdout-chunks", str(chunks), *usage_args())
    result = await run_harness(
        render_argv(fake_command(record, *args), {"model": ROUTINE, "mcp_config": ""}),
        cwd=tmp_path,
        env=os.environ,
        stdin=b"{}",
        timeout_s=10,
        capture_stdout=True,
    )
    assert result.exit_code == 0 and not result.timed_out
    assert len(result.stdout) == 0

    models = {ROUTINE: cli_model(record, *args), MAJOR: cli_model(record)}
    loop = make_loop(cli_app, models)
    assert await loop.wake(identity(cli_app))
    [row] = rows(cli_app)
    assert row.outcome == "ok" and row.reported is False


async def test_a_timeout_writes_a_row_without_usage(cli_app, record) -> None:
    models = {
        ROUTINE: cli_model(record, "--sleep", "60", *usage_args(), timeout_s=1.0),
        MAJOR: cli_model(record),
    }
    loop = make_loop(cli_app, models)
    started = time.monotonic()
    assert not await loop.wake(identity(cli_app))
    assert time.monotonic() - started < 30

    [row] = rows(cli_app)
    assert row.outcome == "timeout" and row.reported is False
    assert (row.tokens_in, row.tokens_out) == (0, 0)


async def test_the_action_cap_gives_stopped_without_usage(cli_app, record) -> None:
    models = {
        ROUTINE: cli_model(record, "--sleep", "60", max_actions_per_wake=1),
        MAJOR: cli_model(record),
    }
    loop = make_loop(cli_app, models)
    bus = cli_app.container.get("event_bus")
    wake = asyncio.create_task(loop.wake(identity(cli_app)))
    await _wait_for(lambda: bool(runs(record)))
    await bus.publish_hub("god_action", caused_by="ignis", params={"tool": "cast"})
    assert await asyncio.wait_for(wake, 20) is True

    [row] = rows(cli_app)
    assert row.outcome == "stopped" and row.reported is False
    assert row.tokens_in == 0


# --- nothing leaks, nothing is billed ------------------------------------------------


async def test_the_result_text_never_reaches_the_logs(cli_app, record, caplog) -> None:
    models = {
        ROUTINE: cli_model(record, *usage_args(), "--noise", MARKER),
        MAJOR: cli_model(record),
    }
    loop = make_loop(cli_app, models)
    caplog.set_level(logging.DEBUG)
    assert await loop.wake(identity(cli_app))
    assert MARKER not in caplog.text
    assert MARKER not in usage_path(cli_app).read_text(encoding="utf-8")
    [row] = rows(cli_app)
    assert row.reported is True


async def test_notional_usd_never_reaches_the_runner_budget(cli_app, record) -> None:
    costly = {**USAGE, "total_cost_usd": 5}
    models = {ROUTINE: cli_model(record, *usage_args(costly)), MAJOR: cli_model(record)}
    path = cli_app.container.get("episode").path / "runner_usage.jsonl"
    budget = Budget(1.0, {"ignis": 1.0}, {}, path)
    loop = make_loop(cli_app, models, budget=budget, config=runner(max_calls_per_episode=5))

    assert await loop.wake(identity(cli_app))
    assert await loop.wake(identity(cli_app))

    assert runner_usage_rows(cli_app) == [
        {"god_id": "ignis", "model": ROUTINE, "usd_delta": "0"},
        {"god_id": "ignis", "model": ROUTINE, "usd_delta": "0"},
    ], "one zero row per wake, as h17 wrote them"
    assert budget.exhausted("ignis") is None
    assert budget._total == Decimal(0), "notional USD never reaches the budget"
    assert budget._spend == {}
    [first, second] = rows(cli_app)
    assert first.notional_usd == Decimal("5") and second.notional_usd == Decimal("5")
    assert first.tokens_in == 11


async def test_a_failing_usage_write_logs_and_the_wake_continues(
    cli_app, record, tmp_path, caplog
) -> None:
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("x", encoding="utf-8")
    log = HarnessUsageLog(blocker / "harness_usage.jsonl")
    models = {ROUTINE: cli_model(record, *usage_args()), MAJOR: cli_model(record)}
    loop = make_loop(cli_app, models, usage=log)
    caplog.set_level(logging.WARNING)
    assert await loop.wake(identity(cli_app))
    assert "Could not save harness usage" in caplog.text
    assert runs(record), "the harness still ran"


# --- service startup ----------------------------------------------------------------


def cli_table(model: str, command: list[str]) -> str:
    return f'[models."{model}"]\nadapter = "cli"\ncommand = {json.dumps(command)}\n'


def loops_of(app) -> list[CliGodLoop]:
    return [
        task.__self__
        for task in app.container.task_factories
        if isinstance(getattr(task, "__self__", None), GodLoop)
    ]


def test_the_service_gives_every_cli_loop_the_episode_usage_log(cli_app, record) -> None:
    app = cli_app
    gods_file = app.container.config_dir / "gods.toml"
    gods_file.write_text(
        gods_file.read_text(encoding="utf-8")
        + 'runner = { enabled = true, mode = "cli_mcp", routine_model = "fake-cli:sonnet", '
        'major_model = "fake-cli:opus", think_every_s = 20, max_calls_per_episode = 5 }\n',
        encoding="utf-8",
    )
    command = fake_command(record)
    (app.container.config_dir / "models.toml").write_text(
        cli_table(ROUTINE, command) + cli_table(MAJOR, command), encoding="utf-8"
    )
    fresh = build_app(app.config, config_dir=app.container.config_dir, episode_slug="x18-usage")
    [loop] = loops_of(fresh)
    assert loop.usage_log is not None
    assert loop.usage_log.path == fresh.container.get("episode").path / "harness_usage.jsonl"


async def test_no_usage_log_means_no_rows(cli_app, record) -> None:
    """A bare `CliGodLoop` (h17 tests) writes no harness rows at all."""
    models = {ROUTINE: cli_model(record, *usage_args()), MAJOR: cli_model(record)}
    container = cli_app.container
    budget = Budget(0, {}, {}, container.get("episode").path / "runner_usage.jsonl")
    loop = CliGodLoop(
        container,
        "ignis",
        runner(),
        models,
        {model: asyncio.Semaphore(1) for model in models},
        budget,
        mcp_url="http://127.0.0.1:8730/mcp",
        usage_log=None,
        sleep=Sleeps(),
    )
    assert await loop.wake(identity(cli_app))
    assert not usage_path(cli_app).exists()
    assert len(runner_usage_rows(cli_app)) == 1
