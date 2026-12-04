"""Episode thumbnail composition and map atlas capture."""

from aigod.studio.thumbnails.capture import SETTLE_S, capture_atlas, capture_highlight
from aigod.studio.thumbnails.compose import GodArt, compose_thumbnail, truncate_title
from aigod.studio.thumbnails.content import (
    NEUTRAL_GREY,
    choose_best_highlight,
    choose_title,
    choose_top_gods,
)

__all__ = [
    "GodArt",
    "NEUTRAL_GREY",
    "SETTLE_S",
    "capture_atlas",
    "capture_highlight",
    "choose_best_highlight",
    "choose_title",
    "choose_top_gods",
    "compose_thumbnail",
    "truncate_title",
]
