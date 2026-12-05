"""Run one scenario subprocess at a time and collect its episode artifacts."""

from __future__ import annotations

import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import time
import tomllib
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from typing import BinaryIO, ClassVar, Literal, Protocol
from uuid import uuid4

from pydantic import TypeAdapter

from aigod.bench.config import BenchConfig
from aigod.bench.plan import BenchPlan, RunPlan, rewrite_gods, toml_fields
from aigod.contracts.config import HubConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Event
from aigod.core.episode import JsonlReader

logger = logging.getLogger(__name__)

POLL_S = 5
STOP_S = 30
SCOREBOARD = Path("exports") / "scoreboard.json"
LOG_FILES = ("decisions.jsonl", "mana.jsonl", "runner_usage.jsonl")
ExitReason = Literal["finished", "timeout", "exited", "killed"]


class Process(Protocol):
    def poll(self) -> int | None: ...
    def send_signal(self, sig: int) -> None: ...
    def wait(self, timeout: float | None = None) -> int: ...
    def kill(self) -> None: ...


Launch = Callable[[list[str], Path, dict[str, str], BinaryIO], Process]


class Manifest(BenchConfig):
    plan: BenchPlan


class RunRecord(RunPlan):
    episode_id: str | None
    slug: str
    started_wall: datetime
    ended_wall: datetime
    exit_reason: ExitReason
    finished: bool


class LaunchedRun(RunPlan):
    state: Literal["launched"] = "launched"
    slug: str
    started_wall: datetime
    exit_reason: ClassVar[Literal["launched"]] = "launched"


type RecordedRun = RunRecord | LaunchedRun
RECORDED_RUN = TypeAdapter(RecordedRun)


def launch_process(cmd: list[str], cwd: Path, env: dict[str, str], log: BinaryIO) -> Process:
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    return subprocess.Popen(cmd, cwd=cwd, env=env, creationflags=flags, stdout=log, stderr=log)


def stop_process(process: Process) -> bool:
    """Return true if the child needed a forced stop."""
    try:
        if process.poll() is not None:
            return False
        try:
            process.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGINT)
        except OSError:
            # The process may have exited between poll and signal.
            pass
        process.wait(timeout=STOP_S)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
        return True
    except BaseException:
        process.kill()
        raise
    return False


def write_json(path: Path, text: str) -> None:
    """Publish a complete JSON file so an interrupted write can be retried."""
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
    try:
        temp.write_text(text + "\n", encoding="utf-8")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


class BenchRunner:
    def __init__(
        self,
        manifest: Manifest,
        config_dir: Path,
        hub: HubConfig,
        *,
        launch: Launch = launch_process,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        wall: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.manifest = manifest
        self.config_dir = config_dir
        self.hub = hub
        self.launch = launch
        self.clock = clock
        self.sleep = sleep
        self.wall = wall

    def run(
        self, *, confirmed: bool = False, resume: Path | None = None
    ) -> tuple[Path, list[RecordedRun]]:
        if not confirmed:
            raise HubError(HubErrorCode.BAD_ARGS, "bench run requires --yes")

        gods = (self.config_dir / "gods.toml").read_bytes().decode("utf-8")
        # Validate the configured TOML layout before creating any run.
        rewrite_gods(gods, self.manifest.plan.runs[0].seats)
        directory = self._directory(resume)
        results = []
        for run in self.manifest.plan.runs:
            folder = directory / str(run.n)
            marker = folder / "run.json"
            if resume is not None and marker.is_file():
                record = RECORDED_RUN.validate_json(marker.read_bytes())
                if record.n != run.n or record.seats != run.seats:
                    raise HubError(HubErrorCode.BAD_ARGS, f"resume record differs for run {run.n}")
                if isinstance(record, LaunchedRun):
                    logger.warning("Skipping benchmark run %s: launched with unknown result", run.n)
            else:
                folder.mkdir(exist_ok=True)
                record = self._run_one(run, folder, rewrite_gods(gods, run.seats))
            results.append(record)
        return directory, results

    def _directory(self, resume: Path | None) -> Path:
        if resume is not None:
            existing = Manifest.model_validate_json((resume / "bench.json").read_bytes())
            if existing.model_dump_json() != self.manifest.model_dump_json():
                raise HubError(
                    HubErrorCode.BAD_ARGS, "resume directory has a different benchmark plan"
                )
            return resume
        stamp = self.wall().strftime("%Y%m%dT%H%M%S%fZ")
        directory = Path(self.hub.hub.data_dir) / "bench" / f"{self.manifest.bench_id}-{stamp}"
        directory.mkdir(parents=True)
        write_json(directory / "bench.json", self.manifest.model_dump_json(indent=2))
        return directory

    def _run_one(self, run: RunPlan, folder: Path, gods: str) -> RunRecord:
        slug = f"bench-{run.n}-{uuid4().hex}"
        episodes = Path(self.hub.hub.episodes_dir)
        with TemporaryDirectory(prefix="aigod-bench-", ignore_cleanup_errors=True) as temp:
            config = Path(temp) / "config"
            shutil.copytree(self.config_dir, config)
            (config / "gods.toml").write_bytes(gods.encode("utf-8"))
            self._rebase_hub(config)
            # The installed CLI module provides __main__ for the aigod command.
            cmd = [
                sys.executable,
                "-m",
                "aigod.core.cli",
                "scenario",
                "run",
                self.manifest.scenario,
                "--config-dir",
                str(config),
                "--slug",
                slug,
            ]
            started = self.wall()
            deadline = self.clock() + self.manifest.max_wall_s
            reason: ExitReason = "exited"
            with (folder / "hub.log").open("wb") as log:
                marker = folder / "run.json"
                launched = LaunchedRun(n=run.n, seats=run.seats, slug=slug, started_wall=started)
                write_json(marker, launched.model_dump_json(indent=2))
                try:
                    process = self.launch(cmd, Path.cwd(), dict(os.environ), log)
                except OSError:
                    process = None
                try:
                    if process is not None:
                        try:
                            try:
                                reason = self._poll(process, episodes, slug, deadline)
                            finally:
                                if stop_process(process) and reason != "finished":
                                    reason = "killed"
                        except BaseException:
                            reason = "killed"
                            raise
                finally:
                    ended = self.wall()
                    episode = _episode(episodes, slug)
                    record = RunRecord(
                        n=run.n,
                        seats=run.seats,
                        episode_id=episode.name if episode else None,
                        slug=slug,
                        started_wall=started,
                        ended_wall=ended,
                        exit_reason=reason,
                        finished=_finished(episode),
                    )
                    try:
                        _copy_outputs(episode, folder)
                    finally:
                        write_json(marker, record.model_dump_json(indent=2))
        return record

    def _rebase_hub(self, config: Path) -> None:
        # The hub resolves relative data paths against the config directory's parent.
        file = config / "hub.toml"
        raw = tomllib.loads(file.read_text(encoding="utf-8-sig"))
        raw["hub"].update(episodes_dir=self.hub.hub.episodes_dir, data_dir=self.hub.hub.data_dir)
        raw["game"]["stats_db"] = self.hub.game.stats_db
        file.write_text(toml_fields(raw), encoding="utf-8")

    def _poll(self, process: Process, episodes: Path, slug: str, deadline: float) -> ExitReason:
        while True:
            if _finished(_episode(episodes, slug)):
                return "finished"
            if process.poll() is not None:
                return "exited"
            remaining = deadline - self.clock()
            if remaining <= 0:
                return "timeout"
            self.sleep(min(POLL_S, remaining))


def _episode(root: Path, slug: str) -> Path | None:
    # Episode.create prefixes the command's slug with the episode start time.
    return next((path for path in root.glob(f"*-{slug}") if path.is_dir()), None)


def _finished(episode: Path | None) -> bool:
    if episode is None:
        return False
    try:
        board = json.loads((episode / SCOREBOARD).read_bytes())
    except (OSError, ValueError):
        return False
    return isinstance(board, dict) and board.get("finished") is True


def _copy_outputs(episode: Path | None, folder: Path) -> None:
    for name in (SCOREBOARD, *map(Path, LOG_FILES)):
        target = folder / name.name
        if episode is not None and (episode / name).is_file():
            shutil.copyfile(episode / name, target)
        else:
            target.unlink(missing_ok=True)

    with (folder / "events.jsonl").open("w", encoding="utf-8", newline="\n") as stream:
        if episode is not None and (episode / "events.jsonl").is_file():
            try:
                for event in JsonlReader(episode / "events.jsonl", Event):
                    if event.type.startswith("prophecy_") or event.type in {
                        "objective_progress",
                        "runner_stopped",
                    }:
                        stream.write(event.model_dump_json() + "\n")
            except (ValueError, HubError):
                logger.warning("Could not finish reading events.jsonl for %s", episode.name)
