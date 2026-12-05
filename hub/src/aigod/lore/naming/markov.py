"""Character-level Markov names, trained on one language's own names (l02).

The generator is pure: it takes a corpus and a `random.Random` and never
touches the bridge. Training lowercases every name and pads it with `^`
(start) and `$` (end); `generate` walks the transition table until it reaches
the end pad, then checks the sample: allowed characters only, inside the
length range, and neither a corpus name nor one of the names in `avoid`,
compared case-insensitively. At most `MAX_TRIES` samples per call; when none
pass, the answer is None.

Names of one language are pooled across kinds (kingdoms, cities, kings and
city leaders share phonology); the kind only sets the length range
(`LENGTH_RANGES`).
"""

from __future__ import annotations

import random
import string
from bisect import bisect_left
from collections.abc import Iterable

PAD = "^"
END = "$"
MAX_TRIES = 200
# A walk that never finds the end pad is dropped at this length, not truncated.
# It sits well above the longest length range.
SAMPLE_CAP = 24
ALLOWED = frozenset(string.ascii_lowercase + "'-")

# The kind only sets the length range (decisions for l02).
LENGTH_RANGES: dict[str, tuple[int, int]] = {
    "kingdom": (4, 10),
    "city": (4, 12),
    "person": (3, 9),
}


def clean_name(name: str) -> str:
    """The training form of a name: lowercase, only letters, `'` and `-`."""
    return "".join(char for char in name.strip().lower() if char in ALLOWED)


class MarkovNames:
    """A character-level Markov chain over one corpus of names."""

    def __init__(self, corpus: Iterable[str], order: int = 2) -> None:
        if order < 1:
            raise ValueError("order must be at least 1")
        self._order = order
        # Sorted so the table is deterministic across runs (set order is not).
        names = sorted({clean_name(name) for name in corpus} - {""})
        self._names = frozenset(names)
        counts: dict[str, dict[str, int]] = {}
        for name in names:
            tokens = PAD * order + name + END
            for index in range(order, len(tokens)):
                state = tokens[index - order : index]
                next_char = tokens[index]
                state_counts = counts.setdefault(state, {})
                state_counts[next_char] = state_counts.get(next_char, 0) + 1
        # Each state keeps its characters and a cumulative weight table, so
        # sampling is one `rng.random()` plus a bisect per character.
        self._table: dict[str, tuple[tuple[str, ...], tuple[float, ...]]] = {}
        for state in sorted(counts):
            chars = sorted(counts[state])
            cumulative: list[float] = []
            total = 0.0
            for char in chars:
                total += counts[state][char]
                cumulative.append(total)
            self._table[state] = (tuple(chars), tuple(cumulative))

    @property
    def corpus(self) -> frozenset[str]:
        """The cleaned, lowercased names the chain was trained on."""
        return self._names

    def generate(
        self, rng: random.Random, min_len: int, max_len: int, avoid: set[str]
    ) -> str | None:
        """One name inside the length range, or None when generation runs out.

        The name is capitalized and never a corpus name or one of `avoid`
        (compared case-insensitively).
        """
        avoid_lower = {name.strip().lower() for name in avoid}
        for _ in range(MAX_TRIES):
            sample = self._sample(rng)
            if sample is None or not min_len <= len(sample) <= max_len:
                continue
            if sample in self._names or sample in avoid_lower:
                continue
            return sample[:1].upper() + sample[1:]
        return None

    def _sample(self, rng: random.Random) -> str | None:
        """Walk the chain once; None when the walk dead-ends or runs away."""
        if not self._table:
            return None
        state = PAD * self._order
        chars: list[str] = []
        while len(chars) < SAMPLE_CAP:
            entry = self._table.get(state)
            if entry is None:
                return None
            options, cumulative = entry
            pick = rng.random() * cumulative[-1]
            index = min(bisect_left(cumulative, pick), len(options) - 1)
            next_char = options[index]
            if next_char == END:
                return "".join(chars)
            chars.append(next_char)
            state = (state + next_char)[-self._order :]
        return None
