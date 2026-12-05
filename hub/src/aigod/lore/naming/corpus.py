"""Collect the names of one language from the world (l02).

`collect_corpus` reads the target kingdom, then every kingdom with the same
`language_id` (their names and their kings' names), then the cities of those
kingdoms (their names and their leaders' names). Names are pooled: one
language keeps one corpus. A null `language_id` means only the target
kingdom's own names.

Bridge traffic is capped: at most 200 listed kingdoms with 60 kingdom reads,
at most 300 listed cities with 120 city reads, and collection stops early at
60 names. Actor reads are skipped on any error (a king or leader may have
died since the meta read). Results are cached per `(episode_id, language_id)`
for 300 s, so a second `suggest_names` for the same language costs no bridge
calls at all: the kingdom's language id is cached too.

The bridge rejects an unknown kingdom with `BAD_ARGS "kingdom N not found"`
(CONTRACTS.md section 1 wording); the hub reports it as `NOT_FOUND`.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.ports import BridgePort
from aigod.lore.naming.markov import clean_name

logger = logging.getLogger(__name__)

KINGDOM_LIST_CAP = 200
KINGDOM_READ_CAP = 60
CITY_LIST_CAP = 300
CITY_READ_CAP = 120
PAGE_SIZE = 100
MAX_NAMES = 60
CACHE_TTL_S = 300.0


@dataclass(frozen=True)
class Corpus:
    """The pooled names of one language."""

    language_id: int | None
    names: tuple[str, ...]


@dataclass
class _Entry:
    stored_at: float
    value: Any


# (episode_id, kingdom_id) -> language id; the target read is the only call
# needed to learn a language, so caching it makes a repeat call free.
_language_cache: dict[tuple[str, int], _Entry] = {}
# (episode_id, language id, kingdom id for a null language) -> Corpus. A null
# language has no shared corpus, so its entry is keyed per kingdom.
_corpus_cache: dict[tuple[str, int | None, int | None], _Entry] = {}


def clear_cache() -> None:
    """Drop every cached language and corpus entry."""
    _language_cache.clear()
    _corpus_cache.clear()


async def collect_corpus(bridge: BridgePort, kingdom_id: int, episode_id: str = "") -> Corpus:
    """The names that sound like `kingdom_id`'s language.

    `episode_id` keys the cache; pass the running episode's id.
    """
    now = time.monotonic()
    language = _cached(_language_cache.get((episode_id, kingdom_id)), now)
    target: dict[str, Any] | None = None
    if language is _MISS:
        target = await _read_target(bridge, kingdom_id)
        language = _optional_id(_extra(target).get("language_id"))
        _language_cache[(episode_id, kingdom_id)] = _Entry(now, language)
    key = (episode_id, language, kingdom_id if language is None else None)
    cached = _cached(_corpus_cache.get(key), now)
    if isinstance(cached, Corpus):
        return cached
    if target is None:
        target = await _read_target(bridge, kingdom_id)
    names = await _gather(bridge, target, language)
    corpus = Corpus(language_id=language, names=names)
    _corpus_cache[key] = _Entry(now, corpus)
    return corpus


async def _read_target(bridge: BridgePort, kingdom_id: int) -> dict[str, Any]:
    """The target kingdom's meta row; an unknown kingdom is `NOT_FOUND`."""
    try:
        return await bridge.call("aigod_meta_get", {"type": "kingdom", "id": kingdom_id})
    except HubError as error:
        if (
            error.code == HubErrorCode.BAD_ARGS
            and error.message == f"kingdom {kingdom_id} not found"
        ):
            raise HubError(HubErrorCode.NOT_FOUND, error.message, error.detail) from error
        raise


async def _gather(
    bridge: BridgePort, target: dict[str, Any], language: int | None
) -> tuple[str, ...]:
    """Walk kingdoms, then cities, collecting names until `MAX_NAMES`."""
    names: list[str] = []
    seen: set[str] = set()
    add: Callable[[object], None] = _adder(names, seen)
    add(target.get("name"))
    await _add_actor_name(bridge, _extra(target).get("king_id"), add)
    if language is None:
        return tuple(names[:MAX_NAMES])

    same_language = {_optional_id(target.get("id"))}
    reads = 0
    for kingdom in await _meta_list(bridge, "kingdom", KINGDOM_LIST_CAP):
        if len(names) >= MAX_NAMES:
            return tuple(names[:MAX_NAMES])
        kingdom_id = _optional_id(kingdom.get("id"))
        if kingdom_id == _optional_id(target.get("id")):
            continue
        if reads >= KINGDOM_READ_CAP:
            break
        detail = await _read_scanned_meta(bridge, "kingdom", kingdom_id)
        reads += 1
        if detail is None:
            continue
        if _optional_id(_extra(detail).get("language_id")) != language:
            continue
        same_language.add(kingdom_id)
        add(detail.get("name"))
        await _add_actor_name(bridge, _extra(detail).get("king_id"), add)

    if len(names) >= MAX_NAMES:
        return tuple(names[:MAX_NAMES])
    reads = 0
    for city in await _meta_list(bridge, "city", CITY_LIST_CAP):
        if len(names) >= MAX_NAMES:
            return tuple(names[:MAX_NAMES])
        if reads >= CITY_READ_CAP:
            break
        city_id = _optional_id(city.get("id"))
        detail = await _read_scanned_meta(bridge, "city", city_id)
        reads += 1
        if detail is None:
            continue
        if _optional_id(_extra(detail).get("kingdom_id")) not in same_language:
            continue
        add(detail.get("name"))
        await _add_actor_name(bridge, _extra(detail).get("leader_id"), add)
    return tuple(names[:MAX_NAMES])


async def _read_scanned_meta(
    bridge: BridgePort, meta_type: str, meta_id: int | None
) -> dict[str, Any] | None:
    """One meta row of the scan; a failed read is skipped, so one row loses only its names."""
    try:
        return await bridge.call("aigod_meta_get", {"type": meta_type, "id": meta_id})
    except HubError as error:
        logger.debug(
            "meta_get failed for %s %s while scanning names: %s", meta_type, meta_id, error
        )
        return None


def _adder(names: list[str], seen: set[str]) -> Callable[[object], None]:
    """Append a name once, case-insensitively, when it can train the chain."""

    def add(raw: object) -> None:
        if not isinstance(raw, str):
            return
        name = raw.strip()
        if name == "" or clean_name(name) == "" or name.lower() in seen:
            return
        seen.add(name.lower())
        names.append(name)

    return add


async def _add_actor_name(
    bridge: BridgePort, actor_id: object, add: Callable[[object], None]
) -> None:
    """Add one actor's name, skipping any error (the actor may be gone)."""
    actor = _optional_id(actor_id)
    if actor is None:
        return
    try:
        detail = await bridge.call("aigod_actor_get", {"actor_id": actor})
    except HubError:
        return
    add(detail.get("name"))


async def _meta_list(bridge: BridgePort, meta_type: str, cap: int) -> list[dict[str, Any]]:
    """List one meta type page by page, at most `cap` rows."""
    rows: list[dict[str, Any]] = []
    offset = 0
    while len(rows) < cap:
        payload = await bridge.call(
            "aigod_meta_list",
            {"type": meta_type, "limit": min(PAGE_SIZE, cap - len(rows)), "offset": offset},
        )
        page = [row for row in payload.get("items") or [] if isinstance(row, dict)]
        rows.extend(page)
        if not payload.get("has_more") or not page:
            break
        offset += len(page)
    return rows[:cap]


def _extra(detail: dict[str, Any]) -> dict[str, Any]:
    """The `extra` block of a meta result, or an empty one."""
    extra = detail.get("extra")
    return extra if isinstance(extra, dict) else {}


def _optional_id(value: object) -> int | None:
    """A non-negative integer id, or None for anything else."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if value >= 0 else None


class _Miss:
    """Sentinel for a cache miss (None is a valid language id)."""


_MISS = _Miss()


def _cached(entry: _Entry | None, now: float) -> Any:
    """The cached value, or `_MISS` when absent or older than the TTL."""
    if entry is None or now - entry.stored_at > CACHE_TTL_S:
        return _MISS
    return entry.value
