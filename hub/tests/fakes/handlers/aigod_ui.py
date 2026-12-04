"""Main UI and map mode controls. Player preferences survive world loads."""

from fakes.fake_bridge import FakeBridgeError, require_world, suggest
from fakes.handlers.upstream_common import opt_bool, reject_unknown

LAYERS = (
    "kingdoms",
    "cities",
    "clans",
    "religions",
    "cultures",
    "subspecies",
    "families",
    "languages",
    "alliances",
    "armies",
)


def _state(world):
    require_world(world)
    if not world.age_id:
        raise FakeBridgeError("GAME_REJECTED", "no world loaded")
    return world.ext.setdefault("g11_ui", {"main_hidden": False, "active": None})


def _result(state):
    return {
        "main_hidden": state["main_hidden"],
        "layers": {name: name == state["active"] for name in LAYERS},
    }


def get_ui(world, args):
    state = _state(world)
    reject_unknown(args, set())
    return _result(state)


def set_ui(world, args):
    state = _state(world)
    reject_unknown(args, {"main_hidden", "layers"})
    hidden = opt_bool(args, "main_hidden", default=state["main_hidden"])
    layers = args.get("layers")
    if layers is None:
        layers = {}
    if not isinstance(layers, dict):
        raise FakeBridgeError("BAD_ARGS", "layers: must be an object")

    enabled = None
    for name, value in layers.items():
        if name not in LAYERS:
            raise FakeBridgeError(
                "UNKNOWN_ASSET",
                f"unknown layer '{name}'",
                did_you_mean=suggest(name[:64], list(LAYERS)) if name else [],
            )
        if not isinstance(value, bool):
            raise FakeBridgeError("BAD_ARGS", f"{name}: must be a boolean")
        if value:
            if enabled is not None:
                raise FakeBridgeError("BAD_ARGS", "layers: at most one layer may be true")
            enabled = name
    if enabled is not None or state["active"] in layers:
        state["active"] = enabled
    state["main_hidden"] = hidden
    return _result(state)


HANDLERS = {"aigod_ui_get": get_ui, "aigod_ui_set": set_ui}
SCHEMAS = {
    "aigod_ui_get": {"type": "object", "properties": {}, "additionalProperties": False},
    "aigod_ui_set": {
        "type": "object",
        "properties": {
            "main_hidden": {"type": "boolean"},
            "layers": {
                "type": "object",
                "properties": {name: {"type": "boolean"} for name in LAYERS},
                "additionalProperties": False,
            },
        },
        "additionalProperties": False,
    },
}
COMMANDS = {
    "aigod_ui_get": {"category": "read", "requires_main_thread": True},
    "aigod_ui_set": {"category": "control", "requires_main_thread": True},
}
