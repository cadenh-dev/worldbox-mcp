"""Read an episode's stored events and write `exports/highlights.json`.

The export is written in one step through a temporary file, and always with
`\\n` line endings, so the same input gives byte-identical bytes on Windows and
Linux. The JSON is an indented array of `Highlight` (CONTRACTS.md section 5.5),
in the order `build_highlights` returned.
"""

from __future__ import annotations

import json
import os
from collections.abc import Sequence
from pathlib import Path

from pydantic import ValidationError

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Event
from aigod.contracts.studio import Highlight
from aigod.core.episode import JsonlReader

EVENTS_FILE = "events.jsonl"
EXPORTS_DIR = "exports"
HIGHLIGHTS_FILE = "highlights.json"
TEMPORARY_FILE = ".highlights.json.tmp"


def read_events(episode_path: str | Path) -> list[Event]:
    """Every stored event of the episode, in file order."""
    path = Path(episode_path) / EVENTS_FILE
    if not path.is_file():
        raise HubError(HubErrorCode.NOT_FOUND, f"event log not found: {path}")
    try:
        return list(JsonlReader(path, Event))
    except (ValidationError, ValueError, UnicodeDecodeError) as exc:
        raise HubError(HubErrorCode.INTERNAL, f"invalid events.jsonl: {exc}") from exc


def highlights_payload(highlights: Sequence[Highlight]) -> str:
    """The exact text of `highlights.json` for `highlights`."""
    data = [highlight.model_dump(mode="json") for highlight in highlights]
    return json.dumps(data, indent=2, ensure_ascii=True) + "\n"


def write_highlights(episode_path: str | Path, highlights: Sequence[Highlight]) -> Path:
    """Replace `exports/highlights.json` in one step and return its path."""
    exports = Path(episode_path) / EXPORTS_DIR
    exports.mkdir(parents=True, exist_ok=True)
    target = exports / HIGHLIGHTS_FILE
    temporary = exports / TEMPORARY_FILE
    temporary.write_text(highlights_payload(highlights), encoding="utf-8", newline="\n")
    try:
        os.replace(temporary, target)
    except PermissionError as exc:
        raise HubError(HubErrorCode.INTERNAL, f"cannot replace {target}: {exc}") from exc
    return target
