"""Persistent god character sheets, validation, and color separation."""

from __future__ import annotations

from aigod.studio.characters.colors import (
    DEFAULT_HUE_SHIFT_DEG,
    DEFAULT_MIN_DELTA_E,
    ColorSeparation,
    cie76_delta_e,
    format_hex_color,
    parse_hex_color,
    rgb_to_lab,
    separate_color,
    shift_hue,
)
from aigod.studio.characters.store import (
    CHARACTER_FILENAME,
    CHARACTER_ROLES,
    MAX_APPEARANCE_PROMPT_LENGTH,
    MAX_CATCHPHRASES,
    MAX_NAME_LENGTH,
    MAX_TITLE_LENGTH,
    CharacterStore,
    normalize_portrait_path,
    validate_character_fields,
)

__all__ = [
    "CHARACTER_FILENAME",
    "CHARACTER_ROLES",
    "DEFAULT_HUE_SHIFT_DEG",
    "DEFAULT_MIN_DELTA_E",
    "MAX_APPEARANCE_PROMPT_LENGTH",
    "MAX_CATCHPHRASES",
    "MAX_NAME_LENGTH",
    "MAX_TITLE_LENGTH",
    "CharacterStore",
    "ColorSeparation",
    "cie76_delta_e",
    "format_hex_color",
    "normalize_portrait_path",
    "parse_hex_color",
    "rgb_to_lab",
    "separate_color",
    "shift_hue",
    "validate_character_fields",
]
