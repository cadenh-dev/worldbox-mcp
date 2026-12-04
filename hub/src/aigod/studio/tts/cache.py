"""Disk-backed LRU cache for synthesized TTS WAV files."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from collections import OrderedDict
from pathlib import Path

from aigod.contracts.errors import HubError, HubErrorCode


def make_cache_key(
    engine: str,
    voice: str,
    speed: float,
    pitch: float,
    text: str,
) -> str:
    """Compute a stable SHA-256 hex digest for `(engine, voice, speed, pitch, text)`."""
    payload = json.dumps(
        [engine, voice, round(float(speed), 6), round(float(pitch), 6), text],
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


class TtsCache:
    """Small persistent LRU cache under an episode `audio/cache/` directory."""

    def __init__(self, cache_dir: Path, *, max_entries: int = 64) -> None:
        if max_entries < 1:
            raise HubError(HubErrorCode.BAD_ARGS, "max_entries must be at least 1")
        self.cache_dir = Path(cache_dir)
        self.max_entries = max_entries
        self.hits = 0
        self.misses = 0
        self._index_path = self.cache_dir / "index.json"
        self._entries: OrderedDict[str, str] = OrderedDict()
        self._load_index()

    def __len__(self) -> int:
        return len(self._entries)

    def _load_index(self) -> None:
        if not self._index_path.is_file():
            return
        try:
            raw = json.loads(self._index_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            self._entries.clear()
            return
        if not isinstance(raw, list):
            return
        loaded: OrderedDict[str, str] = OrderedDict()
        for item in raw:
            if isinstance(item, dict):
                key = item.get("key")
                filename = item.get("file")
                if isinstance(key, str) and isinstance(filename, str):
                    if (self.cache_dir / filename).is_file():
                        loaded[key] = filename
        while len(loaded) > self.max_entries:
            _, evicted = loaded.popitem(last=False)
            (self.cache_dir / evicted).unlink(missing_ok=True)
        self._entries = loaded

    def _save_index(self) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        payload = [{"key": k, "file": v} for k, v in self._entries.items()]
        fd, tmp_name = tempfile.mkstemp(prefix=".idx_", suffix=".json", dir=self.cache_dir)
        os.close(fd)
        tmp_path = Path(tmp_name)
        try:
            tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            os.replace(tmp_path, self._index_path)
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise

    def get(
        self,
        engine: str,
        voice: str,
        speed: float,
        pitch: float,
        text: str,
    ) -> Path | None:
        """Return the cached WAV path on hit and update LRU recency, or `None` on miss."""
        key = make_cache_key(engine, voice, speed, pitch, text)
        filename = self._entries.get(key)
        if filename is None:
            self.misses += 1
            return None
        wav_path = self.cache_dir / filename
        if not wav_path.is_file():
            del self._entries[key]
            self._save_index()
            self.misses += 1
            return None
        self._entries.move_to_end(key)
        self._save_index()
        self.hits += 1
        return wav_path

    def put(
        self,
        engine: str,
        voice: str,
        speed: float,
        pitch: float,
        text: str,
        wav_path: Path,
    ) -> Path:
        """Store `wav_path` in the cache, evicting oldest entries past `max_entries`."""
        src = Path(wav_path)
        if not src.is_file():
            raise HubError(HubErrorCode.NOT_FOUND, f"cannot cache missing wav: {src}")
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        key = make_cache_key(engine, voice, speed, pitch, text)
        filename = f"{key}.wav"
        dest = self.cache_dir / filename

        if src.resolve() != dest.resolve():
            fd, tmp_name = tempfile.mkstemp(prefix=".wav_", suffix=".wav", dir=self.cache_dir)
            os.close(fd)
            tmp_path = Path(tmp_name)
            try:
                shutil.copyfile(src, tmp_path)
                os.replace(tmp_path, dest)
            except Exception:
                tmp_path.unlink(missing_ok=True)
                raise

        if key in self._entries:
            self._entries.move_to_end(key)
        else:
            self._entries[key] = filename

        while len(self._entries) > self.max_entries:
            _, evicted = self._entries.popitem(last=False)
            if evicted != filename:
                (self.cache_dir / evicted).unlink(missing_ok=True)

        self._save_index()
        return dest

    def clear(self) -> None:
        """Remove all cached WAV files and the index."""
        for filename in self._entries.values():
            (self.cache_dir / filename).unlink(missing_ok=True)
        self._entries.clear()
        self._index_path.unlink(missing_ok=True)
