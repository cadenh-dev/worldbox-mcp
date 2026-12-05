"""Deterministic template writer and word-budget enforcement for recaps."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol, runtime_checkable

from aigod.studio.recaps.facts import RecapFacts, highlight_sort_key

logger = logging.getLogger(__name__)

MIN_WORDS = 150
MAX_WORDS = 225

OPENER_TEXT = "Previously, in the world of the gods…"
CLOSER_TEXT = "And now, the story continues."

_FENCED_CODE_RE = re.compile(r"```[a-zA-Z0-9_-]*\s*\n?(.*?)```", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\([^)]+\)")
_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_HEADING_RE = re.compile(r"(?m)^[ \t]*#{1,6}[ \t]+")
_QUOTE_RE = re.compile(r"(?m)^[ \t]*>[ \t]*")
_BULLET_RE = re.compile(r"(?m)^[ \t]*(?:[-*+]|\d+\.)[ \t]+")
_STRIKE_RE = re.compile(r"~~(.*?)~~", re.DOTALL)
_BOLD_ITALIC_STAR_RE = re.compile(r"\*{1,3}([^*\n]+?)\*{1,3}")
_BOLD_ITALIC_UNDER_RE = re.compile(r"(?<!\w)_{1,3}([^_\n]+?)_{1,3}(?!\w)")
_MULTI_SPACE_RE = re.compile(r"\s+")


class RecapLineKind(StrEnum):
    """Kind of line in a recap script."""

    opener = "opener"
    highlight = "highlight"
    god = "god"
    closer = "closer"


@dataclass(frozen=True)
class RecapLine:
    """One spoken paragraph in a recap script."""

    kind: RecapLineKind
    text: str


@runtime_checkable
class RecapWriter(Protocol):
    """Strategy interface for generating recap script lines from facts."""

    def write(self, facts: RecapFacts) -> list[RecapLine]: ...


def clean_markdown_text(text: str) -> str:
    """Strip Markdown syntax and collapse whitespace."""
    cleaned = _FENCED_CODE_RE.sub(r" \1 ", text)
    cleaned = _INLINE_CODE_RE.sub(r"\1", cleaned)
    cleaned = _IMAGE_RE.sub(r"\1", cleaned)
    cleaned = _LINK_RE.sub(r"\1", cleaned)
    cleaned = _HEADING_RE.sub("", cleaned)
    cleaned = _QUOTE_RE.sub("", cleaned)
    cleaned = _BULLET_RE.sub("", cleaned)
    cleaned = _STRIKE_RE.sub(r"\1", cleaned)
    for _ in range(2):
        cleaned = _BOLD_ITALIC_STAR_RE.sub(r"\1", cleaned)
        cleaned = _BOLD_ITALIC_UNDER_RE.sub(r"\1", cleaned)
    cleaned = cleaned.replace("`", "").replace("**", "").replace("~~", "")
    return _MULTI_SPACE_RE.sub(" ", cleaned).strip()


def _end_sentence(text: str) -> str:
    if text.endswith((".", "!", "?", "…")):
        return text
    return f"{text}."


def count_words(lines: list[RecapLine]) -> int:
    """Count whitespace-separated words across `lines`."""
    return sum(len(line.text.split()) for line in lines)


class TemplateWriter:
    """Deterministic template-based recap writer with a 225-word budget."""

    def write(self, facts: RecapFacts) -> list[RecapLine]:
        """Build `[opener, *highlights, *gods, closer]` within `MAX_WORDS`."""
        opener = RecapLine(RecapLineKind.opener, OPENER_TEXT)
        closer = RecapLine(RecapLineKind.closer, CLOSER_TEXT)

        highlight_lines: list[RecapLine] = []
        for highlight in sorted(facts.highlights, key=highlight_sort_key):
            title = clean_markdown_text(highlight.title)
            if not title:
                continue
            title = _end_sentence(title)
            if highlight.start_year == highlight.end_year:
                text = f"In year {highlight.start_year}, {title}"
            else:
                text = f"Between year {highlight.start_year} and {highlight.end_year}, {title}"
            highlight_lines.append(RecapLine(RecapLineKind.highlight, text))

        god_lines: list[RecapLine] = []
        for god in facts.gods:
            if not god.summary_bullet:
                continue
            bullet = clean_markdown_text(god.summary_bullet)
            if not bullet:
                continue
            bullet = _end_sentence(bullet)
            name = clean_markdown_text(god.name) or god.god_id
            god_lines.append(RecapLine(RecapLineKind.god, f"{name}: {bullet}"))

        while count_words([opener, *highlight_lines, *god_lines, closer]) > MAX_WORDS:
            if highlight_lines:
                highlight_lines.pop()
            elif god_lines:
                god_lines.pop()
            else:
                break

        return [opener, *highlight_lines, *god_lines, closer]


def build_script(facts: RecapFacts, writer: RecapWriter | None = None) -> list[RecapLine]:
    """Generate recap lines using `writer`, falling back to `TemplateWriter`."""
    template = TemplateWriter()
    if writer is None:
        return template.write(facts)
    try:
        lines = writer.write(facts)
    except Exception as exc:
        logger.warning("recap writer failed (%s); falling back to template", exc)
        return template.write(facts)
    if not lines:
        logger.warning("recap writer returned no lines; falling back to template")
        return template.write(facts)
    return list(lines)
