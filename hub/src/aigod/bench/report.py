"""Read copied artifacts and aggregate one observation per seat and run."""

from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from statistics import mean, pstdev

from pydantic import Field

from aigod.bench.charts import render_html
from aigod.bench.runner import RECORDED_RUN, Manifest, RecordedRun, write_json
from aigod.contracts.common import ContractModel, GodId
from aigod.contracts.config import BalanceConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Event
from aigod.contracts.logs import ActionRecord, Via
from aigod.core.episode import JsonlReader
from aigod.mana.pricing import POWER_PRICE_KEY, tier_of

_POWER_TOOLS = {"cast", "cast_area", "cast_path"}


class Usage(ContractModel):
    god_id: GodId
    model: str
    usd_delta: Decimal = Field(allow_inf_nan=False)


class Score(ContractModel):
    god_id: GodId
    points: int
    rank: int
    objectives: list[dict]


class Scoreboard(ContractModel):
    scenario_id: str
    title: str
    start_year: int
    end_year: int | None
    finished: bool
    gods: list[Score]


@dataclass
class SeatStats:
    points: list[int] = field(default_factory=list)
    rank: list[int] = field(default_factory=list)
    usd: Decimal = Decimal(0)
    tool_calls: int = 0
    errors: Counter[str] = field(default_factory=Counter)
    tiers: Counter[str] = field(default_factory=Counter)
    fulfilled: int = 0
    resolved: int = 0
    runner_stopped: Counter[str] = field(default_factory=Counter)

    def add(self, other: "SeatStats") -> None:
        self.points.extend(other.points)
        self.rank.extend(other.rank)
        self.usd += other.usd
        self.tool_calls += other.tool_calls
        self.errors.update(other.errors)
        self.tiers.update(other.tiers)
        self.fulfilled += other.fulfilled
        self.resolved += other.resolved
        self.runner_stopped.update(other.runner_stopped)

    def summary(self) -> dict:
        return {
            "points": spread(self.points),
            "rank": spread(self.rank),
            "usd": format(self.usd, "f"),
            "tool_calls": self.tool_calls,
            "errors": sum(self.errors.values()),
            "errors_by_code": dict(self.errors),
            "actions_by_tier": dict(self.tiers),
            "prophecy": {
                "n": self.resolved,
                "fulfilled": self.fulfilled,
                "hit_rate": self.fulfilled / self.resolved if self.resolved else None,
            },
            "runner_stopped": dict(self.runner_stopped),
        }


def spread(samples: list[int]) -> dict:
    if not samples:
        return {"n": 0, "mean": None, "min": None, "max": None, "stddev": None}
    return {
        "n": len(samples),
        "mean": mean(samples),
        "min": min(samples),
        "max": max(samples),
        "stddev": pstdev(samples),
    }


def aggregate(runs: list[tuple[RecordedRun, dict[str, SeatStats]]]) -> dict:
    models: dict[str, SeatStats] = {}
    by_seat: dict[str, dict[str, SeatStats]] = {}
    excluded = []
    for run, stats in runs:
        if run.exit_reason != "finished":
            excluded.append({"n": run.n, "slug": run.slug, "exit_reason": run.exit_reason})
        for god, pair in run.seats.items():
            seat = stats[god]
            models.setdefault(pair.label, SeatStats()).add(seat)
            by_seat.setdefault(pair.label, {}).setdefault(god, SeatStats()).add(seat)
    return {
        "runs": len(runs),
        "excluded_runs": excluded,
        "models": {label: entry.summary() for label, entry in models.items()},
        "by_seat": {
            label: {god: entry.summary() for god, entry in seats.items()}
            for label, seats in by_seat.items()
        },
    }


def _records[M: ContractModel](path: Path, model: type[M]):
    if path.is_file():
        yield from JsonlReader(path, model)


def read_run(folder: Path, run: RecordedRun, balance: BalanceConfig) -> dict[str, SeatStats]:
    stats = {god: SeatStats() for god in run.seats}
    if run.exit_reason == "finished":
        board = Scoreboard.model_validate_json((folder / "scoreboard.json").read_bytes())
        for row in board.gods:
            if row.god_id in stats:
                stats[row.god_id].points.append(row.points)
                stats[row.god_id].rank.append(row.rank)
    for usage in _records(folder / "runner_usage.jsonl", Usage):
        if usage.god_id in stats:
            stats[usage.god_id].usd += usage.usd_delta
    for row in _records(folder / "decisions.jsonl", ActionRecord):
        seat = stats.get(row.god_id)
        if seat is None or row.via != Via.runner:
            continue
        seat.tool_calls += 1
        if not row.ok:
            seat.errors[row.error_code or "unknown"] += 1
        if row.tool in _POWER_TOOLS:
            tier = tier_of(row.tool, POWER_PRICE_KEY, row.args, balance).value
        else:
            tier = balance.tool_tiers.get(row.tool, "other")
        seat.tiers[tier] += 1
    for event in _records(folder / "events.jsonl", Event):
        seat = stats.get(event.params.get("god_id"))
        if seat is None:
            continue
        if event.type == "prophecy_resolved":
            seat.resolved += 1
            seat.fulfilled += event.params["outcome"] == "fulfilled"
        elif event.type == "runner_stopped":
            seat.runner_stopped[event.params["reason"]] += 1
    return stats


def write_report(directory: Path) -> dict:
    import json

    try:
        manifest = Manifest.model_validate_json((directory / "bench.json").read_bytes())
        runs = []
        for planned in manifest.plan.runs:
            folder = directory / str(planned.n)
            marker = folder / "run.json"
            if marker.is_file():
                run = RECORDED_RUN.validate_json(marker.read_bytes())
                if run.n != planned.n or run.seats != planned.seats:
                    raise ValueError(f"run {planned.n} does not match bench.json")
                runs.append((run, read_run(folder, run, manifest.plan.balance)))
    except (OSError, TypeError, ValueError, KeyError) as exc:
        raise HubError(HubErrorCode.BAD_ARGS, f"invalid benchmark directory: {exc}") from exc
    if not runs:
        raise HubError(HubErrorCode.BAD_ARGS, "benchmark directory has no recorded runs")

    summary = aggregate(runs)
    write_json(directory / "summary.json", json.dumps(summary, indent=2, ensure_ascii=False))
    (directory / "report.html").write_text(
        render_html(manifest.bench_id, summary), encoding="utf-8"
    )
    return summary
