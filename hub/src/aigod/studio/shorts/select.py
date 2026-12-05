"""Pure highlight selection, clip range math, slugs, and descriptions for shorts."""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from pydantic import ValidationError

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.studio import Highlight
from aigod.studio.characters.store import CharacterStore
from aigod.studio.subtitles.export import speaker_name

DEFAULT_TOP = 5
MIN_TOP = 1
MAX_TOP = 20

PAD_S = 2.0
MIN_CLIP_S = 15.0
MAX_CLIP_S = 60.0
MAX_SLUG_CHARS = 40

EXPORTS_DIR = "exports"
HIGHLIGHTS_FILE = "highlights.json"

_NON_SLUG_RE = re.compile(r"[^a-z0-9]+")


@dataclass(frozen=True)
class SelectedClip:
    """One ranked highlight resolved to a source clip range and output filename."""

    rank: int
    highlight: Highlight
    start_rec: float
    end_rec: float
    duration_s: float
    slug: str
    filename: str


def read_highlights(episode_path: str | Path) -> list[Highlight]:
    """Read and validate `exports/highlights.json` for an episode."""
    path = Path(episode_path) / EXPORTS_DIR / HIGHLIGHTS_FILE
    if not path.is_file():
        raise HubError(HubErrorCode.NOT_FOUND, "no highlights; run aigod highlights first")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise HubError(HubErrorCode.INTERNAL, f"invalid {HIGHLIGHTS_FILE}: {exc}") from exc
    if not isinstance(raw, list):
        raise HubError(HubErrorCode.INTERNAL, f"invalid {HIGHLIGHTS_FILE}: expected a JSON list")
    if not raw:
        raise HubError(HubErrorCode.NOT_FOUND, "no highlights; run aigod highlights first")
    try:
        return [Highlight.model_validate(item) for item in raw]
    except ValidationError as exc:
        raise HubError(HubErrorCode.INTERNAL, f"invalid {HIGHLIGHTS_FILE}: {exc}") from exc


def clip_range(
    start_rec: float,
    end_rec: float,
    duration_s: float,
    *,
    pad_s: float = PAD_S,
    min_s: float = MIN_CLIP_S,
    max_s: float = MAX_CLIP_S,
) -> tuple[float, float]:
    """Compute a clamped `[start, end]` clip window inside `[0, duration_s]`.

    Pads by `pad_s` on each side, clamps to `[0, duration_s]`, extends equally
    on both sides up to `min_s` (shifting remaining deficit if one edge hits a
    boundary), and truncates from the end when longer than `max_s`.
    """
    if duration_s <= 0:
        raise HubError(HubErrorCode.BAD_ARGS, f"duration_s must be positive, got {duration_s}")
    start = max(0.0, min(duration_s, start_rec - pad_s))
    end = max(start, min(duration_s, end_rec + pad_s))

    length = end - start
    if length < min_s:
        half_deficit = (min_s - length) / 2.0
        start -= half_deficit
        end += half_deficit
        if start < 0.0:
            end += -start
            start = 0.0
        if end > duration_s:
            start -= end - duration_s
            end = duration_s
        start = max(0.0, start)

    if end - start > max_s:
        end = start + max_s

    return round(start, 6), round(end, 6)


def make_slug(title: str, highlight_id: str) -> str:
    """Return an ASCII lowercase `[a-z0-9-]` slug up to `MAX_SLUG_CHARS` chars."""
    ascii_title = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode("ascii")
    slug = _NON_SLUG_RE.sub("-", ascii_title.lower()).strip("-")
    slug = slug[:MAX_SLUG_CHARS].rstrip("-")
    if slug:
        return slug
    ascii_id = unicodedata.normalize("NFKD", highlight_id).encode("ascii", "ignore").decode("ascii")
    clean_id = _NON_SLUG_RE.sub("-", ascii_id.lower()).strip("-")
    fallback = f"highlight-{clean_id}" if clean_id else "highlight"
    return fallback[:MAX_SLUG_CHARS].rstrip("-")


def format_description(highlight: Highlight, store: CharacterStore) -> str:
    """Format the template description for a highlight short."""
    if highlight.start_year == highlight.end_year:
        years = f"Year {highlight.start_year}"
    else:
        years = f"Years {highlight.start_year}\u2013{highlight.end_year}"
    unique_gods = list(dict.fromkeys(highlight.gods))
    names = [name for gid in unique_gods if (name := speaker_name(store, gid))]
    gods_sentence = f" With {', '.join(names)}." if names else ""
    return f"{highlight.title}. {years}.{gods_sentence}"


def select_clips(
    highlights: Sequence[Highlight],
    duration_s: float,
    *,
    top: int = DEFAULT_TOP,
) -> list[SelectedClip]:
    """Rank highlights with rec times and compute clip windows for the top `top`."""
    if isinstance(top, bool) or not isinstance(top, int) or top < MIN_TOP or top > MAX_TOP:
        raise HubError(
            HubErrorCode.BAD_ARGS,
            f"top must be an integer between {MIN_TOP} and {MAX_TOP}, got {top}",
        )
    if duration_s <= 0:
        raise HubError(HubErrorCode.BAD_ARGS, f"duration_s must be positive, got {duration_s}")
    if not highlights:
        raise HubError(HubErrorCode.NOT_FOUND, "no highlights; run aigod highlights first")

    timed = [h for h in highlights if h.start_rec is not None and h.end_rec is not None]
    if not timed:
        raise HubError(
            HubErrorCode.NOT_FOUND,
            "no highlights with recording times; run aigod highlights on a recorded episode",
        )

    ranked = sorted(
        timed,
        key=lambda h: (-h.score, h.start_rec if h.start_rec is not None else 0.0, h.highlight_id),
    )[:top]

    clips: list[SelectedClip] = []
    for rank, highlight in enumerate(ranked, start=1):
        assert highlight.start_rec is not None and highlight.end_rec is not None
        start, end = clip_range(highlight.start_rec, highlight.end_rec, duration_s)
        slug = make_slug(highlight.title, highlight.highlight_id)
        clips.append(
            SelectedClip(
                rank=rank,
                highlight=highlight,
                start_rec=start,
                end_rec=end,
                duration_s=round(end - start, 6),
                slug=slug,
                filename=f"{rank:02d}_{slug}.mp4",
            )
        )
    return clips
