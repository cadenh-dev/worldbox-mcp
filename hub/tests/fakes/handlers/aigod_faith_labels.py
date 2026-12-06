"""World-scoped replacement snapshots for the x20 faith label command."""

from typing import Any

from pydantic import ValidationError

from aigod.contracts.bridge import FaithLabelsSetArgs, FaithLabelsSetResult
from fakes.fake_bridge import FakeBridgeError, require_world
from fakes.fake_world import WORLD_LOADED_ASSET_ID, FakeWorld

COMMAND = "aigod_faith_labels_set"
EXT_KEY = "faith_labels"


def _loaded_seq(world: FakeWorld) -> int:
    return max(
        (event.seq for event in world.event_ring if event.asset_id == WORLD_LOADED_ASSET_ID),
        default=0,
    )


def active_faith_labels(world: FakeWorld) -> FaithLabelsSetArgs:
    """Read a copy of the snapshot for the current fake world."""
    seq = _loaded_seq(world)
    stored_seq, snapshot = world.ext.get(EXT_KEY, (0, FaithLabelsSetArgs()))
    if seq > stored_seq or not world.world_loaded:
        snapshot = FaithLabelsSetArgs()
        world.ext[EXT_KEY] = (seq, snapshot)
    return snapshot.model_copy(deep=True)


def aigod_faith_labels_set(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    require_world(world)
    try:
        snapshot = FaithLabelsSetArgs.model_validate(args)
    except ValidationError as error:
        problem = error.errors(include_input=False)[0]
        field = ".".join(map(str, problem["loc"]))
        raise FakeBridgeError("BAD_ARGS", f"{field}: {problem['msg']}") from None

    world.ext[EXT_KEY] = (_loaded_seq(world), snapshot)
    return FaithLabelsSetResult(
        kingdoms=len(snapshot.kingdoms), religions=len(snapshot.religions)
    ).model_dump()


HANDLERS = {COMMAND: aigod_faith_labels_set}
SCHEMAS = {COMMAND: FaithLabelsSetArgs.model_json_schema()}
COMMANDS = {COMMAND: {"category": "control", "requires_main_thread": True}}
