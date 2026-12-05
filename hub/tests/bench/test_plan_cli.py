import shutil
import tomllib
from decimal import Decimal

import pytest
from conftest import ROOT, UNSEATED

from aigod.bench.config import ModelPair
from aigod.bench.plan import make_plan, rewrite_gods
from aigod.bench.runner import BenchRunner
from aigod.core.cli import main
from aigod.core.config import load_gods


@pytest.fixture(autouse=True)
def no_real_launch(monkeypatch):
    def refuse(*args, **kwargs):
        pytest.fail("the CLI must not reach the runner in this test")

    monkeypatch.setattr("aigod.core.commands.bench.BenchRunner", refuse)


def bench_run(files, *flags):
    path, directory = files
    return main(["bench", "run", str(path), "--config-dir", str(directory), *flags])


@pytest.mark.parametrize(
    ("old", "new", "missing_models", "message"),
    [
        ("mock:alpha", "mock:missing", False, "mock:missing"),
        ("mock:alpha", "mock:CHOOSE_MODEL", False, "mock:CHOOSE_MODEL"),
        ("mock:major", "bad-model-id", False, "invalid benchmark"),
        ("mock:alpha", "mock:alpha", True, "models.toml"),
        ("ignis =", "unknown =", False, "seat unknown"),
        ("ignis =", "lore =", False, "seat lore"),
    ],
)
def test_invalid_config_is_bad_args_before_launch(files, capsys, old, new, missing_models, message):
    path, directory = files
    path.write_text(path.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")
    if missing_models:
        (directory / "models.toml").unlink()
    assert bench_run(files, "--yes") == 1
    error = capsys.readouterr().err
    assert "BAD_ARGS" in error and message in error


@pytest.mark.parametrize("value", [None, "  "])
def test_missing_model_key_fails_before_launch(files, capsys, monkeypatch, value):
    if value is None:
        monkeypatch.delenv("OPENAI_API_KEY")
    else:
        monkeypatch.setenv("OPENAI_API_KEY", value)
    assert bench_run(files, "--yes") == 1
    assert "BAD_ARGS" in (error := capsys.readouterr().err)
    assert "OPENAI_API_KEY is unset" in error


def test_missing_model_adapter_fails_before_launch(files, capsys, monkeypatch):
    def missing_adapter(adapter):
        assert adapter == "openai"
        raise ImportError(adapter)

    monkeypatch.setattr("aigod.bench.config.import_module", missing_adapter)
    assert bench_run(files, "--yes") == 1
    assert "BAD_ARGS" in (error := capsys.readouterr().err)
    assert "install the llm extra to use the openai adapter" in error


def test_input_budget_preflight_checks_rotated_assignments(files, capsys):
    path, directory = files
    models = directory / "models.toml"
    models.write_text(
        models.read_text(encoding="utf-8").replace(
            '[models."mock:major"]\nmax_input_tokens = 100',
            '[models."mock:major"]\nmax_input_tokens = 300000',
        ),
        encoding="utf-8",
    )
    assert bench_run(files, "--yes") == 1
    assert "BAD_ARGS" in (error := capsys.readouterr().err)
    assert "ignis" in error and "mock:major" in error and "budget_usd" in error

    path.write_text(
        path.read_text(encoding="utf-8").replace("rotate = true", "rotate = false"),
        encoding="utf-8",
    )
    assert bench_run(files, "--dry-run") == 0


def test_shipped_benchmark_config_needs_only_model_selection(files, capsys, monkeypatch):
    path, directory = files
    monkeypatch.setenv("DEEPSEEK_API_KEY", "present-for-test")
    shutil.copyfile(ROOT / "config" / "gods.example.toml", directory / "gods.toml")
    models = directory / "models.toml"
    shutil.copyfile(ROOT / "config" / "models.example.toml", models)
    shutil.copyfile(ROOT / "config" / "bench.example.toml", path)

    assert bench_run(files, "--dry-run") == 1
    assert "BAD_ARGS" in (error := capsys.readouterr().err)
    assert "unknown or placeholder model" in error and "CHOOSE_MODEL" in error

    for file in (path, models):
        file.write_text(
            file.read_text(encoding="utf-8").replace("CHOOSE_MODEL", "benchmark-test-model"),
            encoding="utf-8",
        )
    assert bench_run(files, "--dry-run") == 0
    assert "4 runs of last_pantheon" in capsys.readouterr().out


def test_plan_rotates_pairs_and_keeps_unseated_bytes(configured):
    manifest, directory, _ = configured
    plan = manifest.plan
    alpha = ModelPair(routine="mock:alpha", major="mock:alpha")
    mixed = ModelPair(routine="mock:beta", major="mock:major")
    assert [run.n for run in plan.runs] == [1, 2, 3, 4]
    for offset in (0, 2):
        assert plan.runs[offset].seats == {"ignis": alpha, "nix": mixed}
        assert plan.runs[offset + 1].seats == {"ignis": mixed, "nix": alpha}
    assert plan.seated_budget_usd == Decimal("2.00")
    gods_path = directory / "gods.toml"
    plain = make_plan(
        manifest.model_copy(update={"rotate": False}), load_gods(gods_path).god, plan.balance
    )
    assert [run.seats for run in plain.runs] == [plan.runs[0].seats] * 2

    source = gods_path.read_bytes().decode()
    for run in plan.runs:
        rewritten = rewrite_gods(source, run.seats)
        assert UNSEATED.encode() in rewritten.encode()
        parsed = tomllib.loads(rewritten)
        assert parsed["god"][1] == tomllib.loads(source)["god"][1]
        for row in parsed["god"]:
            if pair := run.seats.get(row["id"]):
                runner = row["runner"]
                assert runner["enabled"] is True
                assert (runner["routine_model"], runner["major_model"]) == (
                    pair.routine,
                    pair.major,
                )
                assert runner["budget_usd"] == (0.2 if row["id"] == "ignis" else 0.3)


def test_dry_run_prints_plan_and_spend_without_launch(files, capsys):
    assert bench_run(files, "--dry-run", "--yes") == 0
    output = capsys.readouterr().out
    assert "4 runs of short" in output
    assert "1. ignis=mock:alpha, nix=mock:beta+mock:major" in output
    assert "2. ignis=mock:beta+mock:major, nix=mock:alpha" in output
    assert "Seeds (recorded only): [37, 91]" in output
    assert "Worst-case spend for seated gods: $2.00 USD" in output
    assert not (files[0].parent / "data").exists()


def test_cli_and_runner_require_yes(files, configured, capsys):
    assert bench_run(files) == 1
    assert "requires --yes" in capsys.readouterr().err
    runner = BenchRunner(*configured, launch=lambda *_: pytest.fail("launched without --yes"))
    from aigod.contracts.errors import HubError

    with pytest.raises(HubError, match="requires --yes"):
        runner.run()


def test_report_empty_directory_exits_one(tmp_path, capsys):
    assert main(["bench", "report", str(tmp_path)]) == 1
    assert "BAD_ARGS" in capsys.readouterr().err
