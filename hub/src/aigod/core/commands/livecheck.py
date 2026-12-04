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
    """Load one check file by path. `livecheck` is not an importable package.

    The module is registered in `sys.modules` before it runs, and removed again
    when loading fails.
    """
    name = f"aigod_livecheck.{path.stem}"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise HubError(code="NOT_FOUND", message=f"cannot load check {path.name}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(name, None)
        raise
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
        title = str(getattr(module, "WP_ID", getattr(module, "__name__", "check")))
        try:
            result = await module.run(bridge, ask_fn)
        except Exception as exc:  # noqa: BLE001  a check can raise anything
            steps.append((title, False, str(exc)))
            continue
        if not isinstance(result, list):
            steps.append((title, False, "check did not return a list"))
            continue
        for item in result:
            steps.append((str(item[0]), bool(item[1]), str(item[2])))
    return steps


def _path_matches(path: Path, wanted: Sequence[str]) -> bool:
    return any(item == path.stem or item in path.name for item in wanted)


def load_selected_checks(
    directory: Path,
    wanted: Sequence[str],
) -> tuple[list[tuple[Path, ModuleType]], list[tuple[str, bool, str]]]:
    """Import the selected check files.

    A file that fails to load is recorded and does not stop the others.
    When `wanted` is set, files whose names do not match are not imported.
    """
    loaded: list[tuple[Path, ModuleType]] = []
    failures: list[tuple[str, bool, str]] = []
    for path in iter_check_files(directory):
        if wanted and not _path_matches(path, wanted):
            continue
        try:
            module = load_check_module(path)
        except Exception as exc:  # noqa: BLE001  a check module can raise anything at import
            message = f"failed to load {path.name}: {exc}"
            print(message, file=sys.stderr)
            failures.append((path.stem, False, message))
            continue
        if not _matches(module, path, wanted):
            continue
        loaded.append((path, module))
    return loaded, failures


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
    loaded, failures = load_selected_checks(checks, args.wp)
    if args.list:
        for path, module in loaded:
            wp_id = getattr(module, "WP_ID", "")
            title = getattr(module, "TITLE", "")
            print(f"{display_path(path)}  {wp_id}  {title}")
        return 1 if failures else 0
    selected = [module for _path, module in loaded]
    if args.wp and not selected and not failures:
        print("no matching live checks", file=sys.stderr)
        return 1
    try:
        config = load_config(args)
    except HubError as exc:
        return fail(exc)
    try:
        steps = list(failures)
        steps.extend(asyncio.run(_run(config, selected)))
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
