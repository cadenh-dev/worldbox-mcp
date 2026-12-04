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


async def run(bridge: Any, ask: Callable[[str], bool]) -> list[tuple[str, bool, str]]:
    """List every meta type, read one kingdom, and walk that king's family."""
    steps: list[tuple[str, bool, str]] = []
    kingdom_page: Mapping[str, Any] | None = None

    for meta_type in META_TYPES:
        result, error = await _call(
            bridge, "aigod_meta_list", {"type": meta_type, "limit": 50, "offset": 0}
        )
        if error is not None:
            steps.append((f"aigod_meta_list {meta_type}", False, error))
            continue
        problem = _validate_list(result, meta_type)
        count = len(result["items"]) if isinstance(result, Mapping) else 0
        steps.append((f"aigod_meta_list {meta_type}", problem is None, problem or f"{count} items"))
        if meta_type == "kingdom" and problem is None and isinstance(result, Mapping):
            kingdom_page = result

    if kingdom_page is None or not kingdom_page.get("items"):
        steps.append(("aigod_meta_get", False, "no kingdom to read"))
        steps.append(("aigod_family_tree", False, "no kingdom to read"))
    else:
        kingdom = kingdom_page["items"][0]
        detail, error = await _call(
            bridge, "aigod_meta_get", {"type": "kingdom", "id": kingdom["id"]}
        )
        if error is not None:
            steps.append(("aigod_meta_get", False, error))
            king_id = None
        else:
            problem = _validate_detail(detail, "kingdom")
            steps.append(("aigod_meta_get", problem is None, problem or kingdom["name"]))
            extra = detail.get("extra") if isinstance(detail, Mapping) else None
            king_id = extra.get("king_id") if isinstance(extra, Mapping) else None

        if not _is_int(king_id):
            steps.append(("aigod_family_tree", False, "kingdom has no king_id"))
        else:
            tree, error = await _call(
                bridge, "aigod_family_tree", {"actor_id": king_id, "up": 3, "down": 2}
            )
            if error is not None:
                steps.append(("aigod_family_tree", False, error))
            else:
                problem = _validate_tree(tree, king_id)
                count = len(tree["nodes"]) if isinstance(tree, Mapping) else 0
                steps.append(("aigod_family_tree", problem is None, problem or f"{count} people"))

    missing, error = await _call(bridge, "aigod_meta_get", {"type": "kingdom", "id": _MISSING_ID})
    if missing is not None:
        steps.append(("missing kingdom", False, "expected kingdom not found"))
    else:
        steps.append(("missing kingdom", error == "BAD_ARGS", error or ""))

    names = ""
    if kingdom_page is not None:
        names = ", ".join(
            item["name"] for item in kingdom_page["items"] if isinstance(item, Mapping)
        )
    shown = names or "(none)"
    question = f"Kingdoms reported: {shown}. Do these names match the kingdoms in the game?"
    steps.append(("Compare kingdom names", ask(question), names or "(none)"))
    return steps
