"""Evaluate a CONTRACTS.md section 6.1 `Predicate`.

Leaves:
- `event` matches only the event being processed (no event: false).
- `stat` reads `StatsReader.latest` in a worker thread (the reader blocks).
- `year` compares the current game year (unknown year: false).
- `exists` asks the bridge (`aigod_meta_get`); answers are cached for 10 seconds.

`all` stops at the first false child, `any` at the first true child.

A leaf that cannot be answered (stats database missing, bridge down, an id that is
still a `$placeholder`) raises `HubError`. It is not silently false, because `not`
would turn false into true. Callers that evaluate on events catch the error, log it
and treat the predicate as not matched.
"""

from __future__ import annotations

import asyncio
import operator
import time
from collections.abc import Callable, Iterator
from typing import Any, Protocol

from aigod.contracts.common import MetaType
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Event
from aigod.contracts.ports import BridgePort
from aigod.contracts.rules import (
    AllLeaf,
    AnyLeaf,
    CompareOp,
    EventLeaf,
    ExistsCheck,
    ExistsLeaf,
    NotLeaf,
    Predicate,
    StatCheck,
    StatLeaf,
    YearLeaf,
)

EXISTS_CACHE_TTL_S = 10.0

_OPS: dict[CompareOp, Callable[[Any, Any], bool]] = {
    CompareOp.lt: operator.lt,
    CompareOp.le: operator.le,
    CompareOp.eq: operator.eq,
    CompareOp.ge: operator.ge,
    CompareOp.gt: operator.gt,
    CompareOp.ne: operator.ne,
}


class StatsLatest(Protocol):
    """The one `StatsReader` method this module uses. Blocking."""

    def latest(self, meta: str, id: int) -> dict[str, Any]: ...


def compare(op: CompareOp, left: Any, right: Any) -> bool:
    """Apply a contract comparison operator."""
    return _OPS[op](left, right)


def iter_leaves(predicate: Predicate) -> Iterator[Any]:
    """Every leaf (`EventLeaf`, `StatLeaf`, `YearLeaf`, `ExistsLeaf`), depth first."""
    node = predicate.root
    if isinstance(node, AllLeaf):
        for child in node.all:
            yield from iter_leaves(child)
    elif isinstance(node, AnyLeaf):
        for child in node.any:
            yield from iter_leaves(child)
    elif isinstance(node, NotLeaf):
        yield from iter_leaves(node.not_)
    else:
        yield node


def placeholder_ids(predicate: Predicate) -> list[str]:
    """String ids (`$placeholder`) left in `stat` and `exists` leaves.

    A predicate that still has one cannot be evaluated: the stats reader and the
    bridge take integer ids only.
    """
    found: list[str] = []
    for leaf in iter_leaves(predicate):
        if isinstance(leaf, StatLeaf) and not _is_int(leaf.stat.id):
            found.append(str(leaf.stat.id))
        elif isinstance(leaf, ExistsLeaf) and not _is_int(leaf.exists.id):
            found.append(str(leaf.exists.id))
    return found


class PredicateEvaluator:
    """Evaluates predicates against (new event, stats reader, current year).

    `stats` and `bridge` are optional: a leaf that needs a missing one raises
    `HubError(INTERNAL)`. `now` is a monotonic clock in seconds, injectable for tests.
    """

    def __init__(
        self,
        *,
        stats: StatsLatest | None = None,
        bridge: BridgePort | None = None,
        now: Callable[[], float] = time.monotonic,
        exists_ttl_s: float = EXISTS_CACHE_TTL_S,
    ) -> None:
        self._stats = stats
        self._bridge = bridge
        self._now = now
        self._exists_ttl_s = exists_ttl_s
        self._exists_cache: dict[tuple[str, int], tuple[float, bool]] = {}

    async def evaluate(
        self, predicate: Predicate, *, event: Event | None = None, year: int | None = None
    ) -> bool:
        """True when `predicate` holds for `event` (if any) and the current `year` (if known)."""
        return await self._node(predicate.root, event, year)

    async def _node(self, node: Any, event: Event | None, year: int | None) -> bool:
        if isinstance(node, EventLeaf):
            return event is not None and node.event.matches(event)
        if isinstance(node, YearLeaf):
            return year is not None and compare(node.year.op, year, node.year.value)
        if isinstance(node, StatLeaf):
            return await self._stat(node.stat)
        if isinstance(node, ExistsLeaf):
            return await self._exists(node.exists)
        if isinstance(node, AllLeaf):
            for child in node.all:
                if not await self._node(child.root, event, year):
                    return False
            return True
        if isinstance(node, AnyLeaf):
            for child in node.any:
                if await self._node(child.root, event, year):
                    return True
            return False
        if isinstance(node, NotLeaf):
            return not await self._node(node.not_.root, event, year)
        raise HubError(HubErrorCode.INTERNAL, "unknown predicate node")

    async def _stat(self, check: StatCheck) -> bool:
        if self._stats is None:
            raise HubError(HubErrorCode.INTERNAL, "no stats reader for a stat predicate")
        object_id = _concrete_id(check.id)
        row = await asyncio.to_thread(self._stats.latest, check.meta.value, object_id)
        value = row.get(check.field)
        if isinstance(value, bool) or not isinstance(value, int | float):
            # No row, no such column, or not a number: the stat says nothing yet.
            return False
        return compare(check.op, value, check.value)

    async def _exists(self, check: ExistsCheck) -> bool:
        if self._bridge is None:
            raise HubError(HubErrorCode.INTERNAL, "no bridge for an exists predicate")
        object_id = _concrete_id(check.id)
        key = (check.meta.value, object_id)
        cached = self._exists_cache.get(key)
        now = self._now()
        if cached is not None and now - cached[0] < self._exists_ttl_s:
            return cached[1]
        found = await self._ask_bridge(check.meta, object_id)
        self._exists_cache[key] = (self._now(), found)
        return found

    async def _ask_bridge(self, meta: MetaType, object_id: int) -> bool:
        try:
            await self._bridge.call("aigod_meta_get", {"type": meta.value, "id": object_id})
        except HubError as exc:
            # CONTRACTS 1: a missing object is BAD_ARGS "<kind> <id> not found".
            if exc.code == HubErrorCode.BAD_ARGS and exc.message.endswith("not found"):
                return False
            raise
        return True


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _concrete_id(value: int | str) -> int:
    if _is_int(value):
        return int(value)
    raise HubError(HubErrorCode.BAD_ARGS, f"id {value!r} is not resolved to an integer")
