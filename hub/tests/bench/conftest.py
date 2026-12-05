"""Fixtures for benchmark tests without a game or provider."""

import json
import shutil
from pathlib import Path

import pytest

from aigod.bench.config import load_bench, validate_config
from aigod.bench.plan import make_plan
from aigod.bench.runner import Manifest
from aigod.core.config import load_balance, load_hub_config

ROOT = Path(__file__).resolve().parents[3]
BENCH = """\
bench_id = "test-bench"
scenario = "short"
repeats = 2
rotate = true
max_wall_s = 60
seeds = [37, 91]

[seats]
ignis = "mock:alpha"
nix = { routine = "mock:beta", major = "mock:major" }
"""
MODELS = """
[models."%s"]
max_input_tokens = 100
input_usd_per_million = 1
output_usd_per_million = 1
api_key_env = "OPENAI_API_KEY"
"""
IGNIS = """\
[[god]]
id = "ignis"
role = "god"
token_env = "AIGOD_TOKEN_IGNIS"
persona = 'guard'
runner={enabled=false,routine_model='m:old',major_model='m:old',budget_usd=0.2,think_every_s=5}
"""
NIX = """\
[[ "god" ]]
id = "nix"
role = "god"
token_env = "AIGOD_TOKEN_NIX"
persona = 'guard'

[god.runner]
enabled = false
routine_model = "mock:previous"
major_model = "mock:previous"
budget_usd = 0.3
think_every_s = 15
"""
UNSEATED = """\
  [[god]] # preserve me
id = 'lore'
role = "narrator"
token_env = 'AIGOD_TOKEN_LORE'
persona = '''
a string with a header-shaped line
[[god]]
and a Unicode separator:
'''
# preserve this too

""".replace("separator:", "separator:\u2028").replace("\n", "\r\n")
SCENARIO = """\
id = "short"
title = "Short scenario"
max_years = 4
speed = "x1"
gods = ["ignis", "nix"]

world = { mode = "generate", template = "default", size = "small", seed = 37 }

[[objectives]]
id = "survive"
god = "*"
points = 10
check = "at_end"
predicate = { exists = { meta = "kingdom", id = "$patron" } }
"""


@pytest.fixture
def files(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "present-for-test")
    monkeypatch.setattr("aigod.bench.config.import_module", lambda _adapter: None)
    directory = tmp_path / "config"
    directory.mkdir()
    (directory / "gods.toml").write_bytes((IGNIS + UNSEATED + NIX).encode())
    (directory / "models.toml").write_text(
        "".join(
            MODELS % model
            for model in ("mock:alpha", "mock:beta", "mock:major", "mock:CHOOSE_MODEL")
        ),
        encoding="utf-8",
    )
    (directory / "hub.toml").write_text(
        (ROOT / "config" / "hub.toml").read_text(encoding="utf-8")
        + "\n[runner]\nepisode_budget_usd = 1\n",
        encoding="utf-8",
    )
    shutil.copyfile(ROOT / "config" / "balance.toml", directory / "balance.toml")
    (directory / "scenarios").mkdir()
    (directory / "scenarios" / "short.toml").write_text(SCENARIO, encoding="utf-8")
    bench_file = tmp_path / "bench.toml"
    bench_file.write_text(BENCH, encoding="utf-8")
    return bench_file, directory


@pytest.fixture
def configured(files):
    bench_file, directory = files
    hub = load_hub_config(directory / "hub.toml")
    bench = load_bench(bench_file)
    gods = validate_config(bench, directory, hub)
    balance = load_balance(directory / "balance.toml")
    manifest = Manifest(**bench.model_dump(), plan=make_plan(bench, gods, balance))
    return manifest, directory, hub


def write_log(path, rows):
    with path.open("w", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")


def event(seq, event_type, god, **params):
    return {
        "seq": seq,
        "type": event_type,
        "source": "rules",
        "year": 4,
        "game_time": 2,
        "wall_time": "2026-12-05T00:00:00Z",
        "text": "line\u2028separator",
        "params": {"god_id": god, **params},
        "caused_by": god,
        "attribution": "direct",
        "importance": 10,
    }


def action(seq, god, tool, *, error=None, via="runner", **args):
    return {
        "seq": seq,
        "god_id": god,
        "role": "god",
        "tool": tool,
        "args": args,
        "ok": error is None,
        "error_code": error,
        "cost": 0,
        "mana_after": 0,
        "wall_time": "2026-12-05T00:00:00Z",
        "latency_ms": 5,
        "via": via,
        "model": "mock:individual-model",
    }


def scoreboard(finished, ignis=10, nix=20):
    order = sorted([("ignis", ignis), ("nix", nix)], key=lambda row: -row[1])
    return {
        "scenario_id": "short",
        "title": "Short scenario",
        "start_year": 1,
        "end_year": 4 if finished else None,
        "finished": finished,
        "gods": [
            {"god_id": god, "points": points, "rank": rank, "objectives": []}
            for rank, (god, points) in enumerate(order, 1)
        ],
    }
