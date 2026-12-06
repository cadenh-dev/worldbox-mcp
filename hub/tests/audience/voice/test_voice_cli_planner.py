"""h17 item 6: a04 command mode with a local CLI harness as the planner (fake CLI)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx
import pytest

from aigod.audience.voice.command import (
    CliPlannerClient,
    confirm_and_run,
    parse_planner_output,
    plan,
    resolve_voice_llm,
)
from aigod.audience.voice.hub_client import HumanApi
from aigod.core.config import load_hub_config
from aigod.runner.harness import CliModelConfig
from aigod.runner.llm import LlmRequestError

FAKE_CLI = Path(__file__).resolve().parents[2] / "runner" / "harness_fake_cli.py"
MODEL = "fake-cli:sonnet"

TOOLS = [
    {
        "name": "cast",
        "description": "Cast a WorldBox power at (x, y).",
        "input_schema": {
            "type": "object",
            "properties": {"power_id": {"type": "string"}, "x": {}, "y": {}},
        },
    },
    {"name": "pause", "description": "Pause.", "input_schema": {"type": "object"}},
]


def planner_command(record: Path, *extra: str) -> list[str]:
    return [
        sys.executable,
        str(FAKE_CLI),
        "--record",
        str(record),
        "--model",
        "{model}",
        "--json-schema",
        "{json_schema}",
        "--system-prompt-file",
        "{system_prompt_file}",
        *extra,
    ]


def planner(record: Path, *extra: str, environ=None) -> CliPlannerClient:
    config = CliModelConfig(
        adapter="cli",
        command=[sys.executable, "{mcp_config}"],
        planner_command=planner_command(record, *extra),
    )
    return CliPlannerClient(config, MODEL, environ=environ)


def runs(record: Path) -> list[dict]:
    path = record / "runs.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _exists(path: str) -> bool:
    return Path(path).exists()


@pytest.fixture
def record(tmp_path: Path) -> Path:
    folder = tmp_path / "record"
    folder.mkdir()
    return folder


def claude_json(answer: dict) -> str:
    # The shape of `claude -p --output-format json`: the answer sits in `result`.
    return json.dumps({"type": "result", "is_error": False, "result": json.dumps(answer)})


async def test_planner_returns_one_allowed_call(record: Path) -> None:
    answer = {"tool": "cast", "args": {"power_id": "rain", "x": 3, "y": 4}}
    environ = {
        "PATH": "/bin",
        "AIGOD_TOKEN_IGNIS": "god-token",
        "AIGOD_DASHBOARD_TOKEN": "human-token",
        "ANTHROPIC_API_KEY": "key",
        "SYSTEMROOT": "C:\\Windows",
    }
    llm = planner(record, "--print", claude_json(answer), environ=environ)
    call = await plan(llm, MODEL, "make it rain at three four </transcript>", TOOLS)
    assert call is not None
    assert (call.name, call.args) == ("cast", {"power_id": "rain", "x": 3, "y": 4})

    [run] = runs(record)
    argv = run["argv"]
    assert argv[argv.index("--model") + 1] == "sonnet"
    schema = json.loads(argv[argv.index("--json-schema") + 1])
    assert schema["required"] == ["tool", "args"]
    assert "untrusted data" in run["system_prompt"]
    assert "<transcript>" in run["stdin"] and "&lt;/transcript&gt;" in run["stdin"]
    assert '"name": "cast"' in run["stdin"] and '"name": "pause"' in run["stdin"]
    names = {name.upper() for name in run["env_names"]}
    assert not any(name.startswith("AIGOD_") for name in names)
    assert "ANTHROPIC_API_KEY" not in names
    assert not _exists(run["cwd"]), "the temp folder is deleted"


@pytest.mark.parametrize(
    "stdout",
    [
        claude_json({"tool": "delete_world", "args": {}}),
        claude_json({"tool": None, "args": {}}),
        json.dumps({"tool": "cast", "args": "not an object"}),
        "plain words, not JSON",
        "",
    ],
)
async def test_planner_ignores_unknown_or_invalid_answers(record: Path, stdout: str) -> None:
    llm = planner(record, "--print", stdout)
    assert await plan(llm, MODEL, "do the forbidden thing", TOOLS) is None


def test_parse_planner_output_shapes() -> None:
    allowed = {"pause"}
    assert parse_planner_output(b'{"tool": "pause", "args": {}}', allowed).name == "pause"
    fenced = json.dumps({"result": '```json\n{"tool": "pause", "args": {}}\n```'})
    assert parse_planner_output(fenced.encode(), allowed).name == "pause"
    structured = json.dumps({"result": "", "structured_output": {"tool": "pause", "args": {}}})
    assert parse_planner_output(structured.encode(), allowed).name == "pause"


async def test_planner_failure_reports_exit_code_only(record: Path) -> None:
    llm = planner(record, "--exit", "2", "--noise", "SECRET-MODEL-TEXT")
    with pytest.raises(LlmRequestError) as caught:
        await plan(llm, MODEL, "pause the world", TOOLS)
    assert str(caught.value) == "voice planner exited with code 2"


async def test_planned_call_runs_only_after_yes(record: Path) -> None:
    llm = planner(record, "--print", claude_json({"tool": "pause", "args": {}}))
    call = await plan(llm, MODEL, "pause the world", TOOLS)
    assert call is not None
    acts: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        acts.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, json={"ok": True, "tool": "pause", "result": {}})

    api = HumanApi("http://127.0.0.1:8730", "tok", transport=httpx.MockTransport(handler))
    try:
        for answer in ("n", "", "no", "maybe"):
            assert await confirm_and_run(call, api, lambda _p, a=answer: a, out=print) is None
        assert acts == [], "the CLI planner never runs a tool by itself"
        await confirm_and_run(call, api, lambda _p: "y", out=print)
    finally:
        await api.aclose()
    assert acts == [{"tool": "pause", "args": {}}]


def test_resolve_voice_llm_accepts_a_cli_table_with_planner_command(
    tmp_path: Path, config_dir: Path, record: Path
) -> None:
    hub_config = load_hub_config(config_dir / "hub.toml")
    command = json.dumps(planner_command(record))
    (tmp_path / "models.toml").write_text(
        f'[models."{MODEL}"]\nadapter = "cli"\ncommand = ["x", "{{mcp_config}}"]\n'
        f"planner_command = {command}\n"
        '[models."fake-cli:nogod"]\nadapter = "cli"\ncommand = ["x", "{mcp_config}"]\n'
        '[models."fake-cli:missing"]\nadapter = "cli"\ncommand = ["x"]\n'
        'planner_command = ["aigod-no-such-cli-h17"]\n'
        '[models."fake-cli:priced"]\nadapter = "cli"\ncommand = ["x"]\n'
        'planner_command = ["x"]\ninput_usd_per_million = 1.0\n'
        '[models."fake-cli:profile"]\nadapter = "cli"\ncommand = ["x"]\n'
        f"planner_command = {command}\n"
        'env_set = { CLAUDE_CONFIG_DIR = "CHOOSE_PATH" }\n',
        encoding="utf-8",
    )
    client, model, reason = resolve_voice_llm(MODEL, tmp_path, hub_config, environ={})
    assert isinstance(client, CliPlannerClient) and model == MODEL and reason is None

    for model_id, expected in (
        ("fake-cli:nogod", "has no planner_command"),
        ("fake-cli:missing", "was not found"),
        ("fake-cli:priced", "zero prices"),
        ("fake-cli:profile", "CHOOSE_ placeholder"),
    ):
        client, model, reason = resolve_voice_llm(model_id, tmp_path, hub_config, environ={})
        assert client is None and model is None
        assert reason is not None and expected in reason
