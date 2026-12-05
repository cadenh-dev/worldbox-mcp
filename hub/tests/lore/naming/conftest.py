"""Shared fixtures for the l02 naming tests.

The corpus cache is module state, so every test starts and ends with it
cleared.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from aigod.lore.naming import corpus as corpus_module
from aigod.lore.naming.syllables import language_sounds


@pytest.fixture(autouse=True)
def fresh_naming_caches() -> Iterator[None]:
    """No cached language or corpus leaks between tests."""
    corpus_module.clear_cache()
    language_sounds.cache_clear()
    yield
    corpus_module.clear_cache()
    language_sounds.cache_clear()
