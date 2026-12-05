"""Run repeatable scenario benchmarks and render their reports."""

import argparse
from decimal import Decimal
from pathlib import Path

from aigod.bench.config import load_bench, validate_config
from aigod.bench.plan import make_plan
from aigod.bench.report import write_report
from aigod.bench.runner import BenchRunner, Manifest
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.commands._support import add_config_argument, fail, load_config_and_dir
from aigod.core.config import load_balance
from aigod.prompts.render import default_balance_config
from aigod.rules.scenarios.load import find_scenario


def _run(args: argparse.Namespace) -> int:
    try:
        bench = load_bench(args.bench_file)
        config_dir, hub = load_config_and_dir(args)
        gods = validate_config(bench, config_dir, hub)
        scenario = find_scenario(config_dir, bench.scenario)
        if missing := bench.seats.keys() - set(scenario.gods):
            raise HubError(
                HubErrorCode.BAD_ARGS, f"seats outside the scenario: {', '.join(sorted(missing))}"
            )
        balance_file = config_dir / "balance.toml"
        balance = load_balance(balance_file) if balance_file.is_file() else default_balance_config()
        plan = make_plan(bench, gods, balance)
        manifest = Manifest(**bench.model_dump(), plan=plan)
        print(f"{bench.bench_id}: {len(plan.runs)} runs of {bench.scenario}")
        for run in plan.runs:
            seats = ", ".join(f"{god}={pair.label}" for god, pair in run.seats.items())
            print(f"  {run.n}. {seats}")
        if bench.seeds:
            print(f"Seeds (recorded only): {bench.seeds}")
        print(f"Worst-case spend for seated gods: ${_usd(plan.seated_budget_usd)} USD", flush=True)
        if hub.runner and any(
            god.runner and god.runner.enabled and god.id not in bench.seats for god in gods
        ):
            cap = Decimal(str(hub.runner.episode_budget_usd)) * len(plan.runs)
            print(f"Episode caps including unseated runners: ${_usd(cap)} USD", flush=True)
        if args.dry_run:
            return 0
        if not args.yes:
            raise HubError(HubErrorCode.BAD_ARGS, "bench run requires --yes")
        if hub.runner is None or hub.runner.episode_budget_usd <= 0:
            raise HubError(HubErrorCode.BAD_ARGS, "set a positive episode_budget_usd in hub.toml")
        directory, records = BenchRunner(manifest, config_dir, hub).run(
            confirmed=args.yes, resume=args.resume
        )
    except HubError as exc:
        return fail(exc)
    except (OSError, ValueError) as exc:
        return fail(HubError(HubErrorCode.BAD_ARGS, str(exc)))

    finished = sum(record.exit_reason == "finished" for record in records)
    print(f"{finished}/{len(records)} runs finished. Results: {directory}")
    return 0 if finished else 1


def _usd(amount: Decimal) -> str:
    whole, _, cents = format(amount, "f").partition(".")
    return f"{whole}.{cents.ljust(2, '0')}"


def _report(args: argparse.Namespace) -> int:
    try:
        write_report(args.run_dir)
    except HubError as exc:
        return fail(exc)
    except OSError as exc:
        return fail(HubError(HubErrorCode.BAD_ARGS, str(exc)))
    print(args.run_dir / "report.html")
    return 0


def register(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("bench", help="compare model assignments on a scenario")
    parser.set_defaults(handler=lambda _: parser.print_help())
    commands = parser.add_subparsers(dest="bench_command")
    run = commands.add_parser("run", help="run the benchmark plan")
    run.add_argument("bench_file", type=Path, metavar="bench.toml")
    add_config_argument(run)
    run.add_argument("--dry-run", action="store_true", help="print the plan without launching it")
    run.add_argument("--yes", action="store_true", help="approve spending up to the stated budgets")
    run.add_argument("--resume", type=Path, metavar="DIR", help="skip runs already recorded in DIR")
    run.set_defaults(handler=_run)
    report = commands.add_parser("report", help="write summary.json and report.html")
    report.add_argument("run_dir", type=Path)
    report.set_defaults(handler=_report)
