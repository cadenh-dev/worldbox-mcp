"""Shared lore bible storage (`data/world_bible/<section>.md` and `proposals.json`)."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import tempfile
import time
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import Field, ValidationError, field_validator

from aigod.contracts.common import (
    ContractModel,
    EpisodeId,
    GodId,
    Role,
    WallTime,
    format_wall_time,
)
from aigod.contracts.errors import HubError, HubErrorCode

logger = logging.getLogger(__name__)

SECTIONS = ("factions", "gods", "history", "places", "rules")
SECTION_CAP = 50_000
MAX_TEXT_LENGTH = 1000
MAX_OPEN_PROPOSALS = 200
MAX_PROPOSALS_PER_IDENTITY_EPISODE = 20
MAX_DECIDED_KEPT = 500
PROPOSALS_FILENAME = "proposals.json"

PROPOSAL_ID_RE = re.compile(r"^p\d{6}$")

_REPLACE_BACKOFF_S = (0.02, 0.04, 0.06, 0.08, 0.10)


class ProposalState(StrEnum):
    """Lifecycle of a lore proposal."""

    open = "open"
    accepted = "accepted"
    rejected = "rejected"


def is_section(name: object) -> bool:
    """True when `name` is one of `SECTIONS`."""
    return isinstance(name, str) and name in SECTIONS


def check_section(name: object) -> str:
    """Return `name` when it is a bible section, else raise listing the sections."""
    if isinstance(name, str) and name in SECTIONS:
        return name
    raise HubError(
        HubErrorCode.BAD_ARGS,
        f"unknown bible section {name!r}; sections: {', '.join(SECTIONS)}",
    )


def section_heading(section: str) -> str:
    """Markdown heading of a section file: `# <Section>`."""
    return f"# {section.capitalize()}"


def normalize_lore_text(text: str) -> str:
    """Strip and collapse whitespace, then escape a leading `#`."""
    collapsed = " ".join(text.split())
    if collapsed.startswith("#"):
        return "\\" + collapsed
    return collapsed


def clean_lore_text(value: object) -> str:
    """Normalize proposal text and require 1..1000 characters."""
    if not isinstance(value, str):
        raise ValueError("text must be a string")
    collapsed = normalize_lore_text(value)
    if not collapsed:
        raise ValueError(f"text must be 1..{MAX_TEXT_LENGTH} characters after cleaning")
    if len(collapsed) > MAX_TEXT_LENGTH:
        raise ValueError(f"text must be at most {MAX_TEXT_LENGTH} characters after cleaning")
    return collapsed


class Proposal(ContractModel):
    """One lore proposal in `data/world_bible/proposals.json`. CONTRACTS.md section 10."""

    proposal_id: str = Field(pattern=PROPOSAL_ID_RE.pattern)
    section: str
    text: str = Field(min_length=1, max_length=MAX_TEXT_LENGTH)
    author: GodId
    role: Role
    episode_id: EpisodeId
    year: int
    wall_time: WallTime
    state: ProposalState = ProposalState.open
    decided_by: GodId | None = None
    decided_wall: WallTime | None = None

    @field_validator("section")
    @classmethod
    def _valid_section(cls, value: str) -> str:
        if not is_section(value):
            raise ValueError(f"section must be one of: {', '.join(SECTIONS)}")
        return value

    @field_validator("text", mode="before")
    @classmethod
    def _clean_text(cls, value: Any) -> Any:
        if isinstance(value, str):
            return clean_lore_text(value)
        return value

    @field_validator("year", mode="before")
    @classmethod
    def _reject_bool_year(cls, value: Any) -> Any:
        if isinstance(value, bool):
            raise ValueError("year must be an integer")
        return value


def truncate_section_text(content: str, max_chars: int) -> tuple[str, bool]:
    """Return `(text, truncated)`: the heading plus the last `max_chars` of the body."""
    if len(content) <= max_chars:
        return content, False
    lines = content.split("\n")
    heading = lines[0]
    body = "\n".join(lines[1:])
    return f"{heading}\n{body[-max_chars:]}", True


class BibleStore:
    """Store `data/world_bible/<section>.md` files and `proposals.json`.

    One `asyncio.Lock` guards every write; file IO runs in `asyncio.to_thread`.
    Reads are plain synchronous calls: writes are atomic, so a read never sees a
    half-written file.
    """

    def __init__(self, data_dir: str | Path) -> None:
        self._data_dir = Path(data_dir)
        self._bible_dir = self._data_dir / "world_bible"
        self._write_lock = asyncio.Lock()
        self._warned_bad_proposals = False

    @property
    def data_dir(self) -> Path:
        """Root data directory."""
        return self._data_dir

    @property
    def bible_dir(self) -> Path:
        """Directory holding the section files and `proposals.json`."""
        return self._bible_dir

    @property
    def proposals_path(self) -> Path:
        """Path of `proposals.json`."""
        return self._bible_dir / PROPOSALS_FILENAME

    def section_path(self, section: str) -> Path:
        """Return `world_bible/<section>.md` after validating `section`."""
        return self._bible_dir / f"{check_section(section)}.md"

    # -- reads (synchronous) -------------------------------------------------

    def read_section(self, section: str) -> str:
        """Return the full text of `<section>.md`, or `""` when missing."""
        path = self.section_path(section)
        if not path.is_file():
            return ""
        return path.read_text(encoding="utf-8", errors="replace")

    def list_sections(self) -> list[dict[str, Any]]:
        """Index of every section: `{section, chars, updated_wall?}`."""
        index: list[dict[str, Any]] = []
        for section in SECTIONS:
            path = self.section_path(section)
            if path.is_file():
                stat = path.stat()
                index.append(
                    {
                        "section": section,
                        "chars": stat.st_size,
                        "updated_wall": format_wall_time(
                            datetime.fromtimestamp(stat.st_mtime, UTC)
                        ),
                    }
                )
            else:
                index.append({"section": section, "chars": 0})
        return index

    def read_proposals(self) -> list[Proposal]:
        """Return every stored proposal, oldest first. A torn file counts as empty."""
        path = self.proposals_path
        if not path.is_file():
            return []
        raw = path.read_text(encoding="utf-8", errors="replace").strip()
        if not raw:
            return []
        try:
            data = json.loads(raw)
        except (ValueError, json.JSONDecodeError) as exc:
            if not self._warned_bad_proposals:
                self._warned_bad_proposals = True
                logger.warning("skipping invalid proposals.json in %s: %s", path, exc)
            return []
        if not isinstance(data, list):
            return []
        proposals: list[Proposal] = []
        for item in data:
            try:
                proposals.append(Proposal.model_validate(item))
            except (ValueError, ValidationError) as exc:
                if not self._warned_bad_proposals:
                    self._warned_bad_proposals = True
                    logger.warning("skipping invalid proposal in %s: %s", path, exc)
        return proposals

    def open_proposal_count(self) -> int:
        """Number of proposals with state `open`."""
        return sum(1 for proposal in self.read_proposals() if proposal.state == ProposalState.open)

    def count_author_episode(self, author: str, episode_id: str) -> int:
        """Number of proposals by `author` in `episode_id` (any state)."""
        return sum(
            1
            for proposal in self.read_proposals()
            if proposal.author == author and proposal.episode_id == episode_id
        )

    def get_proposal(self, proposal_id: str) -> Proposal | None:
        """Return the proposal with `proposal_id`, or `None`."""
        if PROPOSAL_ID_RE.fullmatch(proposal_id) is None:
            return None
        for proposal in self.read_proposals():
            if proposal.proposal_id == proposal_id:
                return proposal
        return None

    # -- writes (async, one lock, file IO in a worker thread) ----------------

    async def append_line(self, section: str, line: str) -> None:
        """Append one line to `<section>.md`, creating the file with its heading."""
        check_section(section)
        async with self._write_lock:
            await asyncio.to_thread(self._append_lines_unlocked, section, [line])

    async def append_history_line(self, episode_id: str, line: str) -> None:
        """Append one line to `history.md` under the episode's heading (written once)."""
        async with self._write_lock:
            await asyncio.to_thread(self._append_history_unlocked, episode_id, line)

    async def propose(
        self,
        *,
        section: str,
        text: str,
        author: str,
        role: Role,
        episode_id: str,
        year: int,
        wall_time: datetime,
    ) -> Proposal:
        """Append an open proposal and return it with its assigned `proposal_id`.

        Raises `RATE_LIMITED` when 200 proposals are already open.
        """
        check_section(section)
        async with self._write_lock:
            return await asyncio.to_thread(
                self._propose_unlocked,
                section=section,
                text=text,
                author=author,
                role=role,
                episode_id=episode_id,
                year=year,
                wall_time=wall_time,
            )

    async def decide(
        self,
        proposal_id: str,
        *,
        state: ProposalState,
        decided_by: str,
        decided_wall: datetime,
        line: tuple[str, str] | None = None,
    ) -> Proposal:
        """Mark a proposal `accepted`/`rejected`, optionally appending `line` to a section.

        Unknown id → `NOT_FOUND`; already decided → `BAD_ARGS`; a full section →
        `BAD_ARGS "section full"` and the proposal stays open.
        """
        if PROPOSAL_ID_RE.fullmatch(proposal_id) is None:
            raise HubError(HubErrorCode.NOT_FOUND, f"unknown proposal: {proposal_id}")
        state = ProposalState(state)
        async with self._write_lock:
            return await asyncio.to_thread(
                self._decide_unlocked,
                proposal_id,
                state=state,
                decided_by=decided_by,
                decided_wall=decided_wall,
                line=line,
            )

    # -- unlocked internals (called with the write lock held, in a thread) ----

    def _append_lines_unlocked(self, section: str, lines: list[str]) -> None:
        path = self.section_path(section)
        content = self._read_section_file(path)
        new = self._render_append(content, section, lines)
        if len(new) > SECTION_CAP:
            raise HubError(
                HubErrorCode.BAD_ARGS,
                f"section full: {section}.md would exceed {SECTION_CAP} characters",
            )
        self._bible_dir.mkdir(parents=True, exist_ok=True)
        _atomic_write_text(path, new)

    def _append_history_unlocked(self, episode_id: str, line: str) -> None:
        heading = f"## Episode {episode_id}"
        path = self.section_path("history")
        content = self._read_section_file(path)
        lines: list[str] = []
        if re.search(rf"^{re.escape(heading)}[^\S\n]*$", content, re.MULTILINE) is None:
            lines.append(heading)
            lines.append("")
        lines.append(line)
        new = self._render_append(content, "history", lines)
        if len(new) > SECTION_CAP:
            raise HubError(
                HubErrorCode.BAD_ARGS,
                f"section full: history.md would exceed {SECTION_CAP} characters",
            )
        self._bible_dir.mkdir(parents=True, exist_ok=True)
        _atomic_write_text(path, new)

    def _render_append(self, content: str, section: str, lines: list[str]) -> str:
        if content == "":
            return f"{section_heading(section)}\n\n" + "\n".join(lines) + "\n"
        if not content.endswith("\n"):
            content += "\n"
        return content + "\n".join(lines) + "\n"

    def _propose_unlocked(
        self,
        *,
        section: str,
        text: str,
        author: str,
        role: Role,
        episode_id: str,
        year: int,
        wall_time: datetime,
    ) -> Proposal:
        proposals = self._read_proposals_file(self.proposals_path)
        open_count = sum(1 for item in proposals if item.state == ProposalState.open)
        if open_count >= MAX_OPEN_PROPOSALS:
            raise HubError(
                HubErrorCode.RATE_LIMITED,
                f"{MAX_OPEN_PROPOSALS} open bible proposals reached; wait for a decision",
            )
        author_count = sum(
            1 for item in proposals if item.author == author and item.episode_id == episode_id
        )
        if author_count >= MAX_PROPOSALS_PER_IDENTITY_EPISODE:
            raise HubError(
                HubErrorCode.RATE_LIMITED,
                f"bible proposal limit ({MAX_PROPOSALS_PER_IDENTITY_EPISODE}) reached for "
                f"{author} in episode {episode_id}",
            )
        next_number = max((int(item.proposal_id[1:]) for item in proposals), default=0) + 1
        proposal = Proposal(
            proposal_id=f"p{next_number:06d}",
            section=section,
            text=text,
            author=author,
            role=role,
            episode_id=episode_id,
            year=year,
            wall_time=wall_time,
        )
        proposals.append(proposal)
        self._write_proposals_file(proposals)
        return proposal

    def _decide_unlocked(
        self,
        proposal_id: str,
        *,
        state: ProposalState,
        decided_by: str,
        decided_wall: datetime,
        line: tuple[str, str] | None,
    ) -> Proposal:
        proposals = self._read_proposals_file(self.proposals_path)
        target = None
        for item in proposals:
            if item.proposal_id == proposal_id:
                target = item
                break
        if target is None:
            raise HubError(HubErrorCode.NOT_FOUND, f"unknown proposal: {proposal_id}")
        if target.state != ProposalState.open:
            raise HubError(
                HubErrorCode.BAD_ARGS,
                f"proposal {proposal_id} is already {target.state.value}",
            )
        if line is not None:
            self._append_lines_unlocked(line[0], [line[1]])
        updated = target.model_copy(
            update={"state": state, "decided_by": decided_by, "decided_wall": decided_wall}
        )
        proposals[proposals.index(target)] = updated
        self._write_proposals_file(proposals)
        return updated

    def _write_proposals_file(self, proposals: list[Proposal]) -> None:
        decided = [item for item in proposals if item.state != ProposalState.open]
        decided_sorted = sorted(decided, key=lambda item: (item.decided_wall, item.proposal_id))
        dropped = {item.proposal_id for item in decided_sorted[:-MAX_DECIDED_KEPT]}
        kept = [item for item in proposals if item.proposal_id not in dropped]
        self._bible_dir.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            [item.model_dump(mode="json") for item in kept], ensure_ascii=False, indent=2
        )
        _atomic_write_text(self.proposals_path, payload + "\n")

    def _read_section_file(self, path: Path) -> str:
        if not path.is_file():
            return ""
        return path.read_text(encoding="utf-8", errors="replace")

    def _read_proposals_file(self, path: Path) -> list[Proposal]:
        if not path.is_file():
            return []
        raw = path.read_text(encoding="utf-8", errors="replace").strip()
        if not raw:
            return []
        try:
            data = json.loads(raw)
        except (ValueError, json.JSONDecodeError) as exc:
            logger.warning("skipping invalid proposals.json in %s: %s", path, exc)
            return []
        if not isinstance(data, list):
            return []
        proposals: list[Proposal] = []
        for item in data:
            try:
                proposals.append(Proposal.model_validate(item))
            except (ValueError, ValidationError) as exc:
                logger.warning("skipping invalid proposal in %s: %s", path, exc)
        return proposals


def bible_context(store: BibleStore, max_chars: int = 3000) -> str:
    """Build prompt context: `rules.md`, then `gods.md`, then the tail of `history.md`.

    The result is cut to `max_chars`; `""` when the bible is empty.
    """
    chunks: list[str] = []
    for section in ("rules", "gods"):
        text = store.read_section(section).strip()
        if text:
            chunks.append(text)
    history = store.read_section("history").strip()
    if history:
        chunks.append(history[-max_chars:] if len(history) > max_chars else history)
    if not chunks:
        return ""
    context = ""
    for chunk in chunks:
        separator = "\n\n" if context else ""
        candidate = context + separator + chunk
        if len(candidate) <= max_chars:
            context = candidate
            continue
        remaining = max_chars - len(context) - len(separator)
        if remaining > 0:
            context = context + separator + chunk[:remaining]
        break
    return context


def _atomic_write_text(target: Path, content: str) -> None:
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    tmp_path = Path(tmp_name)
    try:
        try:
            handle = os.fdopen(fd, "w", encoding="utf-8", newline="\n")
        except Exception:
            os.close(fd)
            raise
        with handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        for delay in _REPLACE_BACKOFF_S:
            try:
                os.replace(tmp_path, target)
                return
            except PermissionError:
                time.sleep(delay)
        os.replace(tmp_path, target)
    finally:
        tmp_path.unlink(missing_ok=True)
