import json
import os
import signal
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import event, scoreboard, write_log

from aigod.bench import runner
from aigod.bench.report import write_report
from aigod.bench.runner import BenchRunner, RunRecord
from aigod.core.config import load_gods, load_hub_config
from aigod.core.episode import Episode

START = datetime(2026, 12, 5, tzinfo=UTC)


class FakeProcess:
    def __init__(self, mode, log=None):
        self.mode = mode
        self.log = log
        self.returncode = 2 if mode == "crash" else None
        self.signals = []
        self.waits = []
        self.killed = False

    def poll(self):
        return self.returncode

    def send_signal(self, sig):
        self.signals.append(sig)
        if self.mode not in {"hang", "finish-hang", "interrupted"}:
            self.returncode = 0

    def wait(self, timeout=None):
        self.waits.append(timeout)
        if self.log is not None:
            assert not self.log.closed
        if self.mode == "interrupted":
            raise KeyboardInterrupt
        if self.returncode is None:
            raise subprocess.TimeoutExpired("scenario", timeout)
        return self.returncode

    def kill(self):
        self.killed = True
        self.returncode = -1


class ScenarioLauncher:
    def __init__(self, modes):
        self.modes = iter(modes)
        self.processes = []
        self.now = 0
        self.sleeps = []
        self.scoreboard = None
        self.episodes = []
        self.configs = []
        self.assignments = []
        self.logs = []
        self.polls = 0

    def wall(self):
        return START + timedelta(seconds=self.now)

    def launch(self, cmd, cwd, env, log):
        assert cmd[1:6] == ["-m", "aigod.core.cli", "scenario", "run", "short"]
        assert cwd == Path.cwd()
        assert isinstance(env, dict)
        self.logs.append(log)
        log.write(b"hub output\n")
        config = Path(cmd[cmd.index("--config-dir") + 1])
        self.configs.append(config)
        hub = load_hub_config(config / "hub.toml")
        self.assignments.append(load_gods(config / "gods.toml").god)
        slug = cmd[cmd.index("--slug") + 1]
        mode = next(self.modes)
        if mode == "launch-error":
            raise OSError("fake launch failed")
        process = FakeProcess(mode, log)
        self.processes.append(process)
        if process.mode == "crash":
            return process
        episode = Episode.create(hub.hub.episodes_dir, slug, "short", now=self.wall())
        self.episodes.append(episode)
        self.scoreboard = episode.path / runner.SCOREBOARD
        self.scoreboard.parent.mkdir(exist_ok=True)
        self.polls = 0
        self.scoreboard.write_text(json.dumps(scoreboard(False)), encoding="utf-8")
        write_log(
            episode.path / "runner_usage.jsonl",
            [
                {"god_id": "ignis", "model": "mock:alpha", "usd_delta": "0.1"},
            ],
        )
        write_log(
            episode.path / "events.jsonl",
            [
                event(1, "age_changed", "ignis"),
                event(2, "objective_progress", "ignis"),
                event(3, "prophecy_declared", "ignis"),
                event(4, "prophecy_resolved", "ignis", outcome="fulfilled"),
                event(5, "runner_stopped", "nix", reason="god_budget"),
            ],
        )
        with (episode.path / "events.jsonl").open("ab") as stream:
            if process.mode == "corrupt-events":
                stream.write(b'{"corrupt":}\n')
                stream.write(json.dumps(event(6, "objective_progress", "nix")).encode() + b"\n")
            else:
                stream.write(b'{"torn":')
        return process

    def sleep(self, seconds):
        self.now += seconds
        self.sleeps.append(seconds)
        self.polls += 1
        if (
            self.processes[-1].mode in {"finish", "finish-hang", "corrupt-events"}
            and self.polls == 2
        ):
            self.scoreboard.write_text(json.dumps(scoreboard(True)), encoding="utf-8")


def new_runner(configured, modes):
    fake = ScenarioLauncher(modes)
    bench = BenchRunner(
        *configured,
        launch=fake.launch,
        clock=lambda: fake.now,
        sleep=fake.sleep,
        wall=fake.wall,
    )
    return bench, fake


def test_scoreboard_timeout_early_exit_and_resume(configured):
    bench, fake = new_runner(configured, ["crash", "finish", "hang", "timeout"])
    destination, records = bench.run(confirmed=True)
    assert [run.exit_reason for run in records] == ["exited", "finished", "killed", "timeout"]
    assert [run.finished for run in records] == [False, True, False, False]
    assert [proc.waits for proc in fake.processes] == [[], [30], [30, None], [30]]
    assert [proc.killed for proc in fake.processes] == [False, False, True, False]
    assert all(len(proc.signals) == 1 for proc in fake.processes[1:])
    assert fake.sleeps == [5] * 26
    assert len(set(fake.configs)) == 4 and not any(config.exists() for config in fake.configs)
    assert records[0].episode_id is None
    assert records[1].started_wall == START
    assert records[1].ended_wall == START + timedelta(seconds=10)
    assert records[2].ended_wall == START + timedelta(seconds=70)
    assert records[3].ended_wall == START + timedelta(seconds=130)
    assert destination.parent == Path(configured[2].hub.data_dir) / "bench"
    assert destination.name.startswith("test-bench-20261205T")

    manifest = json.loads((destination / "bench.json").read_bytes())
    assert manifest["seeds"] == [37, 91]
    assert len(manifest["plan"]["runs"]) == 4

    for record, assignments in zip(records, fake.assignments, strict=True):
        folder = destination / str(record.n)
        assert record == RunRecord.model_validate_json((folder / "run.json").read_bytes())
        assert set(json.loads((folder / "run.json").read_bytes())) == {
            "n",
            "seats",
            "episode_id",
            "slug",
            "started_wall",
            "ended_wall",
            "exit_reason",
            "finished",
        }
        active = {god.id: god.runner for god in assignments if god.runner is not None}
        assert set(active) == {"ignis", "nix"}
        for seat, pair in record.seats.items():
            assert active[seat].enabled
            assert active[seat].routine_model == pair.routine
            assert active[seat].major_model == pair.major

    episode = fake.episodes[0]
    folder = destination / "2"
    assert records[1].episode_id == episode.record.episode_id
    for name in ("scoreboard.json", "decisions.jsonl", "mana.jsonl", "runner_usage.jsonl"):
        source = episode.path / ("exports" if name == "scoreboard.json" else "") / name
        assert (folder / name).read_bytes() == source.read_bytes()
    with (folder / "events.jsonl").open(encoding="utf-8") as stream:
        events = [json.loads(line) for line in stream]
    assert [row["type"] for row in events] == [
        "objective_progress",
        "prophecy_declared",
        "prophecy_resolved",
        "runner_stopped",
    ]
    assert events[0]["text"] == "line\u2028separator"

    assert bench.run(confirmed=True, resume=destination) == (destination, records)
    assert len(fake.processes) == 4
    (destination / "4" / "run.json").unlink()
    resumed, resumed_fake = new_runner(configured, ["finish"])
    _, resumed_records = resumed.run(confirmed=True, resume=destination)
    assert resumed_records[:3] == records[:3]
    assert resumed_records[3].exit_reason == "finished"
    assert resumed_records[3].slug != records[3].slug
    assert len(resumed_fake.processes) == 1


def test_second_interrupt_forces_stop_and_propagates():
    process = FakeProcess("interrupted")
    with pytest.raises(KeyboardInterrupt):
        runner.stop_process(process)
    assert process.killed


def test_interrupt_sending_signal_forces_stop_and_propagates(monkeypatch):
    process = FakeProcess("hang")

    def interrupt(_sig):
        raise KeyboardInterrupt

    monkeypatch.setattr(process, "send_signal", interrupt)
    with pytest.raises(KeyboardInterrupt):
        runner.stop_process(process)
    assert process.killed


def test_interrupted_run_is_recorded_and_skipped_on_resume(configured, monkeypatch):
    bench, fake = new_runner(configured, ["hang"])

    def interrupt_on_second_poll(seconds):
        fake.sleep(seconds)
        if fake.polls == 2:
            raise KeyboardInterrupt

    monkeypatch.setattr(bench, "sleep", interrupt_on_second_poll)
    with pytest.raises(KeyboardInterrupt):
        bench.run(confirmed=True)

    assert fake.processes[0].killed
    assert fake.logs[0].closed
    (destination,) = (Path(configured[2].hub.data_dir) / "bench").iterdir()
    marker = destination / "1" / "run.json"
    record = RunRecord.model_validate_json(marker.read_bytes())
    assert record.exit_reason == "killed"
    assert not record.finished
    assert record.ended_wall == START + timedelta(seconds=10)

    resumed, resumed_fake = new_runner(configured, ["finish", "crash", "crash"])
    _, records = resumed.run(confirmed=True, resume=destination)
    assert records[0] == record
    assert [Path(log.name).parent.name for log in resumed_fake.logs] == ["2", "3", "4"]


@pytest.mark.parametrize("phase", ["launch", "record-build", "record-replace"])
def test_resume_skips_provisional_record_after_launch_interrupt(
    configured, monkeypatch, caplog, phase
):
    bench, fake = new_runner(configured, ["crash"])
    with monkeypatch.context() as patch:
        if phase == "launch":

            def interrupt_launch(*args):
                fake.launch(*args)
                raise KeyboardInterrupt

            patch.setattr(bench, "launch", interrupt_launch)
        elif phase == "record-build":

            def interrupt_wall():
                if fake.processes:
                    raise KeyboardInterrupt
                return fake.wall()

            patch.setattr(bench, "wall", interrupt_wall)
        else:
            replace = Path.replace

            def interrupt_replace(source, target):
                if target.name == "run.json" and fake.processes:
                    raise KeyboardInterrupt
                return replace(source, target)

            patch.setattr(Path, "replace", interrupt_replace)
        with pytest.raises(KeyboardInterrupt):
            bench.run(confirmed=True)

    (destination,) = (Path(configured[2].hub.data_dir) / "bench").iterdir()
    marker = destination / "1" / "run.json"
    provisional = json.loads(marker.read_bytes())
    assert provisional["state"] == "launched"
    assert datetime.fromisoformat(provisional["started_wall"]) == START
    assert provisional["seats"] == configured[0].plan.runs[0].model_dump(mode="json")["seats"]

    resumed, resumed_fake = new_runner(configured, ["finish", "crash", "crash"])
    _, records = resumed.run(confirmed=True, resume=destination)
    assert records[0].exit_reason == "launched"
    assert [Path(log.name).parent.name for log in resumed_fake.logs] == ["2", "3", "4"]
    assert json.loads(marker.read_bytes()) == provisional
    assert "unknown result" in caplog.text
    assert write_report(destination)["excluded_runs"][0]["exit_reason"] == "launched"


def test_launch_error_closes_log_records_exit_and_continues(configured):
    bench, fake = new_runner(configured, ["launch-error", "finish", "crash", "crash"])
    destination, records = bench.run(confirmed=True)
    assert fake.logs[0].closed
    marker = destination / "1" / "run.json"
    assert RunRecord.model_validate_json(marker.read_bytes()) == records[0]
    assert records[0].exit_reason == "exited"
    assert records[0].episode_id is None
    assert records[1].exit_reason == "finished"
    assert len(records) == 4


def test_finished_score_counts_when_hub_needs_forced_stop(configured):
    bench, fake = new_runner(configured, ["finish-hang", "crash", "crash", "crash"])
    destination, records = bench.run(confirmed=True)
    assert fake.processes[0].killed
    assert records[0].exit_reason == "finished"
    summary = write_report(destination)
    assert summary["models"]["mock:alpha"]["points"]["n"] == 1


def test_corrupt_events_keep_run_record_and_continue(configured, caplog):
    bench, fake = new_runner(configured, ["corrupt-events", "finish", "crash", "crash"])
    destination, records = bench.run(confirmed=True)
    folder = destination / "1"
    assert RunRecord.model_validate_json((folder / "run.json").read_bytes()) == records[0]
    assert records[0].exit_reason == records[1].exit_reason == "finished"
    rows = (folder / "events.jsonl").read_text(encoding="utf-8").split("\n")
    assert [json.loads(row)["seq"] for row in rows if row] == [2, 3, 4, 5]
    assert any(
        record.name == runner.__name__ and "events.jsonl" in record.message
        for record in caplog.records
    )
    assert bench.run(confirmed=True, resume=destination) == (destination, records)
    assert len(fake.processes) == 4


def test_copy_error_still_records_run(configured, monkeypatch):
    bench, _ = new_runner(configured, ["finish"])

    def fail_copy(episode, folder):
        raise OSError("artifact copy failed")

    monkeypatch.setattr(runner, "_copy_outputs", fail_copy)
    with pytest.raises(OSError, match="artifact copy failed"):
        bench.run(confirmed=True)
    (destination,) = (Path(configured[2].hub.data_dir) / "bench").iterdir()
    marker = destination / "1" / "run.json"
    assert RunRecord.model_validate_json(marker.read_bytes()).exit_reason == "finished"


def test_temp_directory_ignores_cleanup_errors(configured, monkeypatch):
    original = runner.TemporaryDirectory
    options = []

    def temp_directory(**kwargs):
        options.append(kwargs)
        return original(**kwargs)

    monkeypatch.setattr(runner, "TemporaryDirectory", temp_directory)
    bench, _ = new_runner(configured, ["finish", "crash", "crash", "crash"])
    bench.run(confirmed=True)
    assert len(options) == 4
    assert all(option.get("ignore_cleanup_errors") is True for option in options)


def test_each_run_closes_its_hub_log(configured):
    bench, fake = new_runner(configured, ["finish", "crash", "hang", "timeout"])
    destination, _ = bench.run(confirmed=True)
    assert len(fake.logs) == 4
    for n, log in enumerate(fake.logs, 1):
        path = destination / str(n) / "hub.log"
        assert Path(log.name) == path
        assert log.closed
        assert path.read_bytes() == b"hub output\n"


@pytest.mark.parametrize(
    ("os_name", "sig", "flags"),
    [
        ("nt", 1, 512),
        ("posix", signal.SIGINT, 0),
    ],
)
def test_process_group_and_graceful_signal_per_os(monkeypatch, os_name, sig, flags, tmp_path):
    captured = {}
    process = FakeProcess("finish")

    def popen(cmd, **kwargs):
        captured.update(kwargs)
        return process

    monkeypatch.setattr(runner, "os", SimpleNamespace(name=os_name))
    monkeypatch.setattr(signal, "CTRL_BREAK_EVENT", 1, raising=False)
    monkeypatch.setattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 512, raising=False)
    monkeypatch.setattr(subprocess, "Popen", popen)
    with (tmp_path / "hub.log").open("wb") as log:
        assert runner.launch_process(["example"], tmp_path, os.environ.copy(), log) is process
        assert captured["stdout"] is captured["stderr"] is log
        assert log.fileno() >= 0
    assert captured["creationflags"] == flags
    assert not runner.stop_process(process)
    assert process.signals == [sig]
    assert process.waits == [30]


@pytest.mark.parametrize(
    ("modes", "exit_code"),
    [
        (["crash", "crash", "crash", "crash"], 1),
        (["crash", "finish", "crash", "crash"], 0),
    ],
)
def test_cli_status_and_resume_with_fake_launcher(files, monkeypatch, modes, exit_code):
    from aigod.core.cli import main

    bench_file, config_dir = files
    fake = ScenarioLauncher(modes)

    def injected_runner(*args):
        return BenchRunner(
            *args, launch=fake.launch, clock=lambda: fake.now, sleep=fake.sleep, wall=fake.wall
        )

    monkeypatch.setattr("aigod.core.commands.bench.BenchRunner", injected_runner)
    cmd = ["bench", "run", str(bench_file), "--config-dir", str(config_dir), "--yes"]
    assert main(cmd) == exit_code
    (output,) = (config_dir.parent / "data" / "bench").iterdir()
    assert main([*cmd, "--resume", str(output)]) == exit_code
    assert len(fake.processes) == 4
