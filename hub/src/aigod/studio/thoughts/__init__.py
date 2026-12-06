"""In-game thought bubbles service."""

from aigod.studio.thoughts.service import (
    BUBBLE_MAX_TEXT,
    DEFAULT_SPEAKER_COLOR,
    PRIORITY,
    THOUGHT_QUERY_LIMIT,
    ThoughtsService,
    is_enabled_god,
    pick_thought_record,
    provide,
    trim_bubble_text,
)

__all__ = [
    "BUBBLE_MAX_TEXT",
    "DEFAULT_SPEAKER_COLOR",
    "PRIORITY",
    "THOUGHT_QUERY_LIMIT",
    "ThoughtsService",
    "is_enabled_god",
    "pick_thought_record",
    "provide",
    "trim_bubble_text",
]
