"""Tests for deterministic keyword voice matching."""

from __future__ import annotations

from aigod.studio.tts import default_voice, list_voices, match_voice


def test_match_voice_is_deterministic() -> None:
    hint = "deep, slow, old, ancient"
    results = [match_voice(hint) for _ in range(10)]
    assert len(set(results)) == 1
    assert results[0] in list_voices("kokoro")
    assert results[0] == "am_onyx"


def test_match_voice_traits_and_accents() -> None:
    assert match_voice("british female refined noble") == "bf_emma"
    assert match_voice("british male narrator formal") == "bm_george"
    assert match_voice("young american woman bright expressive") == "af_heart"
    assert match_voice("british man formal", engine="piper") == "en_GB-alan-medium"
    assert match_voice("deep slow old", engine="null") == "null_deep"


def test_match_voice_empty_or_unmatched_falls_back_to_default() -> None:
    assert match_voice("") == default_voice("kokoro")
    assert match_voice("zzzz_unknown_token") == default_voice("kokoro")
    assert match_voice("", engine="piper") == default_voice("piper")
    assert match_voice("british male formal", engine="piper", available_voices=[]) == (
        default_voice("piper")
    )
    assert match_voice("british female", engine="kokoro", available_voices=[]) == (
        default_voice("kokoro")
    )
    assert match_voice("bright", available_voices=["custom_bright_one", "custom_two"]) == (
        "custom_bright_one"
    )
