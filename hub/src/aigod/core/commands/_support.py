"""Shared CLI helpers. This module starts with `_`, so the CLI does not load it."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from aigod.contracts.config import HubConfig
from aigod.contracts.errors import HubError
from aigod.core.config import load_cli_config_dir


def add_config_argument(parser: argparse.ArgumentParser) -> None:
    """Add `--config-dir` to a command parser."""
    parser.add_argument(
        "--config-dir",
        default=None,
        help="config directory (else $AIGOD_CONFIG_DIR, ./config, ../config)",
    )


def load_config_and_dir(args: argparse.Namespace) -> tuple[Path, HubConfig]:
    """Load hub.toml and return the directory that was resolved for it."""
    return load_cli_config_dir(getattr(args, "config_dir", None))


def load_config(args: argparse.Namespace) -> HubConfig:
    """Load hub.toml from the command's `--config-dir` or the search order."""
    return load_config_and_dir(args)[1]


def fail(exc: HubError) -> int:
    """Print a hub error and return exit code 1."""
    print(str(exc), file=sys.stderr)
    return 1
