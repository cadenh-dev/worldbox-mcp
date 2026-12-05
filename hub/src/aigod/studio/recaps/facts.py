"""Collect facts from an episode folder for "Previously on" recaps."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from aigod.contracts.common import Role
from aigod.contracts.config import GodConfig
from aigod.contracts.studio import Highlight
from aigod.core.episode import Episode
from aigod.memory.journal.store import JournalStore
from aigod.studio.characters.store import CharacterStore

TOP_HIGHLIGHTS = 5

_HIGHLIGHTS_ADAPTER = TypeAdapter(list[Highlight])
_ANY_H2_RE = re.compile(r"^##\s+")


@dataclass(frozen=True)
class GodSummary:
    """One participating god's display name and episode summary bullet."""

    god_id: str
    name: str
    summary_bullet: str | None = None


@dataclass(frozen=True)
class RecapFacts:
    """Inputs gathered from an episode folder for recap script generation."""

    episode_id: str
    highlights: tuple[Highlight, ...]
    gods: tuple[GodSummary, ...]


def highlight_sort_key(highlight: Highlight) -> tuple[float, int, str]:
    """Rank highlights by descending score, then by start year and ID."""
    return (-highlight.score, highlight.start_year, highlight.highlight_id)


def read_top_highlights(
    episode_path: str | Path, *, limit: int = TOP_HIGHLIGHTS
) -> list[Highlight]:
    """Read `exports/highlights.json` and return the top `limit` by score.

    Missing or empty files return an empty list. Ties break by earlier
    `start_year`, then `highlight_id`.
    """
    path = Path(episode_path) / "exports" / "highlights.json"
    if not path.is_file():
        return []
    raw = path.read_text(encoding="utf-8").strip()
    if not raw:
        return []
    try:
        items = _HIGHLIGHTS_ADAPTER.validate_json(raw)
    except (json.JSONDecodeError, ValidationError):
        return []
    items.sort(key=highlight_sort_key)
    return items[:limit]


def parse_episode_first_bullet(summary_md: str, episode_id: str) -> str | None:
    """Return the first bullet from `## Episode <episode_id> ...` in `summary.md`."""
    if not summary_md:
        return None
    heading_re = re.compile(rf"^##\s+Episode\s+{re.escape(episode_id)}(?:\s|$)")
    in_section = False
    for raw_line in summary_md.splitlines():
        line = raw_line.strip()
        if not in_section:
            if heading_re.match(line):
                in_section = True
            continue
        if _ANY_H2_RE.match(line):
            break
        if line.startswith("- "):
            bullet = line[2:].strip()
            if bullet:
                return bullet
        elif line.startswith("* "):
            bullet = line[2:].strip()
            if bullet:
                return bullet
    return None


def collect_facts(
    episode: Episode,
    characters: CharacterStore,
    journals: JournalStore,
    *,
    gods: Sequence[GodConfig] | None = None,
) -> RecapFacts:
    """Gather highlights and god summaries for `episode`.

    Missing files count as empty and never raise.
    """
    episode_id = episode.record.episode_id
    highlights = tuple(read_top_highlights(episode.path))

    role_by_id: dict[str, Role] | None = (
        {entry.id: entry.role for entry in gods} if gods is not None else None
    )
    god_summaries: list[GodSummary] = []
    for god_id in episode.record.gods:
        if role_by_id is not None and role_by_id.get(god_id) != Role.god:
            continue
        sheet = characters.get(god_id)
        display_name = sheet.name if sheet is not None else god_id
        summary_md = journals.summary_text(god_id)
        bullet = parse_episode_first_bullet(summary_md, episode_id)
        god_summaries.append(GodSummary(god_id=god_id, name=display_name, summary_bullet=bullet))

    return RecapFacts(
        episode_id=episode_id,
        highlights=highlights,
        gods=tuple(god_summaries),
    )
