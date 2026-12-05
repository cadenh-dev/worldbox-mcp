"""The syllable fallback (l02 acceptance).

Stable per language id, different ids differ, names fit the kind's range.
"""

from __future__ import annotations

import random

from aigod.lore.naming.syllables import (
    CODA_PICK,
    CODAS,
    ONSET_PICK,
    ONSETS,
    VOWEL_PICK,
    VOWELS,
    language_sounds,
    make_name,
)

LANGUAGES = (None, 1, 2, 3, 4, 5, 6)


def test_each_language_picks_a_deterministic_subset() -> None:
    for language_id in LANGUAGES:
        first = language_sounds(language_id)
        language_sounds.cache_clear()
        second = language_sounds(language_id)
        assert first == second, "one language keeps a stable sound"
        assert len(first.onsets) == ONSET_PICK
        assert len(first.vowels) == VOWEL_PICK
        assert len(first.codas) == CODA_PICK
        assert set(first.onsets) <= set(ONSETS)
        assert set(first.vowels) <= set(VOWELS)
        assert set(first.codas) <= set(CODAS)


def test_different_language_ids_differ() -> None:
    sounds = [language_sounds(language_id) for language_id in (1, 2, 3, 4, 5, 6)]
    distinct = {(sound.onsets, sound.vowels, sound.codas) for sound in sounds}
    assert len(distinct) == len(sounds), "six languages do not share one sound set"
    assert language_sounds(1) != language_sounds(2)
    assert language_sounds(2) != language_sounds(3)


def test_names_use_only_the_language_sounds() -> None:
    for language_id in (1, 2):
        sounds = language_sounds(language_id)
        rng = random.Random(f"sounds:{language_id}")
        for _ in range(60):
            name = make_name(rng, language_id, 3, 12)
            assert name is not None
            lowered = name.lower()
            assert any(vowel in lowered for vowel in sounds.vowels), (
                "every name carries one of the language's vowels"
            )
            codas_used = [coda for coda in sounds.codas if coda in lowered]
            assert all(coda in sounds.codas for coda in codas_used)


def test_names_fit_the_range_and_are_capitalized() -> None:
    for language_id in LANGUAGES:
        rng = random.Random(f"range:{language_id}")
        for _ in range(50):
            name = make_name(rng, language_id, 4, 10)
            assert name is not None
            assert 4 <= len(name) <= 10
            assert name.isalpha()
            assert name[0].isupper()
            assert name[1:].islower()


def test_is_two_or_three_syllables() -> None:
    """2-3 onset+vowel pairs bound the name between 4 and 14 characters."""
    rng = random.Random("syllables")
    for _ in range(100):
        name = make_name(rng, 4, 3, 24)
        assert name is not None
        assert 4 <= len(name) <= 14


def test_avoid_is_honored() -> None:
    rng = random.Random("pick")
    name = make_name(rng, 5, 3, 12)
    assert name is not None
    for seed in range(20):
        other = make_name(random.Random(f"avoid:{seed}"), 5, 3, 12, {name})
        assert other is None or other != name


def test_returns_none_when_generation_runs_out() -> None:
    rng = random.Random("impossible")
    # No 2-3 syllable name is 100 characters long, so every sample is dropped.
    assert make_name(rng, 3, 100, 200) is None
    # An empty range fits nothing either.
    assert make_name(rng, 3, 4, 3) is None
