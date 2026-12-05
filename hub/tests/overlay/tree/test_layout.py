"""Tests for `aigod.overlay.tree.layout`."""

from __future__ import annotations

import pytest

from aigod.overlay.tree.layout import MAX_NODES, X_SPACING, Y_SPACING, layout_family_tree


def _node(
    actor_id: int,
    name: str | None = None,
    *,
    alive: bool = True,
    is_king: bool = False,
    kingdom_id: int | None = 1,
) -> dict[str, object]:
    return {
        "actor_id": actor_id,
        "name": name or f"Actor {actor_id}",
        "alive": alive,
        "is_king": is_king,
        "kingdom_id": kingdom_id,
    }


def _edge(parent_id: int, child_id: int) -> dict[str, int]:
    return {"parent_id": parent_id, "child_id": child_id}


def test_three_generation_two_parents_per_child_generations_and_positions() -> None:
    # Grandparents: (1, 2) -> parent 5; (3, 4) -> parent 6
    # Parents: (5, 6) -> root 7
    # Root 7 + co-parent 8 -> children 10, 9 (9 < 10)
    nodes = [
        _node(1, "GP1", alive=False),
        _node(2, "GP2", alive=False),
        _node(3, "GP3", alive=False),
        _node(4, "GP4", alive=False),
        _node(5, "P1", alive=False, is_king=True),
        _node(6, "P2", alive=True),
        _node(7, "Root", alive=True, is_king=True),
        _node(8, "Spouse", alive=True),
        _node(10, "Child B", alive=True),
        _node(9, "Child A", alive=True),
    ]
    edges = [
        _edge(1, 5),
        _edge(2, 5),
        _edge(3, 6),
        _edge(4, 6),
        _edge(5, 7),
        _edge(6, 7),
        _edge(7, 9),
        _edge(8, 9),
        _edge(7, 10),
        _edge(8, 10),
    ]

    result = layout_family_tree(nodes, edges, root_id=7)
    by_id = {node.actor_id: node for node in result.nodes}

    assert result.root_id == 7
    assert result.hidden_count == 0
    assert result.generations == [-2, -1, 0, 1]

    # Generations from root = 0, parents negative, children positive.
    for aid in (1, 2, 3, 4):
        assert by_id[aid].generation == -2
        assert by_id[aid].y == -2 * Y_SPACING
    for aid in (5, 6):
        assert by_id[aid].generation == -1
        assert by_id[aid].y == -1 * Y_SPACING
    assert by_id[7].generation == 0
    assert by_id[8].generation == 0
    assert by_id[7].y == 0.0
    for aid in (9, 10):
        assert by_id[aid].generation == 1
        assert by_id[aid].y == 1 * Y_SPACING

    # Top row (-2): sorted by actor_id [1, 2, 3, 4] and spaced by X_SPACING = 220.
    row_m2 = [by_id[aid] for aid in (1, 2, 3, 4)]
    assert [node.row_index for node in row_m2] == [0, 1, 2, 3]
    assert [node.x for node in row_m2] == [-330.0, -110.0, 110.0, 330.0]
    assert row_m2[1].x - row_m2[0].x == X_SPACING

    # Row -1: 5's parents are at (-330, -110) avg -220; 6's at (110, 330) avg +220.
    assert [by_id[5].row_index, by_id[6].row_index] == [0, 1]
    assert by_id[5].x == -110.0
    assert by_id[6].x == 110.0

    # Row 0: 7 has parents [5, 6] (placed); 8 has no parents (goes after 7).
    assert [by_id[7].row_index, by_id[8].row_index] == [0, 1]
    assert by_id[7].x == -110.0
    assert by_id[8].x == 110.0

    # Row +1: siblings 9 and 10 share parents [7, 8], tie-broken by actor_id ascending.
    assert [by_id[9].row_index, by_id[10].row_index] == [0, 1]
    assert by_id[9].x == -110.0
    assert by_id[10].x == 110.0


def test_row_order_follows_parent_position_before_actor_id() -> None:
    # Parents row (-1): 10 and 20 (10 on left at -110, 20 on right at +110).
    # Children row (0): child 5 has parent 20 (+110), child 6 has parent 10 (-110).
    # Even though 5 < 6, child 6 must be placed left of child 5 because parent 10 is left of 20.
    nodes = [_node(10), _node(20), _node(5), _node(6), _node(1)]
    edges = [
        _edge(1, 10),
        _edge(1, 20),
        _edge(10, 6),
        _edge(20, 5),
    ]

    # Root at 1 -> gen 0: [1], gen 1: [10, 20], gen 2: [6, 5].
    result = layout_family_tree(nodes, edges, root_id=1)
    by_id = {node.actor_id: node for node in result.nodes}

    assert by_id[10].x < by_id[20].x
    assert by_id[6].row_index == 0
    assert by_id[5].row_index == 1
    assert by_id[6].x < by_id[5].x
    assert by_id[5].x - by_id[6].x == X_SPACING


def test_eighty_node_cut_keeps_nearest_generations() -> None:
    # Build a 4-generation tree with 100 nodes:
    # gen 0: root 1 (1 node)
    # gen -1: 10..11 (2 nodes)
    # gen +1: 100..119 (20 nodes)
    # gen -2: 200..219 (20 nodes)
    # gen +2: 300..356 (57 nodes) -> total = 1 + 2 + 20 + 20 + 57 = 100 nodes
    nodes = [_node(1)]
    edges = []

    for pid in (10, 11):
        nodes.append(_node(pid))
        edges.append(_edge(pid, 1))

    for cid in range(100, 120):
        nodes.append(_node(cid))
        edges.append(_edge(1, cid))

    for gpid in range(200, 220):
        nodes.append(_node(gpid))
        edges.append(_edge(gpid, 10 if gpid < 210 else 11))

    for gcid in range(300, 357):
        nodes.append(_node(gcid))
        edges.append(_edge(100 + (gcid % 20), gcid))

    assert len(nodes) == 100

    result = layout_family_tree(nodes, edges, root_id=1)
    assert len(result.nodes) == MAX_NODES
    assert result.hidden_count == 20

    kept_ids = {node.actor_id for node in result.nodes}
    # All |gen| <= 1 nodes (root 1, 10..11, 100..119) must be kept.
    assert 1 in kept_ids
    assert {10, 11}.issubset(kept_ids)
    assert set(range(100, 120)).issubset(kept_ids)

    # All edges must reference only kept nodes.
    for edge in result.edges:
        assert edge.parent_id in kept_ids
        assert edge.child_id in kept_ids


def test_empty_tree_returns_empty_layout() -> None:
    result = layout_family_tree([], [], root_id=1)
    assert result.nodes == []
    assert result.edges == []
    assert result.hidden_count == 0
    assert result.generations == []


def test_invalid_max_nodes_raises() -> None:
    with pytest.raises(ValueError, match="max_nodes"):
        layout_family_tree([_node(1)], [], root_id=1, max_nodes=0)
