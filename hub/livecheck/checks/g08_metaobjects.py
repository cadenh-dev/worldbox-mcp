"""Live check for religions, cultures, languages, clans, families, and family trees."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

WP_ID = "g08"
TITLE = "Religions, cultures, languages, clans, families"

META_TYPES = (
    "religion",
    "culture",
    "language",
    "clan",
    "family",
    "subspecies",
    "alliance",
    "army",
    "kingdom",
    "city",
)

# Facts aigod_meta_get.extra always includes for that type.
EXTRA_KEYS = {
    "kingdom": ("king_id", "capital_city_id", "culture_id", "religion_id", "language_id"),
    "city": ("kingdom_id", "leader_id"),
    "religion": ("founder_id", "founder_name"),
    "culture": ("founder_id", "founder_name"),
    "language": ("founder_id", "founder_name"),
    "clan": ("founder_id", "chief_id"),
    "family": ("founder_id_1", "founder_id_2"),
    "subspecies": ("species_id", "parent_id"),
    "army": ("kingdom_id", "captain_id"),
    "alliance": (),
}

SUMMARY_KEYS = ("type", "id", "name", "population", "created_year", "color_hex")
_MISSING_ID = 9223372036854775807
_LIST_LIMIT = 500
_SAMPLE = 10

Step = tuple[str, bool, str]


def _bridge_error_code(error: Exception) -> str | None:
    detail = getattr(error, "detail", None)
    code = detail.get("bridge_code") if isinstance(detail, Mapping) else None
    if not isinstance(code, str):
        code = getattr(error, "code", None)
    return code if isinstance(code, str) else None


def _is_int(value: object) -> bool:
    return type(value) is int


def _validate_summary(item: object, meta_type: str) -> str | None:
    if not isinstance(item, Mapping):
        return "expected an object"
    missing = [key for key in SUMMARY_KEYS if key not in item]
    if missing:
        return "missing " + ", ".join(missing)
    color = item.get("color_hex")
    invalid = [
        field
        for field, valid in (
            ("type", item.get("type") == meta_type),
            ("id", _is_int(item.get("id")) and item.get("id") >= 0),
            ("name", isinstance(item.get("name"), str) and item.get("name") != ""),
            ("population", _is_int(item.get("population")) and item.get("population") >= 0),
            ("created_year", _is_int(item.get("created_year"))),
            ("color_hex", color is None or _is_color(color)),
        )
        if not valid
    ]
    return f"invalid fields: {', '.join(invalid)}" if invalid else None


def _is_color(value: object) -> bool:
    if not isinstance(value, str) or len(value) != 7 or not value.startswith("#"):
        return False
    return all(char in "0123456789abcdefABCDEF" for char in value[1:])


def _validate_list(result: object, meta_type: str) -> str | None:
    if not isinstance(result, Mapping):
        return "expected an object"
    items = result.get("items")
    if not isinstance(items, list) or not isinstance(result.get("has_more"), bool):
        return "expected items and has_more"
    for item in items:
        if problem := _validate_summary(item, meta_type):
            return problem
    return None


def _validate_detail(result: object, meta_type: str) -> str | None:
    if problem := _validate_summary(result, meta_type):
        return problem
    assert isinstance(result, Mapping)
    traits = result.get("traits")
    extra = result.get("extra")
    if not isinstance(traits, list) or not all(isinstance(trait, str) for trait in traits):
        return "traits must be a list of strings"
    if not isinstance(extra, Mapping):
        return "extra must be an object"
    if len(extra) > 15:
        return f"extra has {len(extra)} keys"
    missing = [key for key in EXTRA_KEYS[meta_type] if key not in extra]
    if missing:
        return "extra missing " + ", ".join(missing)
    return None


def _validate_tree(result: object, actor_id: int) -> str | None:
    if not isinstance(result, Mapping):
        return "expected an object"
    nodes = result.get("nodes")
    edges = result.get("edges")
    if not isinstance(nodes, list) or not isinstance(edges, list):
        return "expected nodes and edges"
    if len(nodes) > 200:
        return f"{len(nodes)} nodes; the cap is 200"
    ids = []
    for node in nodes:
        if not isinstance(node, Mapping):
            return "a node is not an object"
        if not all(key in node for key in ("actor_id", "name", "alive", "is_king", "kingdom_id")):
            return "a node is missing a field"
        if not _is_int(node.get("actor_id")):
            return "actor_id must be an integer"
        if not isinstance(node.get("name"), str) or node.get("name") == "":
            return "name must be a non-empty string"
        if not isinstance(node.get("alive"), bool) or not isinstance(node.get("is_king"), bool):
            return "alive and is_king must be booleans"
        kingdom_id = node.get("kingdom_id")
        if kingdom_id is not None and not _is_int(kingdom_id):
            return "kingdom_id must be an integer or null"
        ids.append(node["actor_id"])
    if actor_id not in ids:
        return f"actor {actor_id} is not in the tree"
    for edge in edges:
        if not isinstance(edge, Mapping):
            return "an edge is not an object"
        if not _is_int(edge.get("parent_id")) or not _is_int(edge.get("child_id")):
            return "an edge id is not an integer"
    return None


async def _call(bridge: Any, name: str, args: dict[str, Any]) -> tuple[Any, str | None]:
    try:
        return await bridge.call(name, args), None
    except Exception as error:
        code = _bridge_error_code(error)
        return None, code or str(error)


def _check_link(
    extra: Mapping[str, Any], key: str, known: Mapping[str, set[int] | None], target: str
) -> str | None:
    """None when extra[key] is null or names an object in the `target` list."""
    value = extra.get(key)
    if value is None:
        return None
    if not _is_int(value):
        return f"{key} is not an integer or null"
    ids = known.get(target)
    if ids is not None and value not in ids:
        return f"{key} {value} is not in the {target} list"
    return None


def _check_tree_root(
    tree: object, king_id: int, kingdom_id: int, kingdoms: set[int] | None
) -> str | None:
    """The tree root is the king of the kingdom and every kingdom id is a listed kingdom."""
    if not isinstance(tree, Mapping):
        return "expected an object"
    nodes = [node for node in tree.get("nodes", []) if isinstance(node, Mapping)]
    root = next((node for node in nodes if node.get("actor_id") == king_id), None)
    if root is None:
        return f"king {king_id} is not in the tree"
    if root.get("is_king") is not True:
        return "the root is not marked is_king"
    if root.get("kingdom_id") != kingdom_id:
        return f"the root kingdom_id is {root.get('kingdom_id')}, expected {kingdom_id}"
    if kingdoms is not None:
        for node in nodes:
            node_kingdom = node.get("kingdom_id")
            if node_kingdom is not None and node_kingdom not in kingdoms:
                return (
                    f"node {node.get('actor_id')} kingdom_id {node_kingdom} is not a listed kingdom"
                )
    return None


async def _list_type(
    bridge: Any, meta_type: str, steps: list[Step]
) -> list[Mapping[str, Any]] | None:
    """List one type, add its steps, and return the items (None on a failure)."""
    result, error = await _call(
        bridge, "aigod_meta_list", {"type": meta_type, "limit": _LIST_LIMIT, "offset": 0}
    )
    if error is not None:
        steps.append((f"aigod_meta_list {meta_type}", False, error))
        return None
    problem = _validate_list(result, meta_type)
    count = len(result["items"]) if isinstance(result, Mapping) else 0
    steps.append((f"aigod_meta_list {meta_type}", problem is None, problem or f"{count} items"))
    if problem is not None:
        return None

    # limit=1 must return one item and say whether more exist.
    one, error = await _call(
        bridge, "aigod_meta_list", {"type": meta_type, "limit": 1, "offset": 0}
    )
    name = f"aigod_meta_list {meta_type} limit=1"
    if error is not None:
        steps.append((name, False, error))
    else:
        expected_more = count > 1 or bool(result["has_more"])
        got_items = one.get("items") if isinstance(one, Mapping) else None
        got_more = one.get("has_more") if isinstance(one, Mapping) else None
        ok = (
            isinstance(got_items, list)
            and len(got_items) == min(count, 1)
            and got_more is expected_more
        )
        steps.append(
            (
                name,
                ok,
                f"has_more is {got_more}, expected {expected_more}",
            )
        )
    return list(result["items"])


async def _get(
    bridge: Any, meta_type: str, object_id: int
) -> tuple[Mapping[str, Any] | None, str | None]:
    detail, error = await _call(bridge, "aigod_meta_get", {"type": meta_type, "id": object_id})
    if error is not None:
        return None, error
    problem = _validate_detail(detail, meta_type)
    if problem is not None:
        return None, problem
    assert isinstance(detail, Mapping)
    return detail, None


async def run(bridge: Any, ask: Callable[[str], bool]) -> list[Step]:
    """List every meta type, read each first item and some kingdoms, and walk a king's family."""
    steps: list[Step] = []
    items: dict[str, list[Mapping[str, Any]]] = {}
    # Ids per listed type, or None when the list was cut at the limit.
    known: dict[str, set[int] | None] = {}

    for meta_type in META_TYPES:
        listed = await _list_type(bridge, meta_type, steps)
        if listed is None:
            continue
        items[meta_type] = listed
        known[meta_type] = {item["id"] for item in listed} if len(listed) < _LIST_LIMIT else None

    # aigod_meta_get for the first item of each non-empty type: same summary as the list.
    for meta_type, listed in items.items():
        if not listed:
            continue
        first = listed[0]
        detail, error = await _get(bridge, meta_type, first["id"])
        name = f"aigod_meta_get {meta_type}"
        if error is not None:
            steps.append((name, False, error))
            continue
        assert detail is not None
        differs = [key for key in SUMMARY_KEYS if detail.get(key) != first.get(key)]
        steps.append(
            (
                name,
                not differs,
                "differs from the list in " + ", ".join(differs) if differs else first["name"],
            )
        )

    steps.extend(await _check_cities(bridge, items, known))
    steps.extend(await _check_armies(bridge, items, known, ask))
    kingdom_steps, king = await _check_kingdoms(bridge, items, known)
    steps.extend(kingdom_steps)
    steps.extend(await _check_tree(bridge, king, known))

    missing, error = await _call(bridge, "aigod_meta_get", {"type": "kingdom", "id": _MISSING_ID})
    if missing is not None:
        steps.append(("missing kingdom", False, "expected kingdom not found"))
    else:
        steps.append(("missing kingdom", error == "BAD_ARGS", error or ""))

    names = ", ".join(item["name"] for item in items.get("kingdom", []))
    shown = names or "(none)"
    question = f"Kingdoms reported: {shown}. Do these names match the kingdoms in the game?"
    steps.append(("Compare kingdom names", ask(question), names or "(none)"))
    return steps


async def _check_cities(
    bridge: Any, items: Mapping[str, list[Mapping[str, Any]]], known: Mapping[str, set[int] | None]
) -> list[Step]:
    sample = items.get("city", [])[:_SAMPLE]
    if not sample:
        return [("city kingdom_id", False, "no city to read")]
    problems = []
    for city in sample:
        detail, error = await _get(bridge, "city", city["id"])
        if error is not None or detail is None:
            problems.append(f"city {city['id']}: {error}")
            continue
        if problem := _check_link(detail["extra"], "kingdom_id", known, "kingdom"):
            problems.append(f"city {city['id']}: {problem}")
    return [
        (
            "city kingdom_id is a listed kingdom or null",
            not problems,
            "; ".join(problems) or f"{len(sample)} cities",
        )
    ]


async def _check_armies(
    bridge: Any,
    items: Mapping[str, list[Mapping[str, Any]]],
    known: Mapping[str, set[int] | None],
    ask: Callable[[str], bool],
) -> list[Step]:
    sample = items.get("army", [])[:_SAMPLE]
    if not sample:
        return []
    problems = []
    orphans = []
    for army in sample:
        detail, error = await _get(bridge, "army", army["id"])
        if error is not None or detail is None:
            problems.append(f"army {army['id']}: {error}")
            continue
        extra = detail["extra"]
        if extra.get("captain_id") is not None and extra.get("kingdom_id") is None:
            problems.append(f"army {army['id']} has a captain but no kingdom_id")
        if problem := _check_link(extra, "kingdom_id", known, "kingdom"):
            problems.append(f"army {army['id']}: {problem}")
        if extra.get("captain_id") is None and extra.get("kingdom_id") is None:
            orphans.append(army["name"])
    steps = [
        (
            "army kingdom_id follows the captain or city",
            not problems,
            "; ".join(problems) or f"{len(sample)} armies",
        )
    ]
    if orphans:
        question = (
            "These armies report no kingdom and no captain: "
            + ", ".join(orphans)
            + ". Do all of them really have no city in the game?"
        )
        steps.append(("army with no kingdom has no city", ask(question), ", ".join(orphans)))
    return steps


async def _check_kingdoms(
    bridge: Any, items: Mapping[str, list[Mapping[str, Any]]], known: Mapping[str, set[int] | None]
) -> tuple[list[Step], tuple[int, int] | None]:
    """Read up to ten kingdoms. Returns the first (king_id, kingdom_id) found."""
    sample = items.get("kingdom", [])[:_SAMPLE]
    if not sample:
        return [("aigod_meta_get kingdom links", False, "no kingdom to read")], None
    problems = []
    king: tuple[int, int] | None = None
    for kingdom in sample:
        detail, error = await _get(bridge, "kingdom", kingdom["id"])
        if error is not None or detail is None:
            problems.append(f"kingdom {kingdom['id']}: {error}")
            continue
        extra = detail["extra"]
        for key, target in (
            ("capital_city_id", "city"),
            ("culture_id", "culture"),
            ("religion_id", "religion"),
            ("language_id", "language"),
        ):
            if problem := _check_link(extra, key, known, target):
                problems.append(f"kingdom {kingdom['id']}: {problem}")
        king_id = extra.get("king_id")
        if king is None and _is_int(king_id):
            king = (king_id, kingdom["id"])
    steps = [
        (
            "aigod_meta_get kingdom links",
            not problems,
            "; ".join(problems) or f"{len(sample)} kingdoms",
        )
    ]
    if king is None:
        steps.append(("kingdom king_id", False, "no kingdom has a king_id"))
    return steps, king


async def _check_tree(
    bridge: Any, king: tuple[int, int] | None, known: Mapping[str, set[int] | None]
) -> list[Step]:
    if king is None:
        return [("aigod_family_tree", False, "no king to walk")]
    king_id, kingdom_id = king
    tree, error = await _call(
        bridge, "aigod_family_tree", {"actor_id": king_id, "up": 3, "down": 2}
    )
    if error is not None:
        return [("aigod_family_tree", False, error)]
    problem = _validate_tree(tree, king_id)
    count = len(tree["nodes"]) if isinstance(tree, Mapping) else 0
    steps = [("aigod_family_tree", problem is None, problem or f"{count} people")]
    root_problem = _check_tree_root(tree, king_id, kingdom_id, known.get("kingdom"))
    steps.append(
        (
            "family tree root is the king of the kingdom",
            root_problem is None,
            root_problem or f"king {king_id}",
        )
    )
    return steps
