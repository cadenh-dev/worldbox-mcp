"""Pure content-selection helpers for episode thumbnails."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Collection
from pathlib import Path

from pydantic import ValidationError

from aigod.contracts.common import Emotion
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.logs import ActionRecord
from aigod.contracts.studio import CharacterSheet, Highlight
from aigod.core.episode import JsonlReader
from aigod.highlights.build import build_highlights
from aigod.highlights.store import EXPORTS_DIR, HIGHLIGHTS_FILE, read_events
from aigod.studio.characters.store import CharacterStore
from aigod.studio.thumbnails.compose import GodArt, truncate_title

DECISIONS_FILE = "decisions.jsonl"
NEUTRAL_GREY = "#808080"


def _load_highlights_file(path: Path) -> list[Highlight]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HubError(HubErrorCode.INTERNAL, f"invalid highlights.json: {exc}") from exc
    if not isinstance(raw, list):
        raise HubError(HubErrorCode.INTERNAL, "invalid highlights.json: expected a JSON array")
    try:
        return [Highlight.model_validate(item) for item in raw]
    except ValidationError as exc:
        raise HubError(HubErrorCode.INTERNAL, f"invalid highlights.json: {exc}") from exc


def choose_best_highlight(episode_path: str | Path) -> Highlight:
    """Return the first highlight with `x` and `y`, building from `events.jsonl` if needed."""
    root = Path(episode_path)
    highlights_path = root / EXPORTS_DIR / HIGHLIGHTS_FILE
    if highlights_path.is_file():
        highlights = _load_highlights_file(highlights_path)
    else:
        highlights = build_highlights(read_events(root))

    for highlight in highlights:
        if highlight.x is not None and highlight.y is not None:
            return highlight
    raise HubError(HubErrorCode.NOT_FOUND, "no highlight with a place")


def _god_art_from_sheet(store: CharacterStore, sheet: CharacterSheet) -> GodArt:
    portrait_path: Path | None = None
    rel = sheet.portraits.get(Emotion.neutral)
    if rel is not None:
        candidate = store.god_dir(sheet.god_id) / rel
        if candidate.is_file():
            portrait_path = candidate
    return GodArt(
        god_id=sheet.god_id,
        name=sheet.name,
        color_hex=sheet.color_hex,
        portrait_path=portrait_path,
    )


def choose_top_gods(
    episode_path: str | Path,
    data_dir: str | Path,
    *,
    roster_ids: Collection[str] = (),
    limit: int = 2,
) -> list[GodArt]:
    """Return up to `limit` most active gods by `ok` ActionRecords in `decisions.jsonl`."""
    if limit <= 0:
        return []
    decisions_path = Path(episode_path) / DECISIONS_FILE
    if not decisions_path.is_file():
        return []

    try:
        records = list(JsonlReader(decisions_path, ActionRecord))
    except (ValidationError, ValueError, UnicodeDecodeError) as exc:
        raise HubError(HubErrorCode.INTERNAL, f"invalid decisions.jsonl: {exc}") from exc

    counts: Counter[str] = Counter()
    for record in records:
        if record.ok:
            counts[record.god_id] += 1

    store = CharacterStore(data_dir)
    roster = set(roster_ids)
    eligible: list[tuple[int, str, CharacterSheet | None]] = []
    for god_id, count in counts.items():
        sheet = store.get(god_id)
        if sheet is None and god_id not in roster:
            continue
        eligible.append((count, god_id, sheet))

    eligible.sort(key=lambda item: (-item[0], item[1]))
    result: list[GodArt] = []
    for _count, god_id, sheet in eligible[:limit]:
        if sheet is not None:
            result.append(_god_art_from_sheet(store, sheet))
        else:
            result.append(
                GodArt(
                    god_id=god_id,
                    name=god_id,
                    color_hex=NEUTRAL_GREY,
                    portrait_path=None,
                )
            )
    return result


def choose_title(highlight: Highlight, title_override: str | None = None) -> str:
    """Return the thumbnail title, cut to 60 chars on a word boundary."""
    raw = highlight.title if title_override is None else title_override
    return truncate_title(raw)
