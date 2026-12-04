"""Text normalization for TTS synthesis."""

from __future__ import annotations

import re

from aigod.contracts.errors import HubError, HubErrorCode

MAX_SPEECH_CHARS = 280

_FENCED_CODE_RE = re.compile(r"```[a-zA-Z0-9_-]*\s*\n?(.*?)```", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\([^)]+\)")
_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_HEADING_RE = re.compile(r"(?m)^[ \t]*#{1,6}[ \t]+")
_HR_RE = re.compile(r"(?m)^[ \t]*(?:[-*_][ \t]*){3,}$")
_QUOTE_RE = re.compile(r"(?m)^[ \t]*>[ \t]*")
_BULLET_RE = re.compile(r"(?m)^[ \t]*(?:[-*+]|\d+\.)[ \t]+")
_STRIKE_RE = re.compile(r"~~(.*?)~~", re.DOTALL)
_BOLD_ITALIC_STAR_RE = re.compile(r"\*{1,3}([^*\n]+?)\*{1,3}")
_BOLD_ITALIC_UNDER_RE = re.compile(r"(?<!\w)_{1,3}([^_\n]+?)_{1,3}(?!\w)")
_TILDE_NUM_RE = re.compile(r"~(?=\d)")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_MULTI_SPACE_RE = re.compile(r"\s+")
_SPACE_BEFORE_PUNCT_RE = re.compile(r"\s+([,.;:!?])")


def _expand_symbols(text: str) -> str:
    text = text.replace("→", " to ").replace("->", " to ")
    text = text.replace("×", " times ")
    text = text.replace("°", " degrees ")
    text = text.replace("…", "...")
    text = text.replace("&", " and ")
    text = text.replace("%", " percent ")
    text = text.replace("+", " plus ")
    text = text.replace("=", " equals ")
    text = text.replace("@", " at ")
    text = _TILDE_NUM_RE.sub("about ", text)
    text = text.replace("~", " about ")
    return text


def _strip_markdown(text: str) -> str:
    text = _FENCED_CODE_RE.sub(r" \1 ", text)
    text = _INLINE_CODE_RE.sub(r"\1", text)
    text = _IMAGE_RE.sub(r"\1", text)
    text = _LINK_RE.sub(r"\1", text)
    text = _HEADING_RE.sub("", text)
    text = _HR_RE.sub("", text)
    text = _QUOTE_RE.sub("", text)
    text = _BULLET_RE.sub("", text)
    text = _STRIKE_RE.sub(r"\1", text)
    # Run bold/italic stripping twice to unwrap nested markers like ***word***.
    for _ in range(2):
        text = _BOLD_ITALIC_STAR_RE.sub(r"\1", text)
        text = _BOLD_ITALIC_UNDER_RE.sub(r"\1", text)
    text = text.replace("`", "")
    text = text.replace("**", "").replace("~~", "")
    return text


def _truncate(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    clipped = text[:max_chars].rstrip()
    last_space = clipped.rfind(" ")
    if last_space >= max_chars // 2:
        clipped = clipped[:last_space].rstrip()
    return clipped


def clean_text(text: str, *, max_chars: int = MAX_SPEECH_CHARS) -> str:
    """Strip control chars and markdown, expand symbols, normalize whitespace, and cap length."""
    if max_chars < 1:
        raise HubError(HubErrorCode.BAD_ARGS, "max_chars must be at least 1")
    cleaned = _CONTROL_CHARS_RE.sub("", text)
    cleaned = _strip_markdown(cleaned)
    cleaned = _expand_symbols(cleaned)
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned).strip()
    cleaned = _SPACE_BEFORE_PUNCT_RE.sub(r"\1", cleaned)
    return _truncate(cleaned, max_chars)
