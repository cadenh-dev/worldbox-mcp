"""Fallback name generation from a per-language syllable table (l02).

Used when the corpus is too small for the Markov chain (under 10 names). A
language does not pick freely from the table: `language_sounds` derives a
deterministic subset from `random.Random(f"lang:{language_id}")`, so one
language keeps a stable sound across calls, seeds and episodes, and two
languages differ in what they use.

Names are 2-3 syllables (onset + vowel, the last syllable sometimes takes a
coda), inside the kind's length range, capitalized, and never in `avoid`.
"""

from __future__ import annotations

import random
from collections.abc import Collection
from dataclasses import dataclass
from functools import lru_cache

MAX_TRIES = 200
CODA_CHANCE = 0.5

# The fallback table. Every entry is ASCII letters only.
ONSETS: tuple[str, ...] = (
    "b",
    "c",
    "d",
    "f",
    "g",
    "h",
    "j",
    "k",
    "l",
    "m",
    "n",
    "p",
    "r",
    "s",
    "t",
    "v",
    "w",
    "y",
    "z",
    "br",
    "dr",
    "gr",
    "ch",
    "sh",
    "th",
    "qu",
)
VOWELS: tuple[str, ...] = (
    "a",
    "e",
    "i",
    "o",
    "u",
    "ae",
    "ai",
    "au",
    "ea",
    "ee",
    "ei",
    "ia",
    "ie",
    "io",
    "iu",
    "oa",
    "oo",
    "ou",
    "ua",
    "uo",
)
CODAS: tuple[str, ...] = (
    "b",
    "d",
    "f",
    "g",
    "l",
    "ld",
    "lm",
    "n",
    "ng",
    "r",
    "rd",
    "rn",
    "s",
    "st",
    "t",
    "th",
)
ONSET_PICK = 14
VOWEL_PICK = 10
CODA_PICK = 7


@dataclass(frozen=True)
class Sounds:
    """The subset of the syllable table one language uses."""

    onsets: tuple[str, ...]
    vowels: tuple[str, ...]
    codas: tuple[str, ...]


@lru_cache(maxsize=256)
def language_sounds(language_id: int | None) -> Sounds:
    """The deterministic syllable subset of one language id.

    A null language id (a kingdom without a language) keeps its own stable
    subset, seeded from "none".
    """
    seed = f"lang:{'none' if language_id is None else language_id}"
    rng = random.Random(seed)
    return Sounds(
        onsets=tuple(rng.sample(ONSETS, ONSET_PICK)),
        vowels=tuple(rng.sample(VOWELS, VOWEL_PICK)),
        codas=tuple(rng.sample(CODAS, CODA_PICK)),
    )


def make_name(
    rng: random.Random,
    language_id: int | None,
    min_len: int,
    max_len: int,
    avoid: Collection[str] = (),
) -> str | None:
    """One 2-3 syllable name inside the length range, or None when out of tries.

    The name is capitalized and never one of `avoid` (case-insensitively).
    """
    sounds = language_sounds(language_id)
    avoid_lower = {name.strip().lower() for name in avoid}
    for _ in range(MAX_TRIES):
        syllables = rng.choice((2, 3))
        parts: list[str] = []
        for index in range(syllables):
            parts.append(rng.choice(sounds.onsets))
            parts.append(rng.choice(sounds.vowels))
            if index == syllables - 1 and rng.random() < CODA_CHANCE:
                parts.append(rng.choice(sounds.codas))
        name = "".join(parts)
        if not min_len <= len(name) <= max_len:
            continue
        if name in avoid_lower:
            continue
        return name.capitalize()
    return None
