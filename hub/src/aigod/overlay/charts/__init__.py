"""Chart overlay package: data building and formatting."""

from aigod.overlay.charts.core import (
    DEFAULT_DURATION_S,
    MAX_DURATION_S,
    MAX_IDS,
    MAX_NAME_CHARS,
    MAX_POINTS,
    MAX_TITLE_CHARS,
    MIN_DURATION_S,
    SERIES_COLORS,
    build_chart,
    default_title,
    resolve_series_names,
    validate_ids,
)

__all__ = [
    "DEFAULT_DURATION_S",
    "MAX_DURATION_S",
    "MAX_IDS",
    "MAX_NAME_CHARS",
    "MAX_POINTS",
    "MAX_TITLE_CHARS",
    "MIN_DURATION_S",
    "SERIES_COLORS",
    "build_chart",
    "default_title",
    "resolve_series_names",
    "validate_ids",
]
