"""Episode fact extraction, per-god `summary.md` maintenance, and memory context."""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol, runtime_checkable

from pydantic import Field, ValidationError

from aigod.contracts.common import EPISODE_ID_RE, ContractModel, check_god_id
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Event
from aigod.contracts.logs import ActionRecord
from aigod.core.episode import Episode
from aigod.memory.journal.store import JournalEntry, JournalStore

logger = logging.getLogger(__name__)

SUMMARY_MAX_CHARS = 800
MAX_EPISODE_SECTIONS = 5
LONG_AGO_MAX_CHARS = 1200
CONTEXT_SUMMARY_MAX_CHARS = 3000
RECENT_JOURNAL_LIMIT = 10

_EPISODE_HEADING_RE = re.compile(r"^## Episode (\S+) \((\d{4}-\d{2}-\d{2})\)$")
_KEY_MOMENT_SPLIT_RE = re.compile(r"; (?=Y\d+: )")
_KEY_MOMENT_SEARCH_RE = re.compile(r"Y\d+: [^\n]+")


class KeyMoment(ContractModel):
    """One notable event caused by the god during an episode."""

    seq: int = Field(ge=1)
    year: int
    text: str = Field(min_length=1)
    importance: int = Field(ge=0, le=100)


class EpisodeFacts(ContractModel):
    """Deterministic digest of one god's activity in one episode."""

    episode_id: str = Field(min_length=1)
    started_wall: datetime
    ok_actions: int = Field(default=0, ge=0)
    refused_actions: int = Field(default=0, ge=0)
    tool_counts: dict[str, int] = Field(default_factory=dict)
    mana_spent: int = Field(default=0, ge=0)
    key_moments: list[KeyMoment] = Field(default_factory=list)
    first_spoke: str | None = None
    last_spoke: str | None = None
    journal_count: int = Field(default=0, ge=0)


@runtime_checkable
class Summarizer(Protocol):
    """Port for summarizing one god's episode facts into Markdown bullets."""

    async def summarize(self, god_id: str, facts: EpisodeFacts) -> str: ...


class TemplateSummarizer:
    """Deterministic, zero-LLM template summarizer."""

    async def summarize(self, god_id: str, facts: EpisodeFacts) -> str:
        """Render at most 5 bullet lines from `facts`."""
        del god_id
        lines: list[str] = []
        if facts.ok_actions > 0 or facts.refused_actions > 0:
            tools_sorted = sorted(
                facts.tool_counts.items(),
                key=lambda item: (-item[1], item[0]),
            )
            tools_text = ", ".join(f"{tool} x{count}" for tool, count in tools_sorted)
            lines.append(
                f"- Actions: {facts.ok_actions} ok, {facts.refused_actions} refused ({tools_text})"
            )
        if facts.mana_spent > 0:
            lines.append(f"- Mana spent: {facts.mana_spent}")
        if facts.key_moments:
            moments_text = "; ".join(
                f"Y{moment.year}: {_one_line(moment.text)}" for moment in facts.key_moments
            )
            lines.append(f"- Key moments: {moments_text}")
        if facts.first_spoke is not None:
            first = _one_line(facts.first_spoke)
            if facts.last_spoke is not None and facts.last_spoke != facts.first_spoke:
                last = _one_line(facts.last_spoke)
                lines.append(f'- Said: "{first}" ... "{last}"')
            else:
                lines.append(f'- Said: "{first}"')
        if facts.journal_count > 0:
            lines.append(f"- Journal entries: {facts.journal_count}")
        if not lines:
            lines.append("- A quiet age.")
        return "\n".join(lines)


def build_episode_facts(
    episode_dir: str | Path,
    god_id: str,
    store: JournalStore,
) -> EpisodeFacts:
    """Collect `EpisodeFacts` for `god_id` from an episode folder and `store`."""
    try:
        validated_id = check_god_id(god_id)
    except ValueError as exc:
        raise HubError(HubErrorCode.BAD_ARGS, str(exc)) from exc

    folder = Path(episode_dir)
    episode = Episode.open(folder)
    episode_id = episode.record.episode_id

    actions = _read_jsonl_lenient(folder / "decisions.jsonl", ActionRecord)
    ok_actions = 0
    refused_actions = 0
    mana_spent = 0
    raw_counts: dict[str, int] = {}
    for record in actions:
        if record.god_id != validated_id:
            continue
        if record.ok:
            ok_actions += 1
            mana_spent += record.cost
        else:
            refused_actions += 1
        raw_counts[record.tool] = raw_counts.get(record.tool, 0) + 1
    tool_counts = dict(sorted(raw_counts.items(), key=lambda item: (-item[1], item[0])))

    events = _read_jsonl_lenient(folder / "events.jsonl", Event)
    caused = [event for event in events if event.caused_by == validated_id]
    top_events = sorted(caused, key=lambda event: (-event.importance, event.seq))[:3]
    key_moments = [
        KeyMoment(
            seq=event.seq,
            year=event.year,
            text=event.text,
            importance=event.importance,
        )
        for event in top_events
    ]

    spoke_events = sorted(
        (
            event
            for event in events
            if event.type == "god_spoke" and event.caused_by == validated_id
        ),
        key=lambda event: event.seq,
    )
    spoke_texts = [_spoken_text(event) for event in spoke_events]
    first_spoke = spoke_texts[0] if spoke_texts else None
    last_spoke = spoke_texts[-1] if spoke_texts else None

    journal_count = store.count_for_episode(validated_id, episode_id)
    return EpisodeFacts(
        episode_id=episode_id,
        started_wall=episode.record.started_wall,
        ok_actions=ok_actions,
        refused_actions=refused_actions,
        tool_counts=tool_counts,
        mana_spent=mana_spent,
        key_moments=key_moments,
        first_spoke=first_spoke,
        last_spoke=last_spoke,
        journal_count=journal_count,
    )


async def summarize_episode(
    episode_dir: str | Path,
    god_id: str,
    store: JournalStore,
    summarizer: Summarizer | None = None,
) -> str:
    """Summarize `episode_dir` for `god_id` and update `<data_dir>/gods/<god_id>/summary.md`."""
    facts = await asyncio.to_thread(build_episode_facts, episode_dir, god_id, store)
    template = TemplateSummarizer()
    active = template if summarizer is None else summarizer
    try:
        summary_body = await active.summarize(god_id, facts)
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception(
            "custom journal summarizer failed for %s (%s); falling back to template",
            god_id,
            facts.episode_id,
        )
        summary_body = await template.summarize(god_id, facts)

    trimmed = _trim_summary(_escape_leading_hashes(summary_body))
    await asyncio.to_thread(
        _update_summary_file,
        store,
        god_id,
        facts.episode_id,
        facts.started_wall,
        trimmed,
    )
    return trimmed


def memory_context(god_id: str, store: JournalStore) -> str:
    """Build prompt memory context (`summary.md` + up to 10 recent journal entries)."""
    raw_summary = store.summary_text(god_id).strip()
    summary = _fit_summary_for_context(raw_summary)

    entries, _ = store.read(god_id, limit=RECENT_JOURNAL_LIMIT, offset=0)
    if not summary and not entries:
        return ""

    parts: list[str] = []
    if summary:
        parts.append(summary)
    if entries:
        journal_lines = [_format_journal_line(entry) for entry in reversed(entries)]
        parts.append("Recent journal:\n" + "\n".join(journal_lines))
    return "\n\n".join(parts)


@dataclass
class _EpisodeSection:
    episode_id: str
    date_str: str
    body: str
    sort_key: datetime


def _update_summary_file(
    store: JournalStore,
    god_id: str,
    episode_id: str,
    started_wall: datetime,
    body: str,
) -> None:
    started_utc = started_wall.astimezone(UTC)
    date_str = started_utc.strftime("%Y-%m-%d")

    with store.lock_for(god_id):
        existing_text = store.summary_text_unlocked(god_id)
        long_ago_bullets, sections = _parse_summary_md(existing_text)

        bullet_prefix = f"- {episode_id}:"
        long_ago_bullets = [b for b in long_ago_bullets if not b.startswith(bullet_prefix)]

        updated_section = _EpisodeSection(
            episode_id=episode_id,
            date_str=date_str,
            body=body,
            sort_key=started_utc,
        )
        replaced = False
        for idx, section in enumerate(sections):
            if section.episode_id == episode_id:
                sections[idx] = updated_section
                replaced = True
                break
        if not replaced:
            sections.append(updated_section)

        sections.sort(key=lambda item: (item.sort_key, item.episode_id))

        while len(sections) > MAX_EPISODE_SECTIONS:
            oldest = sections.pop(0)
            moment = _extract_first_key_moment(oldest.body)
            long_ago_bullets.append(f"- {oldest.episode_id}: {moment}")

        long_ago_bullets = _cap_long_ago(long_ago_bullets)
        rendered = _render_summary_md(long_ago_bullets, sections)
        store.write_summary_unlocked(god_id, rendered)


def _parse_summary_md(text: str) -> tuple[list[str], list[_EpisodeSection]]:
    if not text.strip():
        return [], []
    long_ago_bullets: list[str] = []
    sections: list[_EpisodeSection] = []

    current_kind: str | None = None
    current_ep_id = ""
    current_date = ""
    current_lines: list[str] = []

    def flush() -> None:
        if current_kind == "long_ago":
            for line in current_lines:
                stripped = line.strip()
                if stripped.startswith("- "):
                    long_ago_bullets.append(stripped)
        elif current_kind == "episode":
            body = "\n".join(current_lines).strip()
            sections.append(
                _EpisodeSection(
                    episode_id=current_ep_id,
                    date_str=current_date,
                    body=body,
                    sort_key=_section_sort_key(current_ep_id, current_date),
                )
            )

    for raw_line in text.split("\n"):
        line = raw_line.rstrip("\r")
        stripped = line.strip()
        if stripped == "## Long ago":
            flush()
            current_kind = "long_ago"
            current_lines = []
            continue
        match = _EPISODE_HEADING_RE.fullmatch(stripped)
        if match is not None:
            flush()
            current_kind = "episode"
            current_ep_id = match.group(1)
            current_date = match.group(2)
            current_lines = []
            continue
        if current_kind is not None:
            current_lines.append(line)

    flush()
    return long_ago_bullets, sections


def _section_sort_key(episode_id: str, date_str: str) -> datetime:
    heading_date = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=UTC)
    match = EPISODE_ID_RE.fullmatch(episode_id)
    if match is not None:
        year, month, day, hour, minute, second = (int(match.group(i)) for i in range(1, 7))
        try:
            id_dt = datetime(year, month, day, hour, minute, second, tzinfo=UTC)
        except ValueError:
            return heading_date
        if id_dt.strftime("%Y-%m-%d") == date_str:
            return id_dt
    return heading_date


def _extract_first_key_moment(section_body: str) -> str:
    for raw_line in section_body.split("\n"):
        line = raw_line.rstrip("\r").strip()
        if line.lower().startswith("- key moments:"):
            payload = line.split(":", 1)[1].strip()
            if payload:
                first = _KEY_MOMENT_SPLIT_RE.split(payload, maxsplit=1)[0].strip()
                if first:
                    return first
    match = _KEY_MOMENT_SEARCH_RE.search(section_body)
    if match is not None:
        return match.group(0).strip()
    return "a quiet age"


def _render_long_ago(bullets: list[str]) -> str:
    return "## Long ago\n\n" + "\n".join(bullets)


def _cap_long_ago(bullets: list[str]) -> list[str]:
    kept = list(bullets)
    while len(kept) > 1 and len(_render_long_ago(kept)) > LONG_AGO_MAX_CHARS:
        kept.pop(0)
    if len(kept) == 1 and len(_render_long_ago(kept)) > LONG_AGO_MAX_CHARS:
        overhead = len("## Long ago\n\n")
        allowed = max(0, LONG_AGO_MAX_CHARS - overhead)
        kept[0] = kept[0][:allowed].rstrip()
        if not kept[0]:
            return []
    return kept


def _render_summary_md(long_ago_bullets: list[str], sections: list[_EpisodeSection]) -> str:
    blocks: list[str] = []
    if long_ago_bullets:
        blocks.append(_render_long_ago(long_ago_bullets))
    for section in sections:
        heading = f"## Episode {section.episode_id} ({section.date_str})"
        if section.body:
            blocks.append(f"{heading}\n\n{section.body}")
        else:
            blocks.append(heading)
    if not blocks:
        return ""
    return "\n\n".join(blocks) + "\n"


def _fit_summary_for_context(raw_summary: str) -> str:
    if not raw_summary:
        return ""
    if len(raw_summary) <= CONTEXT_SUMMARY_MAX_CHARS:
        return raw_summary
    long_ago_bullets, sections = _parse_summary_md(raw_summary)
    if not sections and not long_ago_bullets:
        return raw_summary[:CONTEXT_SUMMARY_MAX_CHARS].rstrip()

    # Drop `## Long ago` first, then the oldest episode sections.
    del long_ago_bullets
    while sections:
        rendered = _render_summary_md([], sections).strip()
        if len(rendered) <= CONTEXT_SUMMARY_MAX_CHARS:
            return rendered
        sections.pop(0)
    return ""


def _escape_leading_hashes(text: str) -> str:
    escaped: list[str] = []
    for raw_line in text.split("\n"):
        line = raw_line.rstrip("\r")
        idx = len(line) - len(line.lstrip())
        if idx < len(line) and line[idx] == "#":
            escaped.append(f"{line[:idx]}\\{line[idx:]}")
        else:
            escaped.append(line)
    return "\n".join(escaped)


def _trim_summary(text: str) -> str:
    cleaned = text.strip()
    if len(cleaned) > SUMMARY_MAX_CHARS:
        return cleaned[:SUMMARY_MAX_CHARS].rstrip()
    return cleaned


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _spoken_text(event: Event) -> str:
    raw = event.params.get("text")
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return event.text


def _format_journal_line(entry: JournalEntry) -> str:
    text = _one_line(entry.text)
    tags = f" [{', '.join(entry.tags)}]" if entry.tags else ""
    return f"- (Y{entry.year}, {entry.episode_id}){tags} {text}"


def _read_jsonl_lenient[ModelT: ContractModel](path: Path, model: type[ModelT]) -> list[ModelT]:
    if not path.is_file():
        return []
    items: list[ModelT] = []
    warned = False
    for line_no, raw_line in enumerate(
        path.read_text(encoding="utf-8", errors="replace").split("\n"),
        start=1,
    ):
        text = raw_line.rstrip("\r").strip()
        if not text:
            continue
        try:
            items.append(model.model_validate_json(text))
        except (ValueError, ValidationError) as exc:
            if not warned:
                logger.warning("skipping invalid jsonl line %s in %s: %s", line_no, path, exc)
                warned = True
    return items
