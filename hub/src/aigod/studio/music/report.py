"""Plain-text reports for `aigod music`. WP p08 spec 4."""

from __future__ import annotations

from pathlib import Path

from aigod.contracts.studio import Cue, CueKind
from aigod.core.episode import Episode, JsonlReader
from aigod.studio.music.library import AUDIO_EXTENSIONS, STINGERS_DIR, MusicLibrary
from aigod.studio.music.moods import Mood

CUES_JSONL = "cues.jsonl"
CUES_CLOSED_JSONL = "cues.closed.jsonl"


def format_library(library: MusicLibrary) -> list[str]:
    """The library: tracks per mood and the stingers, with the folders to fill."""
    library.scan(force=True)
    extensions = "/".join(ext.lstrip(".") for ext in AUDIO_EXTENSIONS)
    lines = [f"music library: {library.root}"]
    for mood in Mood:
        tracks = library.tracks(mood)
        if tracks:
            lines.append(f"  {mood.value}: {len(tracks)} track(s)")
            lines.extend(f"    {library.track_id(track)}" for track in tracks)
        else:
            folder = library.root / mood.value
            lines.append(f"  {mood.value}: empty - put {extensions} files in {folder}")
    stingers = library.stingers()
    if stingers:
        lines.append(f"  stingers: {len(stingers)}")
        for name in stingers:
            path = library.stinger_path(name)
            lines.append(f"    {STINGERS_DIR}/{path.name}")
    else:
        folder = library.root / STINGERS_DIR
        lines.append(f"  stingers: empty - put {extensions} files in {folder}")
    return lines


def read_music_cues(episode_path: str | Path) -> list[Cue]:
    """The episode's `music` cues: `cues.closed.jsonl` when it exists, else `cues.jsonl`."""
    folder = Path(episode_path)
    name = CUES_CLOSED_JSONL if (folder / CUES_CLOSED_JSONL).is_file() else CUES_JSONL
    cues = list(JsonlReader(folder / name, Cue))
    return [cue for cue in cues if cue.kind == CueKind.music]


def format_mood_timeline(episode: Episode) -> list[str]:
    """The mood timeline from an episode's `music` cues."""
    cues = read_music_cues(episode.path)
    lines = [f"episode {episode.record.episode_id}: {len(cues)} music cue(s)"]
    for cue in cues:
        end = "-" if cue.end_rec is None else f"{cue.end_rec:g}"
        params = cue.params
        lines.append(
            f"  {cue.cue_id} start={cue.start_rec:g} end={end}"
            f" mood={params.get('mood')} track_id={params.get('track_id')}"
            f" reason_seq={params.get('reason_seq')} audio_path={cue.audio_path}"
        )
    return lines
