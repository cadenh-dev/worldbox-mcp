"""`aigod livecheck`."""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from types import ModuleType

from aigod.contracts.errors import HubError
from aigod.core.commands._support import add_config_argument, fail, load_config


def checks_directory() -> Path:
    """Directory of live-check modules. They are not part of the installed package.

    Walk up from this file so a checkout layout `hub/livecheck/checks` is found
    whether the process was started in `hub/` or at the repo root.
    """
    here = Path(__file__).resolve()
    for parent in here.parents:
        direct = parent / "livecheck" / "checks"
        if direct.is_dir():
            return direct
        nested = parent / "hub" / "livecheck" / "checks"
        if nested.is_dir():
            return nested
    cwd = Path.cwd()
    for candidate in (
        cwd / "livecheck" / "checks",
        cwd / "hub" / "livecheck" / "checks",
        cwd.parent / "hub" / "livecheck" / "checks",
    ):
        if candidate.is_dir():
            return candidate
    return here.parents[4] / "livecheck" / "checks"


def display_path(path: Path) -> str:
    """Repo-relative POSIX path, so the listing contains `hub/livecheck/checks/...`."""
    repo = checks_directory().parent.parent.parent
    try:
        return path.resolve().relative_to(repo.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def load_check_module(path: Path) -> ModuleType:
    """Load one check file by path. `livecheck` is not an importable package."""
    spec = importlib.util.spec_from_file_location(f"aigod_livecheck.{path.stem}", path)
    if spec is None or spec.loader is None:
        raise HubError(code="NOT_FOUND", message=f"cannot load check {path.name}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def iter_check_files(directory: Path | None = None) -> list[Path]:
    """Return `*.py` check files, sorted by name. Private modules are skipped."""
    root = checks_directory() if directory is None else directory
    if not root.is_dir():
        return []
    return sorted(
        path for path in root.glob("*.py") if path.is_file() and not path.name.startswith("_")
    )


def format_table(steps: Sequence[tuple[str, bool, str]]) -> str:
    """Render check steps as a text table."""
    rows = [("check", "result", "detail")]
    rows.extend((name, "pass" if ok else "fail", detail) for name, ok, detail in steps)
    widths = [max(len(row[index]) for row in rows) for index in range(2)]
    lines = [
        f"{name:<{widths[0]}}  {result:<{widths[1]}}  {detail}" for name, result, detail in rows
    ]
    return "\n".join(lines)


def failed(steps: Sequence[tuple[str, bool, str]]) -> bool:
    """True when any step failed."""
    return any(not ok for _name, ok, _detail in steps)


def ask(question: str) -> bool:
    """Prompt on the terminal. `y` or `yes` is True. EOF is False."""
    try:
        answer = input(f"{question} [y/n] ").strip().lower()
    except EOFError:
        return False
    return answer in {"y", "yes"}


async def run_checks(
    modules: Sequence[ModuleType],
    bridge: object,
    ask_fn: Callable[[str], bool],
) -> list[tuple[str, bool, str]]:
    """Run each check's `run(bridge, ask)` and collect steps."""
    steps: list[tuple[str, bool, str]] = []
    for module in modules:
        result = await module.run(bridge, ask_fn)
        title = str(getattr(module, "WP_ID", getattr(module, "__name__", "check")))
        if not isinstance(result, list):
            steps.append((title, False, "check did not return a list"))
            continue
        for item in result:
            steps.append((str(item[0]), bool(item[1]), str(item[2])))
    return steps


def _matches(module: ModuleType, path: Path, wanted: Sequence[str]) -> bool:
    if not wanted:
        return True
    wp_id = str(getattr(module, "WP_ID", ""))
    return any(item == wp_id or item == path.stem or item in path.name for item in wanted)


def _livecheck(args: argparse.Namespace) -> int:
    checks = checks_directory()
    if not checks.is_dir():
        print(f"live checks directory not found: {checks}", file=sys.stderr)
        return 1
    loaded: list[tuple[Path, ModuleType]] = []
    for path in iter_check_files():
        try:
            module = load_check_module(path)
        except Exception as exc:  # noqa: BLE001  a check module can raise anything at import
            print(f"failed to load {path.name}: {exc}", file=sys.stderr)
            return 1
        loaded.append((path, module))
    if args.list:
        for path, module in loaded:
            wp_id = getattr(module, "WP_ID", "")
            title = getattr(module, "TITLE", "")
            print(f"{display_path(path)}  {wp_id}  {title}")
        return 0
    selected = [module for path, module in loaded if _matches(module, path, args.wp)]
    if args.wp and not selected:
        print("no matching live checks", file=sys.stderr)
        return 1
    try:
        config = load_config(args)
    except HubError as exc:
        return fail(exc)
    try:
        steps = asyncio.run(_run(config, selected))
    except HubError as exc:
        return fail(exc)
    print(format_table(steps))
    return 1 if failed(steps) else 0


async def _run(config, modules: Sequence[ModuleType]) -> list[tuple[str, bool, str]]:
    from aigod.bridge.client import HubBridgeClient

    client = HubBridgeClient(config)
    try:
        return await run_checks(modules, client, ask)
    finally:
        await client.aclose()


def register(subparsers: argparse._SubParsersAction) -> None:
    """Register `livecheck`."""
    parser = subparsers.add_parser("livecheck", help="run live checks against the game")
    parser.add_argument("--list", action="store_true", help="list check modules and exit")
    parser.add_argument("wp", nargs="*", help="work-package ids to run (default: all)")
    add_config_argument(parser)
    parser.set_defaults(handler=_livecheck)
