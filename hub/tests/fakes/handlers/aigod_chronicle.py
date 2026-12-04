from typing import Any

from fakes.fake_bridge import FakeBridgeError
from fakes.fake_world import FakeWorld
from fakes.handlers.upstream_common import opt_int, reject_unknown

CAPACITY = 5000
MAX_CURSOR = 2**63 - 1


def events_since(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Reads Chronicle events after a sequence number."""
    reject_unknown(args, {"cursor", "limit", "types"})
    cursor = opt_int(args, "cursor", default=0, minimum=0, maximum=MAX_CURSOR)
    limit = opt_int(args, "limit", default=200, minimum=1, maximum=1000)
    assert cursor is not None and limit is not None
    types = args.get("types")
    if types is not None and (
        not isinstance(types, list) or any(not isinstance(item, str) for item in types)
    ):
        raise FakeBridgeError("BAD_ARGS", "types must be an array of strings")
    allowed = None if types is None else set(types)
    ring = world.event_ring
    retained = ring[-CAPACITY:]
    dropped = max(0, retained[0].seq - 1 - cursor) if retained else 0
    events = []
    scanned = cursor
    for entry in retained:
        if entry.seq <= cursor:
            continue
        scanned = entry.seq
        if allowed is None or entry.asset_id in allowed:
            events.append(entry.model_dump())
            if len(events) == limit:
                break
    return {"events": events, "next_cursor": scanned, "dropped": dropped}


HANDLERS = {"aigod_events_since": events_since}
SCHEMAS = {
    "aigod_events_since": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "cursor": {"type": "integer", "minimum": 0, "maximum": MAX_CURSOR},
            "limit": {"type": "integer", "minimum": 1, "maximum": 1000},
            "types": {"type": "array", "items": {"type": "string"}},
        },
    }
}
