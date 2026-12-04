"""Tests for the disk-backed LRU TTS cache."""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from pathlib import Path

import pytest

from aigod.studio.tts import NullTts, TtsCache, get_tts_cache, make_cache_key, write_silence_wav


def test_tts_cache_hit_miss_and_key_dimensions(tmp_path: Path) -> None:
    cache_dir = tmp_path / "episodes" / "20261204-000000-test" / "audio" / "cache"
    cache = TtsCache(cache_dir, max_entries=8)

    wav1 = write_silence_wav(tmp_path / "s1.wav", 0.2)
    stored = cache.put("null", "null_default", 1.0, 0.0, "Hello mortals", wav1)
    assert stored.parent == cache_dir
    assert stored.is_file()

    # Exact hit
    hit = cache.get("null", "null_default", 1.0, 0.0, "Hello mortals")
    assert hit == stored
    assert cache.hits == 1

    # Any change in (engine, voice, speed, pitch, text, model_id) is a miss.
    assert cache.get("kokoro", "null_default", 1.0, 0.0, "Hello mortals") is None
    assert cache.get("null", "null_deep", 1.0, 0.0, "Hello mortals") is None
    assert cache.get("null", "null_default", 1.2, 0.0, "Hello mortals") is None
    assert cache.get("null", "null_default", 1.0, 2.0, "Hello mortals") is None
    assert cache.get("null", "null_default", 1.0, 0.0, "Different line") is None
    assert cache.get("null", "null_default", 1.0, 0.0, "Hello mortals", model_id="m2") is None
    assert cache.misses == 6
    assert make_cache_key("kokoro", "am_adam", 1.0, 0.0, "hi", model_id="a") != make_cache_key(
        "kokoro", "am_adam", 1.0, 0.0, "hi", model_id="b"
    )


def test_tts_cache_lru_eviction_and_reload(tmp_path: Path) -> None:
    cache_dir = tmp_path / "audio" / "cache"
    cache = TtsCache(cache_dir, max_entries=2)

    p1 = cache.put("null", "v1", 1.0, 0.0, "one", write_silence_wav(tmp_path / "1.wav", 0.1))
    p2 = cache.put("null", "v1", 1.0, 0.0, "two", write_silence_wav(tmp_path / "2.wav", 0.1))

    # Touch "one" so "two" becomes the least recently used.
    assert cache.get("null", "v1", 1.0, 0.0, "one") == p1

    p3 = cache.put("null", "v1", 1.0, 0.0, "three", write_silence_wav(tmp_path / "3.wav", 0.1))
    assert len(cache) == 2
    assert p1.is_file()
    assert not p2.is_file()
    assert p3.is_file()

    # Persists across a fresh TtsCache instance pointing at the same folder.
    reloaded = TtsCache(cache_dir, max_entries=2)
    assert reloaded.get("null", "v1", 1.0, 0.0, "one") == p1
    assert reloaded.get("null", "v1", 1.0, 0.0, "two") is None
    assert reloaded.get("null", "v1", 1.0, 0.0, "three") == p3


async def test_null_engine_uses_cache_on_repeat(tmp_path: Path) -> None:
    cache_dir = tmp_path / "episode" / "audio" / "cache"
    engine = NullTts(cache_dir=cache_dir)

    first = await engine.synthesize("By **fire** & ash!", "null_default")
    second = await engine.synthesize("By fire and ash!", "null_default")

    assert first == second
    assert first.parent == cache_dir
    assert engine.cache is not None
    assert engine.cache.misses == 1
    assert engine.cache.hits == 1
    assert not list(cache_dir.glob(".tts_raw_*"))


def test_engines_share_one_cache_per_directory(tmp_path: Path) -> None:
    cache_dir = tmp_path / "shared" / "cache"
    alias_dir = tmp_path / "shared" / "." / "cache"
    e1 = NullTts(cache_dir=cache_dir)
    e2 = NullTts(cache_dir=alias_dir)
    assert e1.cache is e2.cache
    assert get_tts_cache(cache_dir) is e1.cache


async def test_concurrent_same_key_synthesizes_once_and_keeps_index_consistent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache_dir = tmp_path / "concurrent" / "cache"
    engine = NullTts(cache_dir=cache_dir)

    synth_count = 0
    count_lock = threading.Lock()
    barrier = threading.Barrier(8)

    import aigod.studio.tts.null as null_mod

    real_write = null_mod.write_silence_wav

    def slow_write(path: Path, duration_s: float) -> Path:
        nonlocal synth_count
        with count_lock:
            synth_count += 1
        return real_write(path, duration_s)

    monkeypatch.setattr(null_mod, "write_silence_wav", slow_write)

    def run_one() -> Path:
        barrier.wait(timeout=5.0)
        return engine._run_with_cache(
            "Concurrent thunder!",
            "null_default",
            1.0,
            0.0,
            lambda dest: slow_write(dest, 0.2),
        )

    results = await asyncio.gather(*(asyncio.to_thread(run_one) for _ in range(8)))
    assert len(set(results)) == 1
    assert results[0].is_file()
    assert synth_count == 1
    assert engine.cache is not None
    assert engine.cache.misses == 1
    assert engine.cache.hits == 7

    index_data = json.loads((cache_dir / "index.json").read_text(encoding="utf-8"))
    assert len(index_data) == 1
    assert index_data[0]["file"] == results[0].name

    reloaded = TtsCache(cache_dir)
    assert len(reloaded) == 1
    assert reloaded.get("null", "null_default", 1.0, 0.0, "Concurrent thunder!") == results[0]


async def test_concurrent_distinct_keys_across_two_engines_no_index_loss(tmp_path: Path) -> None:
    cache_dir = tmp_path / "multi_engine_cache"
    e1 = NullTts(cache_dir=cache_dir, max_cache_entries=32)
    e2 = NullTts(cache_dir=cache_dir, max_cache_entries=32)

    tasks = [
        (e1 if idx % 2 == 0 else e2).synthesize(f"Line number {idx}", "null_default")
        for idx in range(16)
    ]
    paths = await asyncio.gather(*tasks)
    assert len(set(paths)) == 16
    assert all(p.is_file() for p in paths)

    index_data = json.loads((cache_dir / "index.json").read_text(encoding="utf-8"))
    assert len(index_data) == 16


def test_eviction_oserror_logs_and_succeeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    cache_dir = tmp_path / "evict_err"
    cache = TtsCache(cache_dir, max_entries=1)
    p1 = cache.put("null", "v1", 1.0, 0.0, "first", write_silence_wav(tmp_path / "1.wav", 0.1))

    real_unlink = Path.unlink

    def flaky_unlink(self: Path, missing_ok: bool = False) -> None:
        if self == p1:
            raise PermissionError("file in use on Windows")
        real_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", flaky_unlink)
    with caplog.at_level(logging.WARNING):
        p2 = cache.put("null", "v1", 1.0, 0.0, "second", write_silence_wav(tmp_path / "2.wav", 0.1))

    assert p2.is_file()
    assert len(cache) == 1
    assert "failed to remove evicted TTS cache file" in caplog.text
