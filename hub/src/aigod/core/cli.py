"""Command line interface for the Pantheon hub."""

from __future__ import annotations

import argparse
import importlib
import pkgutil
from importlib.metadata import PackageNotFoundError, version
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

PACKAGE = "aigod"
COMMANDS_PACKAGE = "aigod.core.commands"


def package_version(package: str = PACKAGE) -> str:
    """Return the installed package version, or the source version when it is not installed."""
    try:
        return version(package)
    except PackageNotFoundError:
        module = importlib.import_module(package)
        return getattr(module, "__version__", "0.0.0")


def discover_commands(package: str = COMMANDS_PACKAGE) -> list[str]:
    """Return the module names in the commands package, sorted.

    A missing package is not an error: it means the CLI has no subcommands yet.
    """
    try:
        found = importlib.import_module(package)
    except ModuleNotFoundError:
        return []
    # Skip private and relative modules.
    names = [m.name for m in pkgutil.iter_modules(found.__path__) if not m.name.startswith("_")]
    return sorted(names)


def register_commands(
    subparsers: argparse._SubParsersAction,
    package: str = COMMANDS_PACKAGE,
) -> None:
    """Import every command module and let it add its subparsers.

    A command module defines `register(subparsers)`. Modules without it are skipped.
    """
    for name in discover_commands(package):
        module = importlib.import_module(f"{package}.{name}")
        register = getattr(module, "register", None)
        if callable(register):
            register(subparsers)


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser with every discovered command."""
    parser = argparse.ArgumentParser(
        prog="aigod",
        description="Pantheon hub: AI gods for WorldBox.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=package_version(),
        help="print the package version and exit",
    )
    subparsers = parser.add_subparsers(dest="command", metavar="<command>")
    register_commands(subparsers)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI. Returns the process exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    handler: Callable[[argparse.Namespace], int | None] | None = getattr(args, "handler", None)
    if handler is None:
        parser.print_help()
        return 0
    result = handler(args)
    return 0 if result is None else int(result)


if __name__ == "__main__":
    raise SystemExit(main())
