"""Tests for `thoughtSeen.js`, `ws.js` reconnect signal, and `heads.js` seq rules."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from aigod.overlay.paths import overlay_static_root


def test_heads_thought_seq_and_ws_reconnect_rules() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not on PATH")

    static_root = overlay_static_root()
    for rel in (
        Path("shared/ws.js"),
        Path("overlay/components/thoughtSeen.js"),
        Path("overlay/components/heads.js"),
    ):
        target = static_root / rel
        check = subprocess.run([node, "--check", str(target)], capture_output=True, text=True)
        assert check.returncode == 0, f"{rel}: {check.stderr}"

    script = Path(__file__).with_name("heads_thought_seq_check.mjs")
    result = subprocess.run(
        [node, str(script), str(static_root)],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr or result.stdout
