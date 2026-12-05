"""Read and write `snapshots.json`. CONTRACTS.md section 5.4.

The file is a JSON list of `Snapshot`. It is replaced in one step through a
temporary file and always with `\\n` line endings, so the same list gives
byte-identical bytes on Windows and Linux. A missing file is an empty list: an
episode that predates h11 has no snapshots.
"""

from __future__ import annotations

import json
import os
from collections.abc import Sequence
from pathlib import Path

from pydantic import ValidationError

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.studio import Snapshot

SNAPSHOTS_FILE = "snapshots.json"
TEMPORARY_FILE = ".snapshots.json.tmp"


def read_snapshots(episode_path: str | Path) -> list[Snapshot]:
    """Every recorded snapshot of the episode, in file order."""
    path = Path(episode_path) / SNAPSHOTS_FILE
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HubError(HubErrorCode.INTERNAL, f"invalid {SNAPSHOTS_FILE}: {exc}") from exc
    if not isinstance(data, list):
        raise HubError(HubErrorCode.INTERNAL, f"{SNAPSHOTS_FILE} must hold a list")
    try:
        return [Snapshot.model_validate(item) for item in data]
    except ValidationError as exc:
        raise HubError(HubErrorCode.INTERNAL, f"invalid {SNAPSHOTS_FILE}: {exc}") from exc


def snapshots_payload(snapshots: Sequence[Snapshot]) -> str:
    """The exact text of `snapshots.json` for `snapshots`."""
    return json.dumps([item.model_dump(mode="json") for item in snapshots], indent=2) + "\n"


def write_snapshots(episode_path: str | Path, snapshots: Sequence[Snapshot]) -> Path:
    """Replace `snapshots.json` in one step and return its path."""
    folder = Path(episode_path)
    target = folder / SNAPSHOTS_FILE
    temporary = folder / TEMPORARY_FILE
    temporary.write_text(snapshots_payload(snapshots), encoding="utf-8", newline="\n")
    try:
        os.replace(temporary, target)
    except PermissionError as exc:
        raise HubError(HubErrorCode.INTERNAL, f"cannot replace {target}: {exc}") from exc
    return target
