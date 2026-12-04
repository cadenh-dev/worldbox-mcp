"""Smoke tests: every hub package imports and the CLI starts."""

from __future__ import annotations

import importlib
import sys
import textwrap
from pathlib import Path

import pytest

from aigod.core import cli

# Every package in docs/plan/ARCHITECTURE.md section 3.
PACKAGES = [
    "aigod.contracts",
    "aigod.core",
    "aigod.bridge",
    "aigod.gods",
    "aigod.mcp_server",
    "aigod.tools",
    "aigod.mana",
    "aigod.timectl",
    "aigod.events",
    "aigod.decisions",
    "aigod.snapshots",
    "aigod.stats",
    "aigod.highlights",
    "aigod.runner",
    "aigod.prompts",
    "aigod.rules",
    "aigod.memory",
    "aigod.studio.characters",
    "aigod.studio.images",
    "aigod.studio.tts",
    "aigod.studio.speech",
    "aigod.studio.cues",
    "aigod.studio.obs",
    "aigod.studio.subtitles",
    "aigod.studio.timeline",
    "aigod.studio.timelapse",
    "aigod.studio.shorts",
    "aigod.studio.thumbnails",
    "aigod.studio.music",
    "aigod.studio.writers",
    "aigod.director",
    "aigod.overlay",
    "aigod.audience",
    "aigod.lore",
    "aigod.bench",
]


@pytest.mark.parametrize("name", PACKAGES)
def test_package_imports(name: str) -> None:
    module = importlib.import_module(name)
    assert module.__name__ == name


def test_version_is_printed(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        cli.main(["--version"])
    assert excinfo.value.code == 0
    assert capsys.readouterr().out.strip() == "0.1.0"


def test_help_lists_no_commands(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        cli.main(["--help"])
    assert excinfo.value.code == 0
    out = capsys.readouterr().out
    assert "usage: aigod" in out


def test_discover_commands_without_package() -> None:
    assert cli.discover_commands("aigod.core.no_such_commands") == []


def test_command_module_is_discovered(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A module that defines register(subparsers) is picked up without editing cli.py."""
    package = "aigod_probe_commands"
    package_dir = tmp_path / package
    package_dir.mkdir()
    (package_dir / "__init__.py").write_text("", encoding="utf-8")
    (package_dir / "hello.py").write_text(
        textwrap.dedent(
            """
            def register(subparsers):
                parser = subparsers.add_parser("hello", help="say hello")
                parser.set_defaults(handler=lambda args: 0)
            """
        ),
        encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    try:
        assert cli.discover_commands(package) == ["hello"]

        parser = cli.build_parser()
        subparsers_action = parser._subparsers._group_actions[0]
        cli.register_commands(subparsers_action, package)
        assert "hello" in subparsers_action.choices
    finally:
        for name in [m for m in sys.modules if m.startswith(package)]:
            del sys.modules[name]
