"""Run gods and voice planners through local CLI harnesses (h17, DECISIONS D-18).

A `cli_mcp` god wakes every `think_every_s`. Each wake starts a local CLI (for example
`claude -p`) in a fresh temp folder with a per-god MCP config that points at the hub's
`/mcp`. The CLI calls tools there with the god's own bearer, so roles, mana, cooldowns
and logging still apply. The hub enforces the wake timeout, the action cap per wake and
the wake cap per episode itself.

Never log a harness's stdout or stderr (it may hold model output) or an environment
value. Log exit codes and stripped variable names only.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import traceback
from collections.abc import Awaitable, Callable, Iterable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, BinaryIO, Literal

from pydantic import Field, model_validator

from aigod.contracts.common import ContractModel, utc_now
from aigod.contracts.config import RunnerConfig
from aigod.contracts.errors import HubError
from aigod.contracts.events import Event
from aigod.core.container import ServiceContainer
from aigod.gods.registry import GodIdentity
from aigod.runner.budget import AccountingError, Budget
from aigod.runner.harness_usage import (
    MAX_STDOUT_BYTES,
    HarnessUsageLog,
    HarnessUsageRecord,
    parse_claude_result,
)
from aigod.runner.loop import MAJOR_EVENTS, GodLoop

logger = logging.getLogger(__name__)

GOD_PLACEHOLDERS = ("model", "mcp_config", "mcp_url", "token_env", "system_prompt_file")
PLANNER_PLACEHOLDERS = ("model", "json_schema", "system_prompt_file")
FAILURE_BACKOFF_S = 30.0
MAX_FAILURE_BACKOFF_S = 900.0
MAX_FAILURES = 5
KILL_WAIT_S = 10.0
MCP_SERVER_NAME = "worldbox"

_STRIP_EXACT = frozenset(
    {"CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "WORLDBOX_MCP_TOKEN", "OBS_PASSWORD"}
)
_STRIP_SUFFIXES = ("_API_KEY", "_AUTH_TOKEN", "_BASE_URL")
_STRIP_PREFIXES = ("TWITCH_", "YOUTUBE_", "AIGOD_")
_ARGV_KEYS = frozenset({"command", "planner_command"})


class CliModelConfig(ContractModel):
    """One `[models."<id>"]` table with `adapter = "cli"` (CONTRACTS section 9.5)."""

    adapter: Literal["cli"]
    command: list[str] = Field(min_length=1)
    planner_command: list[str] | None = Field(default=None, min_length=1)
    subscription: bool = True
    env_set: dict[str, str] = Field(default_factory=dict)
    env_strip: list[str] = Field(default_factory=list)
    timeout_s: float = Field(default=300.0, gt=0, allow_inf_nan=False)
    max_parallel: int = Field(default=1, ge=1, strict=True)
    max_actions_per_wake: int = Field(default=6, ge=1, strict=True)
    input_usd_per_million: Decimal = Field(default=Decimal(0), allow_inf_nan=False)
    output_usd_per_million: Decimal = Field(default=Decimal(0), allow_inf_nan=False)
    # Not used by a harness; accepted so a copied table stays valid.
    max_input_tokens: int | None = Field(default=None, gt=0)

    @model_validator(mode="before")
    @classmethod
    def reject_empty_strings(cls, data: Any) -> Any:
        # An argv may hold an empty argument (for example `--tools ""`).
        if not isinstance(data, dict):
            return data
        for key in ("api_key_env", "base_url"):
            if key in data:
                raise ValueError(f"a cli table has no {key}")
        for key, value in data.items():
            if key in _ARGV_KEYS:
                continue
            if value == "" or (isinstance(value, list) and "" in value):
                raise ValueError(f"{key} must not be an empty string")
        for key in _ARGV_KEYS:
            argv = data.get(key)
            if isinstance(argv, list) and argv and argv[0] == "":
                raise ValueError(f"{key} must start with an executable")
        return data

    @model_validator(mode="after")
    def check_prices_and_env(self) -> CliModelConfig:
        if self.input_usd_per_million != 0 or self.output_usd_per_million != 0:
            raise ValueError("a cli table must have zero prices")
        for name in self.env_set:
            if is_stripped_name(name.upper()):
                raise ValueError(f"env_set may not set {name}")
        return self


class HarnessMissing(Exception):
    """The harness executable is not on PATH."""


@dataclass(frozen=True)
class HarnessResult:
    exit_code: int | None
    timed_out: bool = False
    stopped: bool = False
    stdout: bytes = b""


def is_cli_table(entry: object) -> bool:
    return isinstance(entry, dict) and entry.get("adapter") == "cli"


def is_stripped_name(upper: str) -> bool:
    """True for a name the built-in rules remove (CONTRACTS section 9.5)."""
    return (
        upper in _STRIP_EXACT
        or upper.endswith(_STRIP_SUFFIXES)
        or upper.startswith(_STRIP_PREFIXES)
    )


def harness_env(
    base: Mapping[str, str],
    *,
    own_token_env: str | None,
    env_strip: Iterable[str] = (),
    env_set: Mapping[str, str] | None = None,
    also_strip: Iterable[str] = (),
) -> tuple[dict[str, str], list[str]]:
    """Return the subprocess environment and the sorted names that were removed.

    Order: the built-in rules (the god's own `token_env` is kept), then `also_strip`
    (other identities' token variables) and the table's `env_strip`, then `env_set`.
    """
    keep = own_token_env.upper() if own_token_env else None
    extra = {name.upper() for name in also_strip if name.upper() != keep}
    extra |= {name.upper() for name in env_strip}
    env: dict[str, str] = {}
    stripped: list[str] = []
    for name, value in base.items():
        upper = name.upper()
        if (upper != keep and is_stripped_name(upper)) or upper in extra:
            stripped.append(name)
        else:
            env[name] = value
    env.update(env_set or {})
    return env, sorted(stripped)


def render_argv(template: Iterable[str], values: Mapping[str, str]) -> list[str]:
    """Replace `{name}` placeholders. Unknown braces stay as written."""
    argv = []
    for arg in template:
        for name, value in values.items():
            arg = arg.replace("{" + name + "}", value)
        argv.append(arg)
    return argv


def mcp_config(url: str, token_env: str) -> dict[str, Any]:
    """The per-god MCP config. It names the bearer variable; it never holds the token."""
    return {
        "mcpServers": {
            MCP_SERVER_NAME: {
                "type": "http",
                "url": url,
                "headers": {"Authorization": "Bearer ${" + token_env + "}"},
            }
        }
    }


def hub_mcp_url(host: str, port: int) -> str:
    if host in {"", "0.0.0.0", "::"}:
        host = "127.0.0.1"
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    return f"http://{host}:{port}/mcp"


def resolve_executable(name: str) -> str | None:
    """Find the executable on PATH (a `.exe` or `.cmd` shim on Windows)."""
    return shutil.which(name)


def provider_model(model_id: str) -> str:
    return model_id.partition(":")[2] or model_id


def _popen_options() -> dict[str, Any]:
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def kill_tree(proc: subprocess.Popen[bytes]) -> None:
    """Kill the process and every child it started."""
    if proc.poll() is not None:
        return
    try:
        if sys.platform == "win32":
            taskkill = shutil.which("taskkill") or "taskkill"
            subprocess.run(
                [taskkill, "/T", "/F", "/PID", str(proc.pid)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=KILL_WAIT_S,
                check=False,
            )
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    if proc.poll() is None:
        try:
            proc.kill()
        except OSError:
            pass


def _spawn(
    argv: list[str], cwd: Path, env: Mapping[str, str], capture_stdout: bool
) -> subprocess.Popen[bytes]:
    # Popen returns at once; the waiting happens in worker threads.
    return subprocess.Popen(
        argv,
        cwd=cwd,
        env=dict(env),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE if capture_stdout else subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        **_popen_options(),
    )


def _write_stdin(stream: BinaryIO, data: bytes) -> None:
    # A child may exit before consuming all of its input.
    with suppress(OSError), stream:
        stream.write(data)


class _CapturedStdout:
    def __init__(self, stream: BinaryIO) -> None:
        self._buffer = bytearray()
        self._lock = threading.Lock()
        self._reader = threading.Thread(target=self._drain, args=(stream,), daemon=True)
        self._reader.start()

    def _drain(self, stream: BinaryIO) -> None:
        with suppress(OSError), stream:
            fd = stream.fileno()
            while chunk := os.read(fd, 64 * 1024):
                with self._lock:
                    remaining = MAX_STDOUT_BYTES + 1 - len(self._buffer)
                    self._buffer.extend(chunk[:remaining])

    def finish(self) -> bytes:
        # A descendant can hold the pipe open after the harness exits. The daemon
        # reader then keeps one fd and its buffer until that descendant exits.
        self._reader.join(timeout=2)
        with self._lock:
            if len(self._buffer) > MAX_STDOUT_BYTES:
                return b""
            return bytes(self._buffer)


async def run_harness(
    argv: list[str],
    *,
    cwd: Path,
    env: Mapping[str, str],
    stdin: bytes,
    timeout_s: float,
    stop: asyncio.Event | None = None,
    capture_stdout: bool = False,
) -> HarnessResult:
    """Run one harness process. Kill its tree on timeout, on `stop`, or on cancel.

    It uses `subprocess.Popen` and worker threads, so it works on any event loop.
    """
    executable = resolve_executable(argv[0])
    if executable is None:
        raise HarnessMissing(argv[0])
    proc = _spawn([executable, *argv[1:]], cwd, env, capture_stdout)
    stdout = None
    if capture_stdout:
        assert proc.stdin is not None and proc.stdout is not None
        stdout = _CapturedStdout(proc.stdout)
        threading.Thread(target=_write_stdin, args=(proc.stdin, stdin), daemon=True).start()
        io = asyncio.ensure_future(asyncio.to_thread(proc.wait))
    else:
        io = asyncio.ensure_future(asyncio.to_thread(proc.communicate, stdin))
    waiters: set[asyncio.Future[Any]] = {io}
    stop_task = asyncio.ensure_future(stop.wait()) if stop is not None else None
    if stop_task is not None:
        waiters.add(stop_task)
    try:
        done, _ = await asyncio.wait(
            waiters, timeout=timeout_s, return_when=asyncio.FIRST_COMPLETED
        )
        if io in done:
            io.result()
            out = b"" if stdout is None else await asyncio.to_thread(stdout.finish)
            return HarnessResult(proc.returncode, stdout=out)
        stopped = stop_task is not None and stop_task in done
        await asyncio.to_thread(kill_tree, proc)
        try:
            await asyncio.wait_for(asyncio.shield(io), KILL_WAIT_S)
        except TimeoutError:
            logger.warning("Harness process %s did not exit after kill", proc.pid)
        return HarnessResult(proc.poll(), timed_out=not stopped, stopped=stopped)
    except BaseException:
        kill_tree(proc)
        raise
    finally:
        if stop_task is not None:
            stop_task.cancel()


def placeholder_env(config: CliModelConfig) -> bool:
    """True while an `env_set` value is still an example placeholder (`CHOOSE_PATH`)."""
    return any("CHOOSE_" in value for value in config.env_set.values())


def check_cli_models(runner: RunnerConfig, table: Mapping[str, Any]) -> dict[str, CliModelConfig]:
    """Validate a `cli_mcp` god's harness tables. Raise ValueError with a safe message."""
    models: dict[str, CliModelConfig] = {}
    for model in dict.fromkeys((runner.routine_model, runner.major_model)):
        assert model is not None
        provider, _, name = model.partition(":")
        if not provider or not name:
            raise ValueError("model IDs must use provider:model")
        if model not in table:
            raise ValueError(f"models_file has no table for {model}")
        if not is_cli_table(table[model]):
            raise ValueError(f'mode cli_mcp needs an adapter = "cli" table for {model}')
        try:
            config = CliModelConfig.model_validate(table[model])
        except ValueError as exc:
            errors = getattr(exc, "errors", None)
            reason = errors()[0]["msg"] if callable(errors) else str(exc)
            raise ValueError(f"invalid cli table for {model}: {reason}") from None
        if placeholder_env(config):
            raise ValueError(f"replace the CHOOSE_ placeholder in env_set for {model}")
        if not any("{mcp_config}" in arg for arg in config.command):
            raise ValueError(f"the command for {model} needs {{mcp_config}}")
        if resolve_executable(config.command[0]) is None:
            raise ValueError(f"harness executable {config.command[0]} was not found")
        models[model] = config
    return models


class CliGodLoop(GodLoop):
    """A `cli_mcp` god: one harness process per wake (h17)."""

    def __init__(
        self,
        container: ServiceContainer,
        god_id: str,
        config: RunnerConfig,
        models: Mapping[str, CliModelConfig],
        slots: Mapping[str, asyncio.Semaphore],
        budget: Budget,
        *,
        mcp_url: str,
        cli_model_ids: Iterable[str] = (),
        also_strip: Iterable[str] = (),
        environ: Mapping[str, str] | None = None,
        usage_log: HarnessUsageLog | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        super().__init__(container, god_id, config, {}, budget, sleep=sleep)
        assert config.max_calls_per_episode is not None
        self.models = models
        self.slots = slots
        self.mcp_url = mcp_url
        self.also_strip = tuple(also_strip)
        self.environ = environ
        self.usage_log = usage_log
        self.max_calls = config.max_calls_per_episode
        self.calls = budget.wake_count(god_id, {*cli_model_ids, *models})
        self._env_logged = False

    async def run(self) -> None:
        registry = self.container.get("god_registry")
        failures = 0
        unexpected_failures = 0
        try:
            while registry.is_enabled(self.god_id):
                if self.calls >= self.max_calls:
                    await self._publish_stop(
                        "call_cap", f"max_calls_per_episode {self.max_calls} reached"
                    )
                    return
                try:
                    ok = await self.wake(registry.get(self.god_id))
                except HarnessMissing as exc:
                    await self._publish_stop("config", f"harness executable {exc} was not found")
                    return
                except AccountingError as exc:
                    await self._publish_stop("accounting", str(exc))
                    return
                except HubError as exc:
                    logger.warning("Runner %s wake failed (%s)", self.god_id, exc.code)
                except Exception as exc:
                    detail = type(exc).__name__
                    frames = "\n".join(
                        f'  File "{frame.f_code.co_filename}", line {line}, '
                        f"in {frame.f_code.co_name}"
                        for frame, line in traceback.walk_tb(exc.__traceback__)
                    )
                    logger.error(
                        "Runner %s unexpected %s\nTraceback (most recent call last):\n%s",
                        self.god_id,
                        detail,
                        frames,
                    )
                    unexpected_failures += 1
                    if unexpected_failures == 5:
                        await self._publish_stop("error", detail)
                        return
                    await self.sleep(min(60, 5 * 2 ** (unexpected_failures - 1)))
                    continue
                else:
                    unexpected_failures = 0
                    if ok:
                        failures = 0
                    else:
                        failures += 1
                        if failures >= MAX_FAILURES:
                            await self._publish_stop(
                                "harness", f"{MAX_FAILURES} failed harness wakes in a row"
                            )
                            return
                        if self.calls < self.max_calls:
                            await self.sleep(
                                min(
                                    MAX_FAILURE_BACKOFF_S,
                                    FAILURE_BACKOFF_S * 2 ** (failures - 1),
                                )
                            )
                        continue
                if self.calls < self.max_calls:
                    await self.sleep(self.config.think_every_s or 0)
        finally:
            try:
                self._unsubscribe()
            except HubError as exc:
                logger.warning("Runner %s unsubscribe failed (%s)", self.god_id, exc.code)

    def choose_model(self) -> str:
        """Pick the model once per wake; a CLI turn cannot switch models."""
        assert self.config.routine_model is not None and self.config.major_model is not None
        if any(
            event["importance"] >= 70 or event["type"] in MAJOR_EVENTS
            for event in self._seen_events.values()
        ):
            return self.config.major_model
        return self.config.routine_model

    def _base_instructions(self) -> str:
        # The model is chosen after the context is built, so name the smaller cap.
        cap = min(config.max_actions_per_wake for config in self.models.values())
        return (
            "You are playing WorldBox through the hub's worldbox MCP server. The input is a "
            "JSON context: whoami, new events and your journal. Observe before acting and give "
            "an intent for actions. Use the worldbox tools to affect the game or to speak. "
            f"Use at most {cap} acting tool calls this wake, then stop."
        )

    async def wake(self, identity: GodIdentity) -> bool:
        """Run one harness wake. Return False when the harness failed or timed out."""
        specs = self.container.get("tool_registry").list_for(identity)
        messages = await self._context(identity, {spec.name for spec in specs})
        model = self.choose_model()
        config = self.models[model]
        if resolve_executable(config.command[0]) is None:
            raise HarnessMissing(config.command[0])
        token_env = identity.config.token_env
        async with self.slots[model]:
            if self.calls >= self.max_calls:
                return True
            # Count the wake before starting, in case the hub exits while it runs.
            self.budget.record_wake(self.god_id, model)
            self.calls += 1
            workdir = Path(tempfile.mkdtemp(prefix="aigod-harness-"))
            try:
                prompt_file = workdir / "system_prompt.md"
                prompt_file.write_text(messages[0]["content"], encoding="utf-8")
                config_file = workdir / "mcp.json"
                config_file.write_text(
                    json.dumps(mcp_config(self.mcp_url, token_env), indent=2), encoding="utf-8"
                )
                argv = render_argv(
                    config.command,
                    {
                        "model": provider_model(model),
                        "mcp_config": str(config_file),
                        "mcp_url": self.mcp_url,
                        "token_env": token_env,
                        "system_prompt_file": str(prompt_file),
                    },
                )
                env, stripped = harness_env(
                    os.environ if self.environ is None else self.environ,
                    own_token_env=token_env,
                    env_strip=config.env_strip,
                    env_set=config.env_set,
                    also_strip=self.also_strip,
                )
                if not self._env_logged:
                    self._env_logged = True
                    logger.info(
                        "Runner %s harness environment: stripped %s",
                        self.god_id,
                        ", ".join(stripped) or "nothing",
                    )
                stop = asyncio.Event()
                actions = self.container.get("event_bus").subscribe(self._is_own_action)
                watcher = asyncio.create_task(
                    _watch_actions(actions, config.max_actions_per_wake, stop)
                )
                try:
                    result = await run_harness(
                        argv,
                        cwd=workdir,
                        env=env,
                        stdin=messages[1]["content"].encode("utf-8"),
                        timeout_s=config.timeout_s,
                        stop=stop,
                        capture_stdout=True,
                    )
                finally:
                    watcher.cancel()
                    await actions.aclose()
            finally:
                shutil.rmtree(workdir, ignore_errors=True)
            if self.usage_log is not None:
                if result.stopped:
                    outcome = "stopped"
                elif result.timed_out:
                    outcome = "timeout"
                elif result.exit_code != 0:
                    outcome = "error"
                else:
                    outcome = "ok"
                # A killed process printed no result, so only ok and error carry usage.
                usage = parse_claude_result(result.stdout) if outcome in {"ok", "error"} else None
                self.usage_log.append(
                    HarnessUsageRecord(
                        god_id=self.god_id,
                        model=model,
                        wall_time=utc_now(),
                        outcome=outcome,
                        reported=usage is not None,
                        tokens_in=usage.tokens_in if usage else 0,
                        tokens_out=usage.tokens_out if usage else 0,
                        tokens_cache_read=usage.tokens_cache_read if usage else 0,
                        tokens_cache_write=usage.tokens_cache_write if usage else 0,
                        num_turns=usage.num_turns if usage else None,
                        notional_usd=usage.notional_usd if usage else None,
                        models=usage.models if usage else None,
                    )
                )
        if result.stopped:
            logger.info(
                "Runner %s harness stopped after %s actions",
                self.god_id,
                config.max_actions_per_wake,
            )
        elif result.timed_out:
            logger.warning("Runner %s harness timed out after %ss", self.god_id, config.timeout_s)
            return False
        elif result.exit_code != 0:
            logger.warning("Runner %s harness exited with code %s", self.god_id, result.exit_code)
            return False
        self._seen_events.clear()
        self._dropped = 0
        return True

    def _is_own_action(self, event: Event) -> bool:
        return event.type == "god_action" and event.caused_by == self.god_id


async def _watch_actions(actions: Any, limit: int, stop: asyncio.Event) -> None:
    count = 0
    async for _event in actions:
        count += 1
        if count >= limit:
            stop.set()
            return
