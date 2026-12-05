"""Corpus collection against the fake bridge (l02 acceptance).

Same-language kingdoms, cities and leaders are collected, other languages are
not, the bridge call caps hold, a null language means only the target
kingdom's own names, an unknown kingdom is NOT_FOUND, and a cache hit makes no
bridge calls.
"""

from __future__ import annotations

from typing import Any

import pytest
from fakes.fake_world import City, FakeWorld, Kingdom
from l02_support import RecordingBridge, set_languages

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.lore.naming import corpus as corpus_module
from aigod.lore.naming.corpus import (
    CACHE_TTL_S,
    CITY_LIST_CAP,
    CITY_READ_CAP,
    KINGDOM_LIST_CAP,
    KINGDOM_READ_CAP,
    MAX_NAMES,
    collect_corpus,
)

LANG = 10
OTHER = 20


async def test_collects_same_language_kingdoms_cities_and_leaders(
    bridge: Any, fake_world: FakeWorld
) -> None:
    set_languages(fake_world, {1: LANG, 2: LANG, 3: OTHER})
    corpus = await collect_corpus(bridge, 1, episode_id="ep-1")

    assert corpus.language_id == LANG
    # Kingdoms 1 and 2 share the language: their names, kings, cities and
    # city leaders all pool into one corpus.
    assert list(corpus.names) == [
        "Aletalda",
        "Aden",
        "Eldergrove",
        "Kael",
        "Aleta",
        "Bera",
        "Brimford",
        "Fenn",
        "Elderhold",
        "Lior",
        "Sylvanwatch",
        "Piet",
    ]


async def test_other_languages_are_not_collected(bridge: Any, fake_world: FakeWorld) -> None:
    set_languages(fake_world, {1: LANG, 2: LANG, 3: OTHER})
    corpus = await collect_corpus(bridge, 1, episode_id="ep-1")
    # Kingdom 3 speaks OTHER; kingdom 4 has no language at all.
    for foreign in (
        "Irondeep",
        "Ulric",
        "Ironhall",
        "Veda",
        "Stonegate",
        "Zane",
        "Grumhold",
        "Grumfast",
        "Redspear",
    ):
        assert foreign not in corpus.names


async def test_a_kingdom_of_another_language_gets_its_own_corpus(
    bridge: Any, fake_world: FakeWorld
) -> None:
    set_languages(fake_world, {1: LANG, 2: LANG, 3: OTHER})
    corpus = await collect_corpus(bridge, 3, episode_id="ep-1")
    assert corpus.language_id == OTHER
    assert set(corpus.names) == {"Irondeep", "Ulric", "Ironhall", "Veda", "Stonegate", "Zane"}


async def test_kingdom_read_cap_holds(bridge: Any, fake_world: FakeWorld) -> None:
    languages = {1: LANG, 3: OTHER}
    for index in range(KINGDOM_LIST_CAP - 4):
        languages[5 + index] = OTHER
        fake_world.kingdoms.append(
            Kingdom(id=5 + index, name=f"Farland {index}", race="human", created_year=1)
        )
    set_languages(fake_world, languages)

    recording = RecordingBridge(bridge)
    corpus = await collect_corpus(recording, 1, episode_id="ep-1")

    # The target read plus at most KINGDOM_READ_CAP scan reads.
    assert recording.count("aigod_meta_get", "kingdom") == KINGDOM_READ_CAP + 1
    assert recording.count("aigod_meta_list", "kingdom") * 100 <= KINGDOM_LIST_CAP
    assert not any(name.startswith("Farland") for name in corpus.names)


async def test_collection_stops_early_at_60_names(bridge: Any, fake_world: FakeWorld) -> None:
    # Only same-language kingdoms remain listed, each contributing one name.
    languages = {1: LANG}
    for kingdom in fake_world.kingdoms[1:]:
        kingdom.alive = False
    for index in range(100):
        languages[5 + index] = LANG
        fake_world.kingdoms.append(
            Kingdom(id=5 + index, name=f"Farland{index}", race="human", created_year=1)
        )
    set_languages(fake_world, languages)

    recording = RecordingBridge(bridge)
    corpus = await collect_corpus(recording, 1, episode_id="ep-1")

    assert len(corpus.names) == MAX_NAMES
    assert recording.count("aigod_meta_get", "kingdom") <= KINGDOM_READ_CAP + 1
    # Early stop: the cities were never read.
    assert recording.count("aigod_meta_get", "city") == 0
    assert "Aleta" not in corpus.names


async def test_city_read_cap_holds(bridge: Any, fake_world: FakeWorld) -> None:
    for index in range(CITY_LIST_CAP - 8):
        fake_world.cities.append(
            City(
                id=9 + index,
                name=f"Outpost {index}",
                kingdom_id=3,
                x=20,
                y=20,
                created_year=1,
            )
        )
    set_languages(fake_world, {1: LANG, 3: OTHER})

    recording = RecordingBridge(bridge)
    corpus = await collect_corpus(recording, 1, episode_id="ep-1")

    assert recording.count("aigod_meta_get", "city") == CITY_READ_CAP
    assert recording.count("aigod_meta_list", "city") * 100 <= CITY_LIST_CAP
    assert not any(name.startswith("Outpost") for name in corpus.names)
    # The same-language cities were still collected before the cap.
    assert {"Aleta", "Bera", "Brimford", "Fenn"} <= set(corpus.names)


async def test_null_language_collects_only_the_target_kingdom(
    bridge: Any, fake_world: FakeWorld
) -> None:
    set_languages(fake_world, {1: LANG, 3: OTHER})
    corpus = await collect_corpus(bridge, 4, episode_id="ep-1")
    assert corpus.language_id is None
    assert list(corpus.names) == ["Grumhold", "Fira"]


async def test_unknown_kingdom_is_not_found(bridge: Any, fake_world: FakeWorld) -> None:
    set_languages(fake_world, {1: LANG})
    with pytest.raises(HubError) as info:
        await collect_corpus(bridge, 99, episode_id="ep-1")
    assert info.value.code == HubErrorCode.NOT_FOUND
    assert info.value.message == "kingdom 99 not found"
    assert info.value.detail["bridge_code"] == "BAD_ARGS"


async def test_cache_hit_makes_no_bridge_calls(bridge: Any, fake_world: FakeWorld) -> None:
    set_languages(fake_world, {1: LANG, 2: LANG})
    recording = RecordingBridge(bridge)

    first = await collect_corpus(recording, 1, episode_id="ep-1")
    calls_after_first = len(recording.calls)
    second = await collect_corpus(recording, 1, episode_id="ep-1")
    assert len(recording.calls) == calls_after_first, "a repeat call is fully cached"
    assert second == first

    # A second kingdom of the same language pays one read (its own meta row)
    # and then shares the cached corpus.
    shared = await collect_corpus(recording, 2, episode_id="ep-1")
    assert len(recording.calls) == calls_after_first + 1
    assert shared == first

    # Another episode pays again: the cache is per episode.
    await collect_corpus(recording, 1, episode_id="ep-2")
    assert len(recording.calls) > calls_after_first + 1


async def test_null_language_cache_is_per_kingdom(bridge: Any, fake_world: FakeWorld) -> None:
    set_languages(fake_world, {1: LANG, 3: OTHER})
    recording = RecordingBridge(bridge)

    first = await collect_corpus(recording, 4, episode_id="ep-1")
    calls_after_first = len(recording.calls)
    again = await collect_corpus(recording, 4, episode_id="ep-1")
    assert len(recording.calls) == calls_after_first
    assert again == first
    # Kingdom 3 has a language; it does not share kingdom 4's null corpus.
    other = await collect_corpus(recording, 3, episode_id="ep-1")
    assert other.language_id == OTHER
    assert other.names != first.names


async def test_cache_expires_after_300_seconds(
    bridge: Any, fake_world: FakeWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    set_languages(fake_world, {1: LANG, 2: LANG})
    recording = RecordingBridge(bridge)
    now = 1000.0
    monkeypatch.setattr(corpus_module.time, "monotonic", lambda: now)

    await collect_corpus(recording, 1, episode_id="ep-1")
    calls_fresh = len(recording.calls)
    await collect_corpus(recording, 1, episode_id="ep-1")
    assert len(recording.calls) == calls_fresh

    now += CACHE_TTL_S + 1
    await collect_corpus(recording, 1, episode_id="ep-1")
    assert len(recording.calls) > calls_fresh, "an expired cache entry is rebuilt"
