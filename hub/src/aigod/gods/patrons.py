"""Kingdom population from a `list_kingdoms` result.

`list_kingdoms` returns `{"items": [{"id", "units_count", ...}, ...]}`, the
upstream WorldBoxBridge shape (`ListKingdomsCommand` at ec3dbab); the fake
bridge follows it. `kingdom_population` is the only place that names the
population field.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from aigod.contracts.errors import HubError, HubErrorCode


def kingdom_population(row: Mapping[str, Any]) -> int:
    """Population of one kingdom row. The upstream field is `units_count`."""
    return int(row["units_count"])


def kingdom_sizes(result: Mapping[str, Any]) -> list[tuple[int, int]]:
    """`(kingdom id, population)` pairs, in the order `list_kingdoms` returned."""
    items = result.get("items")
    if not isinstance(items, list):
        raise HubError(HubErrorCode.INTERNAL, "list_kingdoms result has no items list")
    sizes: list[tuple[int, int]] = []
    for item in items:
        if not isinstance(item, Mapping) or "id" not in item:
            raise HubError(HubErrorCode.INTERNAL, "list_kingdoms row has no id")
        try:
            kingdom_id = int(item["id"])
            population = kingdom_population(item)
        except (KeyError, TypeError, ValueError) as exc:
            raise HubError(
                HubErrorCode.INTERNAL,
                "list_kingdoms row has no id or population",
            ) from exc
        sizes.append((kingdom_id, population))
    return sizes
