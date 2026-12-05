"""Pure layout algorithm for dynasty family trees.

Mirrored in `overlay/tree/layout.js`:
- Generations assigned from `edges` via BFS from `root_id` (`root = 0`,
  parents negative, children positive).
- If more than `max_nodes` (80) nodes exist, keep the ones closest to the root
  by generation (`abs(generation)` ascending, then `generation`, then `actor_id`).
- Rows ordered top to bottom (`min_gen` to `max_gen`). Within each row, order
  by the mean `x` of already-placed parents (nodes without placed parents go
  after parented nodes), then `actor_id` ascending.
- Coordinates: rows spaced `160` px vertically (`y = generation * 160`), columns
  centered per row and spaced `220` px horizontally.
"""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

X_SPACING = 220
Y_SPACING = 160
MAX_NODES = 80


@dataclass(frozen=True)
class LayoutNode:
    """One positioned node in the family tree."""

    actor_id: int
    name: str
    alive: bool
    is_king: bool
    kingdom_id: int | None
    generation: int
    row_index: int
    x: float
    y: float


@dataclass(frozen=True)
class LayoutEdge:
    """Parent-to-child link between two positioned nodes."""

    parent_id: int
    child_id: int


@dataclass(frozen=True)
class LayoutResult:
    """Positioned family tree plus overflow count beyond `max_nodes`."""

    root_id: int
    nodes: list[LayoutNode]
    edges: list[LayoutEdge]
    hidden_count: int
    generations: list[int]


def layout_family_tree(
    nodes: Sequence[Mapping[str, Any]],
    edges: Sequence[Mapping[str, Any]],
    root_id: int,
    *,
    max_nodes: int = MAX_NODES,
    x_spacing: int = X_SPACING,
    y_spacing: int = Y_SPACING,
) -> LayoutResult:
    """Compute generation rows and `(x, y)` positions for a family tree."""
    if max_nodes < 1:
        raise ValueError("max_nodes must be >= 1")

    node_by_id: dict[int, Mapping[str, Any]] = {}
    for raw in nodes:
        actor_id = int(raw["actor_id"])
        if actor_id not in node_by_id:
            node_by_id[actor_id] = raw

    if not node_by_id:
        return LayoutResult(
            root_id=root_id,
            nodes=[],
            edges=[],
            hidden_count=0,
            generations=[],
        )

    clean_edges, parents_of, children_of = _normalize_edges(edges, node_by_id)
    seed_id = root_id if root_id in node_by_id else next(iter(node_by_id))
    generation, reachable = _assign_generations(seed_id, node_by_id, parents_of, children_of)

    kept_ids, hidden_count = _select_kept_nodes(
        node_by_id,
        generation,
        reachable,
        max_nodes=max_nodes,
    )
    kept_edges = [
        LayoutEdge(parent_id=parent_id, child_id=child_id)
        for parent_id, child_id in clean_edges
        if parent_id in kept_ids and child_id in kept_ids
    ]

    kept_parents: dict[int, list[int]] = defaultdict(list)
    for edge in kept_edges:
        kept_parents[edge.child_id].append(edge.parent_id)

    generations = sorted({generation[actor_id] for actor_id in kept_ids})
    x_by_id: dict[int, float] = {}
    positioned: list[LayoutNode] = []

    for gen in generations:
        row_ids = [actor_id for actor_id in kept_ids if generation[actor_id] == gen]
        row_ids.sort(key=lambda actor_id: _row_sort_key(actor_id, kept_parents, x_by_id))
        count = len(row_ids)
        y = float(gen * y_spacing)
        for col, actor_id in enumerate(row_ids):
            x = (col - (count - 1) / 2.0) * x_spacing
            x_by_id[actor_id] = x
            raw = node_by_id[actor_id]
            kingdom_raw = raw.get("kingdom_id")
            kingdom_id = (
                int(kingdom_raw)
                if isinstance(kingdom_raw, int) and not isinstance(kingdom_raw, bool)
                else None
            )
            positioned.append(
                LayoutNode(
                    actor_id=actor_id,
                    name=str(raw.get("name") or actor_id),
                    alive=bool(raw.get("alive", True)),
                    is_king=bool(raw.get("is_king", False)),
                    kingdom_id=kingdom_id,
                    generation=gen,
                    row_index=col,
                    x=x,
                    y=y,
                )
            )

    return LayoutResult(
        root_id=seed_id,
        nodes=positioned,
        edges=kept_edges,
        hidden_count=hidden_count,
        generations=generations,
    )


def _normalize_edges(
    edges: Sequence[Mapping[str, Any]],
    node_by_id: Mapping[int, Mapping[str, Any]],
) -> tuple[list[tuple[int, int]], dict[int, list[int]], dict[int, list[int]]]:
    seen: set[tuple[int, int]] = set()
    clean_edges: list[tuple[int, int]] = []
    parents_of: dict[int, list[int]] = defaultdict(list)
    children_of: dict[int, list[int]] = defaultdict(list)

    for raw in edges:
        parent_id = int(raw["parent_id"])
        child_id = int(raw["child_id"])
        if parent_id == child_id:
            continue
        if parent_id not in node_by_id or child_id not in node_by_id:
            continue
        pair = (parent_id, child_id)
        if pair in seen:
            continue
        seen.add(pair)
        clean_edges.append(pair)
        parents_of[child_id].append(parent_id)
        children_of[parent_id].append(child_id)

    for parent_list in parents_of.values():
        parent_list.sort()
    for child_list in children_of.values():
        child_list.sort()
    return clean_edges, parents_of, children_of


def _assign_generations(
    seed_id: int,
    node_by_id: Mapping[int, Mapping[str, Any]],
    parents_of: Mapping[int, list[int]],
    children_of: Mapping[int, list[int]],
) -> tuple[dict[int, int], set[int]]:
    generation: dict[int, int] = {seed_id: 0}
    queue: deque[int] = deque([seed_id])
    while queue:
        current = queue.popleft()
        gen = generation[current]
        for parent_id in parents_of.get(current, ()):
            if parent_id not in generation:
                generation[parent_id] = gen - 1
                queue.append(parent_id)
        for child_id in children_of.get(current, ()):
            if child_id not in generation:
                generation[child_id] = gen + 1
                queue.append(child_id)

    reachable = set(generation.keys())
    for actor_id in node_by_id:
        if actor_id not in generation:
            generation[actor_id] = 0
    return generation, reachable


def _select_kept_nodes(
    node_by_id: Mapping[int, Mapping[str, Any]],
    generation: Mapping[int, int],
    reachable: set[int],
    *,
    max_nodes: int,
) -> tuple[set[int], int]:
    total = len(node_by_id)
    if total <= max_nodes:
        return set(node_by_id.keys()), 0

    ordered = sorted(
        node_by_id.keys(),
        key=lambda actor_id: (
            0 if actor_id in reachable else 1,
            abs(generation[actor_id]),
            generation[actor_id],
            actor_id,
        ),
    )
    kept = set(ordered[:max_nodes])
    return kept, total - len(kept)


def _row_sort_key(
    actor_id: int,
    parents_of: Mapping[int, list[int]],
    x_by_id: Mapping[int, float],
) -> tuple[int, float, int]:
    placed_parents = [
        x_by_id[parent_id] for parent_id in parents_of.get(actor_id, ()) if parent_id in x_by_id
    ]
    if not placed_parents:
        return (1, 0.0, actor_id)
    avg_x = sum(placed_parents) / len(placed_parents)
    return (0, avg_x, actor_id)
