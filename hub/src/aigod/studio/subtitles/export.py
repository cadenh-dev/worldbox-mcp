"""Build an episode's subtitle exports from its cue log.

Input is `cues.closed.jsonl` when it exists, else `cues.jsonl` (the crash
fallback: an open cue then ends at the last known rec time of the log).
Only `speech` cues with non-empty text become subtitles, sorted by
`start_rec` then `cue_id`. Output is `exports/subtitles.srt` and
`exports/subtitles.vtt`, written atomically with LF line endings.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import ValidationError

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.studio import Cue, CueKind
from aigod.core.episode import Episode, JsonlReader
from aigod.studio.characters.store import CharacterStore
from aigod.studio.cues._files import atomic_write_text
from aigod.studio.subtitles import srt, vtt
from aigod.studio.subtitles.split import (
    MIN_S,
    CueSubtitles,
    enforce_gaps,
    prefix_on_own_line,
    split_cue,
)

logger = logging.getLogger(__name__)

CUES_JSONL = "cues.jsonl"
CUES_CLOSED_JSONL = "cues.closed.jsonl"
EXPORTS_DIR = "exports"
SRT_FILE = "subtitles.srt"
VTT_FILE = "subtitles.vtt"

# An open cue (no `end_rec`) lasts at least 0.06 s per character of text.
OPEN_CUE_S_PER_CHAR = 0.06

Format = Literal["srt", "vtt", "both"]


@dataclass(frozen=True)
class ExportResult:
    """What `export_episode` wrote."""

    paths: tuple[Path, ...]
    speech_cues: int
    subtitle_count: int


def read_cues(episode_path: str | Path) -> list[Cue]:
    """Every cue of the episode: `cues.closed.jsonl`, else `cues.jsonl`."""
    folder = Path(episode_path)
    closed = folder / CUES_CLOSED_JSONL
    path = closed if closed.is_file() else folder / CUES_JSONL
    if not path.is_file():
        raise HubError(HubErrorCode.NOT_FOUND, f"no cue log found in {folder}")
    try:
        return list(JsonlReader(path, Cue))
    except HubError:
        raise
    except (ValidationError, ValueError, UnicodeDecodeError) as exc:
        raise HubError(HubErrorCode.INTERNAL, f"invalid {path.name}: {exc}") from exc


def speech_cues(cues: list[Cue]) -> list[Cue]:
    """The `speech` cues with non-empty text, sorted by `start_rec` then `cue_id`."""
    selected = [
        cue
        for cue in cues
        if cue.kind == CueKind.speech and cue.text is not None and cue.text.strip() != ""
    ]
    selected.sort(key=lambda cue: (cue.start_rec, cue.cue_id))
    return selected


def last_rec_time(cues: list[Cue]) -> float:
    """The last rec time known from the log (0.0 for an empty log)."""
    latest = 0.0
    for cue in cues:
        latest = max(latest, cue.end_rec if cue.end_rec is not None else cue.start_rec)
    return latest


def cue_end_rec(cue: Cue, last_rec: float) -> float:
    """A cue's end: its `end_rec`, or an estimate for an open cue.

    An open cue lasts at least `max(MIN_S, 0.06 s x len(text))` and ends no
    earlier than `last_rec`, the last rec time known from the log.
    """
    if cue.end_rec is not None:
        return cue.end_rec
    text = cue.text or ""
    estimate = max(MIN_S, OPEN_CUE_S_PER_CHAR * len(text))
    return max(cue.start_rec + estimate, last_rec)


def speaker_name(store: CharacterStore, god_id: str | None) -> str | None:
    """The character sheet `name` for `god_id`, else `god_id`, else None."""
    if god_id is None:
        return None
    try:
        sheet = store.get(god_id)
    except HubError as exc:
        if exc.code != HubErrorCode.BAD_ARGS:
            raise
        logger.warning("character sheet for %s is invalid, using the god id: %s", god_id, exc)
        return god_id
    if sheet is not None:
        return sheet.name
    return god_id


def build_entries(
    cues: list[Cue], store: CharacterStore, *, count_speaker_prefix: bool
) -> list[CueSubtitles]:
    """Split every speech cue into subtitles.

    With `count_speaker_prefix` the speaker's `Name: ` prefix shrinks the
    first line's wrap budget (SRT); without it the text wraps at the full
    42 characters and the writer adds the prefix outside the text (VTT). A
    prefix leaving under 10 characters is not counted: the SRT writer puts it
    on its own line. Afterwards one global pass keeps every subtitle of the
    episode `GAP_S` apart (later ones shift, none drop).
    """
    last_rec = last_rec_time(cues)
    entries: list[CueSubtitles] = []
    for cue in speech_cues(cues):
        speaker = speaker_name(store, cue.god_id)
        prefix = f"{speaker}: " if count_speaker_prefix and speaker is not None else ""
        if prefix_on_own_line(prefix):
            prefix = ""
        subtitles = split_cue(
            cue.text or "",
            cue.start_rec,
            cue_end_rec(cue, last_rec),
            first_line_prefix=prefix,
        )
        entries.append(CueSubtitles(cue_id=cue.cue_id, speaker=speaker, subtitles=tuple(subtitles)))
    flat = enforce_gaps([sub for entry in entries for sub in entry.subtitles])
    result: list[CueSubtitles] = []
    offset = 0
    for entry in entries:
        size = len(entry.subtitles)
        result.append(
            CueSubtitles(
                cue_id=entry.cue_id,
                speaker=entry.speaker,
                subtitles=tuple(flat[offset : offset + size]),
            )
        )
        offset += size
    return result


def export_episode(
    episode: Episode, store: CharacterStore, formats: Format = "both"
) -> ExportResult:
    """Write the subtitle files for `episode` and return what was written.

    An episode without speech cues gets valid empty files.
    """
    cues = read_cues(episode.path)
    speech = speech_cues(cues)
    exports = episode.path / EXPORTS_DIR
    exports.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    subtitle_count = 0
    if formats in ("srt", "both"):
        entries = build_entries(cues, store, count_speaker_prefix=True)
        target = exports / SRT_FILE
        atomic_write_text(target, srt.render_srt(entries))
        paths.append(target)
        subtitle_count = max(subtitle_count, sum(len(entry.subtitles) for entry in entries))
    if formats in ("vtt", "both"):
        entries = build_entries(cues, store, count_speaker_prefix=False)
        target = exports / VTT_FILE
        atomic_write_text(target, vtt.render_vtt(entries))
        paths.append(target)
        subtitle_count = max(subtitle_count, sum(len(entry.subtitles) for entry in entries))
    return ExportResult(paths=tuple(paths), speech_cues=len(speech), subtitle_count=subtitle_count)
