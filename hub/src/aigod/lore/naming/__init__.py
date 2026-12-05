"""Name generation that fits a kingdom's language (l02).

`markov` learns from the names the world already has, `syllables` is the
fallback when the corpus is too small (under 10 names), and `corpus` gathers
one language's names through the bridge. The `suggest_names` tool
(`aigod.tools.lore_naming`) ties them together.
"""

from aigod.lore.naming.markov import LENGTH_RANGES

__all__ = ["LENGTH_RANGES"]
