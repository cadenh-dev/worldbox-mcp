"""Tests for the disk-backed LRU TTS cache."""

from __future__ import annotations

from pathlib import Path

from aigod.studio.tts import NullTts, TtsCache, write_silence_wav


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

    # Any change in (engine, voice, speed, pitch, text) is a miss.
    assert cache.get("kokoro", "null_default", 1.0, 0.0, "Hello mortals") is None
    assert cache.get("null", "null_deep", 1.0, 0.0, "Hello mortals") is None
    assert cache.get("null", "null_default", 1.2, 0.0, "Hello mortals") is None
    assert cache.get("null", "null_default", 1.0, 2.0, "Hello mortals") is None
    assert cache.get("null", "null_default", 1.0, 0.0, "Different line") is None
    assert cache.misses == 5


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
