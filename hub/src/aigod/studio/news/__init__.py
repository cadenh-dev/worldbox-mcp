"""WorldBox Nightly News bulletin writer and service."""

from aigod.studio.news.bulletin import (
    HEADLINE_MAX_CHARS,
    MAX_HEADLINES,
    MAX_LINE_CHARS,
    MIN_IMPORTANCE,
    NewsWriter,
    TemplateNewsWriter,
    build_bulletin_lines,
    pick_headlines,
)
from aigod.studio.news.service import (
    MAX_BUFFER_EVENTS,
    MIN_GAP_S,
    NEWS_EVERY_YEARS,
    PRIORITY,
    NewsService,
    provide,
)

__all__ = [
    "HEADLINE_MAX_CHARS",
    "MAX_BUFFER_EVENTS",
    "MAX_HEADLINES",
    "MAX_LINE_CHARS",
    "MIN_GAP_S",
    "MIN_IMPORTANCE",
    "NEWS_EVERY_YEARS",
    "NewsService",
    "NewsWriter",
    "PRIORITY",
    "TemplateNewsWriter",
    "build_bulletin_lines",
    "pick_headlines",
    "provide",
]
