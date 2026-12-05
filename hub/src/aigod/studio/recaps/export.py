"""Export `exports/recap.md`, `exports/recap.json`, and `exports/recap.wav`."""

from __future__ import annotations

import json
import os
import tempfile
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from aigod.contracts.config import GodConfig, TtsConfig
from aigod.contracts.ports import TtsEngine
from aigod.core.episode import Episode
from aigod.memory.journal.store import JournalStore
from aigod.studio.characters.store import CharacterStore
from aigod.studio.recaps.facts import RecapFacts, collect_facts
from aigod.studio.recaps.script import MIN_WORDS, RecapLine, RecapWriter, build_script, count_words
from aigod.studio.recaps.voice import LineTiming, render_audio, resolve_narrator_voice
from aigod.studio.tts import create_tts_engine, wav_duration

_REPLACE_BACKOFF_S = (0.02, 0.04, 0.06, 0.08, 0.10)


@dataclass(frozen=True)
class RecapExportResult:
    """Files and metadata produced by `export_recap`."""

    md_path: Path
    json_path: Path
    wav_path: Path | None
    words: int
    duration_s: float | None
    under_target: bool
    empty_facts: bool
    facts: RecapFacts
    lines: tuple[RecapLine, ...]


def _atomic_write_text(target: Path, content: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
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


def _render_markdown(lines: Sequence[RecapLine]) -> str:
    if not lines:
        return ""
    return "\n\n".join(line.text for line in lines) + "\n"


def _render_json(
    *,
    episode_id: str,
    words: int,
    duration_s: float | None,
    engine_name: str,
    voice_id: str,
    lines: Sequence[RecapLine],
    timings: Sequence[LineTiming] | None,
) -> str:
    line_items: list[dict[str, Any]] = []
    for idx, line in enumerate(lines):
        timing = timings[idx] if timings is not None else None
        line_items.append(
            {
                "kind": line.kind.value,
                "text": line.text,
                "start_s": round(timing.start_s, 6) if timing is not None else None,
                "end_s": round(timing.end_s, 6) if timing is not None else None,
            }
        )
    payload = {
        "source_episode_id": episode_id,
        "words": words,
        "duration_s": round(duration_s, 6) if duration_s is not None else None,
        "voice": {
            "engine": engine_name,
            "voice_id": voice_id,
        },
        "lines": line_items,
    }
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"


async def export_recap(
    episode: Episode,
    *,
    characters: CharacterStore,
    journals: JournalStore,
    tts_config: TtsConfig,
    gods: Sequence[GodConfig] | None = None,
    writer: RecapWriter | None = None,
    engine: TtsEngine | None = None,
    engine_override: str | None = None,
    no_audio: bool = False,
) -> RecapExportResult:
    """Collect facts, write script, optionally synthesize audio, and write exports."""
    facts = collect_facts(episode, characters, journals, gods=gods)
    lines = build_script(facts, writer=writer)
    words = count_words(lines)
    voice = resolve_narrator_voice(
        gods or (),
        characters,
        tts_config,
        engine_override=engine_override,
    )

    exports_dir = episode.path / "exports"
    md_path = exports_dir / "recap.md"
    json_path = exports_dir / "recap.json"
    wav_target = exports_dir / "recap.wav"

    timings: list[LineTiming] | None = None
    wav_path: Path | None = None
    duration_s: float | None = None
    if not no_audio:
        if engine is None:
            with tempfile.TemporaryDirectory() as tmp:
                tts_engine = create_tts_engine(
                    voice.engine, device=tts_config.device, output_dir=Path(tmp)
                )
                wav_path, timings = await render_audio(lines, tts_engine, voice, wav_target)
        else:
            wav_path, timings = await render_audio(lines, engine, voice, wav_target)
        duration_s = wav_duration(wav_path)
    else:
        # An old WAV would not match this recap, so a later edit must not use it.
        wav_target.unlink(missing_ok=True)

    _atomic_write_text(md_path, _render_markdown(lines))
    _atomic_write_text(
        json_path,
        _render_json(
            episode_id=episode.record.episode_id,
            words=words,
            duration_s=duration_s,
            engine_name=voice.engine,
            voice_id=voice.voice_id,
            lines=lines,
            timings=timings,
        ),
    )

    empty_facts = len(facts.highlights) == 0 and all(
        god.summary_bullet is None for god in facts.gods
    )
    return RecapExportResult(
        md_path=md_path,
        json_path=json_path,
        wav_path=wav_path,
        words=words,
        duration_s=duration_s,
        under_target=words < MIN_WORDS,
        empty_facts=empty_facts,
        facts=facts,
        lines=tuple(lines),
    )
