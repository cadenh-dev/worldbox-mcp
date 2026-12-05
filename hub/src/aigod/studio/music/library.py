"""The user's music library under `<data_dir>/music`. WP p08 spec 2.

Tracks live in `<data_dir>/music/<mood>/*`, stingers in
`<data_dir>/music/stingers/<stinger>.*`. No music is generated or
downloaded; the user fills the folders. A missing or empty folder is fine:
the cue is still logged with `audio_path` null and `track_id` null.
"""

from __future__ import annotations

import logging
import os
import random
import time
from collections.abc import Callable
from pathlib import Path

from aigod.studio.music.moods import Mood

logger = logging.getLogger(__name__)

AUDIO_EXTENSIONS: tuple[str, ...] = (".ogg", ".mp3", ".wav", ".flac")
STINGERS_DIR = "stingers"
RESCAN_INTERVAL_S = 30.0

# Set once the absolute-path fallback has logged its warning.
_warned_absolute = False


def cue_audio_path(track: Path, episode_path: Path) -> str:
    """`Cue.audio_path` for a library file: relative to the episode folder.

    The relative path uses forward slashes (CONTRACTS.md section 5.3). When
    that fails — the file is on another drive on Windows — the absolute path
    is used and a warning is logged once.
    """
    global _warned_absolute
    try:
        relative = os.path.relpath(track, episode_path)
    except ValueError:
        if not _warned_absolute:
            logger.warning(
                "music file %s is not under the episode folder; using the absolute path",
                track,
            )
            _warned_absolute = True
        return os.path.abspath(track)
    return Path(relative).as_posix()


class MusicLibrary:
    """Lists the tracks per mood and the stingers, re-scanned at most every 30 s."""

    def __init__(
        self,
        data_dir: str | Path,
        *,
        now: Callable[[], float] = time.monotonic,
    ) -> None:
        self._root = Path(data_dir) / "music"
        self._now = now
        self._scanned_at: float | None = None
        self._tracks: dict[str, list[Path]] = {}
        self._stingers: dict[str, Path] = {}

    @property
    def root(self) -> Path:
        """`<data_dir>/music`."""
        return self._root

    def scan(self, *, force: bool = False) -> None:
        """Re-read the folders, unless the last scan is younger than 30 s."""
        if (
            not force
            and self._scanned_at is not None
            and self._now() - self._scanned_at < RESCAN_INTERVAL_S
        ):
            return
        self._scanned_at = self._now()
        self._tracks = {mood.value: self._list(self._root / mood.value) for mood in Mood}
        self._stingers = {path.stem: path for path in self._list(self._root / STINGERS_DIR)}

    def tracks(self, mood: Mood | str) -> list[Path]:
        """The sorted track files of one mood; empty when the folder is missing."""
        self.scan()
        return list(self._tracks[str(mood)])

    def stingers(self) -> list[str]:
        """The sorted stinger ids (file stems in the stingers folder)."""
        self.scan()
        return sorted(self._stingers)

    def stinger_path(self, name: str) -> Path | None:
        """The file of one stinger, or None when the folder has no such file."""
        self.scan()
        return self._stingers.get(name)

    def track_id(self, track: Path) -> str:
        """A track's id inside the library: its path under `<data_dir>/music`."""
        return track.relative_to(self._root).as_posix()

    def pick(
        self,
        mood: Mood | str,
        episode_id: str,
        n: int,
        previous: str | None = None,
    ) -> Path | None:
        """The `n`-th track for `mood`, deterministic per episode.

        The choice is `random.Random(f"{episode_id}:{mood}:{n}").choice(tracks)`,
        and never `previous` when the mood has two or more tracks. None when
        the mood has no tracks.
        """
        tracks = self.tracks(mood)
        if not tracks:
            return None
        rng = random.Random(f"{episode_id}:{mood}:{n}")
        if previous is not None and len(tracks) >= 2:
            choices = [track for track in tracks if self.track_id(track) != previous]
            if choices:
                return rng.choice(choices)
        return rng.choice(tracks)

    def _list(self, folder: Path) -> list[Path]:
        if not folder.is_dir():
            return []
        return sorted(
            (
                path
                for path in folder.iterdir()
                if path.is_file() and path.suffix.lower() in AUDIO_EXTENSIONS
            ),
            key=lambda path: path.name,
        )
