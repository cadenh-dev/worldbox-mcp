"""The pure Markov generator (l02 acceptance).

Deterministic per seed, inside each kind's length range, never a corpus name,
allowed characters only.
"""

from __future__ import annotations

import random
import re

from aigod.lore.naming.markov import LENGTH_RANGES, MarkovNames

CORPUS = [
    "bara",
    "bela",
    "dala",
    "kala",
    "mela",
    "nela",
    "rala",
    "sala",
    "tala",
    "vela",
    "kalandra",
    "belamora",
    "dalanthar",
    "o'ran",
]
NAME_RE = re.compile(r"[A-Za-z'-]+")


def test_deterministic_for_a_seed() -> None:
    for seed in range(12):
        min_len, max_len = LENGTH_RANGES["kingdom"]
        first = MarkovNames(CORPUS)
        second = MarkovNames(CORPUS)
        from_first = [
            first.generate(random.Random(f"k:{seed}"), min_len, max_len, set()) for _ in range(5)
        ]
        from_second = [
            second.generate(random.Random(f"k:{seed}"), min_len, max_len, set()) for _ in range(5)
        ]
        assert from_first == from_second
        assert all(name is not None for name in from_first)


def test_length_range_per_kind() -> None:
    chain = MarkovNames(CORPUS)
    for kind, (min_len, max_len) in LENGTH_RANGES.items():
        rng = random.Random(f"range:{kind}")
        for _ in range(25):
            name = chain.generate(rng, min_len, max_len, set())
            assert name is not None, f"{kind}: the corpus should always yield a name"
            assert min_len <= len(name) <= max_len, f"{kind}: {name!r} is out of range"


def test_never_returns_a_corpus_name() -> None:
    corpus_lower = {name.lower() for name in CORPUS}
    chain = MarkovNames(CORPUS)
    for kind, (min_len, max_len) in LENGTH_RANGES.items():
        rng = random.Random(f"avoid:{kind}")
        for _ in range(30):
            name = chain.generate(rng, min_len, max_len, set())
            assert name is not None
            assert name.lower() not in corpus_lower


def test_returns_none_when_generation_runs_out() -> None:
    """A corpus whose only walk cannot be returned yields None, not a repeat."""
    chain = MarkovNames(["ab"])
    # "ab" is the only walk the chain can build; no sample fits the range.
    assert chain.generate(random.Random(0), 3, 12, set()) is None
    # When the range fits it, it is a corpus name and still not returned.
    assert chain.generate(random.Random(0), 2, 2, set()) is None


def test_avoid_is_honored_case_insensitively() -> None:
    chain = MarkovNames(CORPUS)
    min_len, max_len = LENGTH_RANGES["city"]
    generated = [
        chain.generate(random.Random(f"g:{seed}"), min_len, max_len, set()) for seed in range(5)
    ]
    for name in generated:
        assert name is not None
        rng = random.Random("avoid-case")
        for _ in range(20):
            other = chain.generate(rng, min_len, max_len, {name.lower()})
            assert other is None or other.lower() != name.lower()


def test_allowed_characters_only_and_capitalized() -> None:
    chain = MarkovNames(CORPUS)
    for seed in range(25):
        rng = random.Random(f"chars:{seed}")
        name = chain.generate(rng, 3, 12, set())
        assert name is not None
        assert NAME_RE.fullmatch(name), f"{name!r} has a character that is not allowed"
        assert name[0].isupper()
        assert name[1:].islower()


def test_tiny_or_empty_corpora_generate_nothing() -> None:
    assert MarkovNames([]).generate(random.Random(0), 3, 9, set()) is None
    # Names with no allowed characters do not train the chain at all.
    chain = MarkovNames(["??", "12"])
    assert chain.generate(random.Random(0), 3, 9, set()) is None
