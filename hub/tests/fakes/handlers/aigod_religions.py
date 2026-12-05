"""Fixed religion stats for tests that use the fake bridge."""

from __future__ import annotations

from typing import Any

from fakes.fake_bridge import require_world
from fakes.fake_world import FakeWorld
from fakes.handlers.upstream_common import not_found, opt_int, reject_unknown

COMMAND = "aigod_religion_stats"
LONG_MIN = -(2**63)
LONG_MAX = 2**63 - 1
INT_MAX = 2**31 - 1
MAX_LIMIT = 200

RELIGIONS = (
    {
        "religion_id": 3,
        "name": "Sun Faith",
        "color_hex": "#FFCC00",
        "followers": 12,
        "cities": 2,
        "kingdoms": 1,
        "temples": 2,
    },
    {
        "religion_id": 9,
        "name": "Moon Faith",
        "color_hex": None,
        "followers": 6,
        "cities": 1,
        "kingdoms": 0,
        "temples": 1,
    },
)


def aigod_religion_stats(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Lists followers, cities, kingdoms and finished temples by religion."""
    reject_unknown(args, {"religion_id", "limit", "offset"})
    require_world(world)
    religion_id = opt_int(args, "religion_id", minimum=LONG_MIN, maximum=LONG_MAX)
    limit = opt_int(args, "limit", default=50, minimum=1, maximum=MAX_LIMIT)
    offset = opt_int(args, "offset", default=0, minimum=0, maximum=INT_MAX)
    assert limit is not None and offset is not None

    if religion_id is not None:
        for religion in RELIGIONS:
            if religion["religion_id"] == religion_id:
                return {"items": [religion.copy()], "has_more": False}
        raise not_found("religion", religion_id)

    end = offset + limit
    return {
        "items": [religion.copy() for religion in RELIGIONS[offset:end]],
        "has_more": end < len(RELIGIONS),
    }


HANDLERS = {COMMAND: aigod_religion_stats}
SCHEMAS = {
    COMMAND: {
        "type": "object",
        "properties": {
            "religion_id": {"type": "integer", "minimum": LONG_MIN, "maximum": LONG_MAX},
            "limit": {"type": "integer", "minimum": 1, "maximum": MAX_LIMIT},
            "offset": {"type": "integer", "minimum": 0, "maximum": INT_MAX},
        },
        "additionalProperties": False,
    },
}
COMMANDS = {COMMAND: {"category": "read", "requires_main_thread": True}}
