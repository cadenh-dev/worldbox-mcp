import json
import re
from pathlib import Path
from xml.etree import ElementTree

from conftest import action, event, scoreboard, write_log
from test_runner import START

from aigod.bench.config import ModelPair
from aigod.bench.runner import RunRecord
from aigod.core.cli import main

GOLDEN = Path(__file__).parent / "golden_summary.json"


def test_report_golden_rotation_exclusions_and_svg(configured, tmp_path):
    manifest, _, _ = configured
    alpha = ModelPair(routine="mock:<alpha&>", major="mock:<alpha&>")
    beta = ModelPair(routine="mock:beta", major="mock:major")
    manifest.seats = {"ignis": alpha.routine, "nix": beta}
    root = tmp_path / "report"
    root.mkdir()
    for plan, points in zip(
        manifest.plan.runs, [(10, 20), (30, 5), (999, 999), (40, 50)], strict=True
    ):
        plan.seats = {"ignis": alpha, "nix": beta} if plan.n % 2 else {"ignis": beta, "nix": alpha}
        folder = root / str(plan.n)
        folder.mkdir()
        finished = plan.n != 3
        record = RunRecord(
            **plan.model_dump(),
            slug=f"bench-{plan.n}",
            episode_id=f"20261205-000000-bench-{plan.n}",
            started_wall=START,
            ended_wall=START,
            finished=finished,
            exit_reason="finished" if finished else "timeout",
        )
        (folder / "run.json").write_text(record.model_dump_json(), encoding="utf-8")
        (folder / "scoreboard.json").write_text(
            json.dumps(scoreboard(finished, *points)), encoding="utf-8"
        )
        write_log(
            folder / "decisions.jsonl",
            [
                action(1, "ignis", "cast", power_id="meteorite_small"),
                action(2, "ignis", "mystery", error="BAD_ARGS"),
                action(3, "ignis", "paint", via="dashboard"),
                action(4, "nix", "spawn"),
                action(5, "nix", "cast_area", power_id="unmatched"),
            ],
        )
        write_log(
            folder / "events.jsonl",
            [
                event(1, "prophecy_declared", "ignis"),
                event(2, "prophecy_resolved", "ignis", outcome="fulfilled"),
                event(3, "prophecy_resolved", "nix", outcome="failed"),
                *(
                    [event(4, "runner_stopped", "nix", reason="episode_budget")]
                    if not finished
                    else []
                ),
            ],
        )
        write_log(
            folder / "runner_usage.jsonl",
            [
                {"god_id": god, "model": "mock:individual-model", "usd_delta": delta}
                for god, delta in [
                    ("ignis", "0.30"),
                    ("ignis", "-0.10"),
                    ("nix", "0.10"),
                    ("nix", "0.01"),
                    ("unseated", "99.00"),
                ]
            ],
        )
    (root / "bench.json").write_text(manifest.model_dump_json(), encoding="utf-8")
    assert main(["bench", "report", str(root)]) == 0
    summary = json.loads((root / "summary.json").read_bytes())
    assert summary == json.loads(GOLDEN.read_bytes())
    html = (root / "report.html").read_text(encoding="utf-8")
    assert "mock:<alpha&>" not in html
    assert "mock:&lt;alpha&amp;&gt;" in html
    charts = re.findall(r"<svg .*?</svg>", html)
    assert len(charts) == 12
    for svg in charts:
        tree = ElementTree.fromstring(svg)
        assert tree.tag == "{http://www.w3.org/2000/svg}svg"
        assert svg + "<table" in html
    assert "<script" not in html and "src=" not in html
