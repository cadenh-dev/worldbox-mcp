"""The `snapshots` and `branch_from` tools. WP h11 item 4, CONTRACTS.md section 8.2."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fakes.fake_world import FakeWorld
from snapshots_support import (
    EPISODE_SLUG,
    WALL,
    RecordingBridge,
    StubBus,
    make_ctx,
    make_manager,
)

from aigod.contracts.common import Role
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.studio import SnapshotReason
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode
from aigod.gods.permissions import can_use
from aigod.snapshots.manager import SnapshotManager
from aigod.snapshots.store import read_snapshots
from aigod.tools._registry import ToolContext, ToolRegistry
from aigod.tools.snapshots import (
    BranchFromArgs,
    SnapshotsArgs,
    branch_from,
    register,
    snapshots,
)

SOURCE_ID = f"20261205-120000-{EPISODE_SLUG}"


def context_for(episode: Episode, bridge: RecordingBridge, manager: SnapshotManager) -> ToolContext:
    """A director's tool context whose container carries the manager."""
    container = ServiceContainer()
    container.set("snapshot_manager", manager)
    return make_ctx(episode, bridge, role=Role.director, container=container)


@pytest.mark.parametrize(
    ("name", "params"),
    [("snapshots", SnapshotsArgs), ("branch_from", BranchFromArgs)],
)
def test_both_tools_are_registered_for_the_director_and_the_human(name: str, params: type) -> None:
    registry = ToolRegistry()
    register(registry)
    spec = registry.get(name)
    assert spec.group == "snapshots"
    assert spec.params is params
    assert spec.acting is False
    assert spec.price_key is None
    assert spec.roles == frozenset({Role.director, Role.human})


@pytest.mark.parametrize(
    ("role", "allowed"),
    [
        (Role.director, True),
        (Role.human, True),
        (Role.god, False),
        (Role.narrator, False),
        (Role.observer, False),
    ],
)
def test_only_the_director_and_the_human_may_use_the_snapshots_group(
    role: Role, allowed: bool
) -> None:
    registry = ToolRegistry()
    register(registry)
    assert can_use(role, registry.get("snapshots")) is allowed
    assert can_use(role, registry.get("branch_from")) is allowed


async def test_snapshots_lists_newest_first_with_pages(
    episode: Episode, recording_bridge: RecordingBridge
) -> None:
    manager = make_manager(episodes_dir=episode.path.parent, bus=StubBus())
    for _ in range(3):
        await manager.take(episode, recording_bridge, reason=SnapshotReason.periodic)
    ctx = context_for(episode, recording_bridge, manager)

    page = await snapshots(ctx, SnapshotsArgs(limit=2))
    assert page.data["total"] == 3
    assert page.data["has_more"] is True
    assert [item["snapshot_id"] for item in page.data["snapshots"]] == ["snap-0002", "snap-0001"]

    rest = await snapshots(ctx, SnapshotsArgs(limit=2, offset=2))
    assert rest.data["has_more"] is False
    assert [item["snapshot_id"] for item in rest.data["snapshots"]] == ["snap-0000"]


async def test_snapshots_of_a_fresh_episode_are_empty(
    episode: Episode, recording_bridge: RecordingBridge
) -> None:
    manager = make_manager(episodes_dir=episode.path.parent)
    result = await snapshots(context_for(episode, recording_bridge, manager), SnapshotsArgs())
    assert result.data == {"total": 0, "offset": 0, "has_more": False, "snapshots": []}


async def test_both_tools_report_a_hub_without_snapshots(
    episode: Episode, recording_bridge: RecordingBridge
) -> None:
    ctx = make_ctx(episode, recording_bridge, role=Role.director)
    for call, args in (
        (snapshots, SnapshotsArgs()),
        (branch_from, BranchFromArgs(snapshot_id="snap-0000", slug="what-if")),
    ):
        with pytest.raises(HubError) as error:
            await call(ctx, args)
        assert error.value.code is HubErrorCode.NOT_FOUND


async def test_branch_from_loads_the_save_and_creates_a_new_episode(
    episode: Episode, recording_bridge: RecordingBridge
) -> None:
    manager = make_manager(episodes_dir=episode.path.parent, bus=StubBus())
    first = await manager.take(episode, recording_bridge, reason=SnapshotReason.periodic)
    await manager.take(episode, recording_bridge, reason=SnapshotReason.periodic)
    ctx = context_for(episode, recording_bridge, manager)

    result = await branch_from(ctx, BranchFromArgs(snapshot_id=first.snapshot_id, slug="what-if"))

    branch = Episode.open(Path(episode.path).parent / result.data["episode_id"])
    assert branch.record.state["branched_from"] == {
        "episode_id": SOURCE_ID,
        "snapshot_id": first.snapshot_id,
    }
    assert branch.record.state["branch_save_name"] == first.save_name
    assert branch.record.episode_id.endswith("-what-if")
    assert result.data["source_episode_id"] == SOURCE_ID
    assert result.data["save_name"] == first.save_name
    assert result.data["snapshot_id"] == first.snapshot_id
    assert result.data["load"]["path"] == f"/saves/{first.save_name}"
    assert result.data["restart_required"] is True
    assert result.data["episode_id"] == branch.record.episode_id


def test_branch_from_description_explains_the_restart() -> None:
    registry = ToolRegistry()
    register(registry)
    description = registry.get("branch_from").description
    assert "keeps writing to the current episode" in description
    assert "aigod serve --episode <new id>" in description


async def test_branch_from_saves_the_world_it_leaves_behind(
    episode: Episode, recording_bridge: RecordingBridge
) -> None:
    manager = make_manager(episodes_dir=episode.path.parent, bus=StubBus())
    first = await manager.take(episode, recording_bridge, reason=SnapshotReason.periodic)
    ctx = context_for(episode, recording_bridge, manager)

    await branch_from(ctx, BranchFromArgs(snapshot_id=first.snapshot_id, slug="what-if"))

    recorded = read_snapshots(episode.path)
    assert [item.reason for item in recorded] == [
        SnapshotReason.periodic,
        SnapshotReason.branch_point,
    ]
    assert recording_bridge.args_for("load_world") == [{"path": first.save_name}]
    assert recording_bridge.names()[-1] == "load_world"


async def test_branch_point_uses_the_next_slot_when_rotation_would_overwrite_source(
    episode: Episode, recording_bridge: RecordingBridge, fake_world: FakeWorld
) -> None:
    manager = make_manager(episodes_dir=episode.path.parent, keep=2)
    source = await manager.take(episode, recording_bridge, reason=SnapshotReason.manual)
    fake_world.advance(1)
    other = await manager.take(episode, recording_bridge, reason=SnapshotReason.manual)
    fake_world.advance(1)
    ctx = context_for(episode, recording_bridge, manager)

    result = await branch_from(ctx, BranchFromArgs(snapshot_id=source.snapshot_id, slug="what-if"))

    branch_point = read_snapshots(episode.path)[-1]
    # The id follows the shifted slot, so it names the save that was written (x11 item 1).
    assert branch_point.snapshot_id == "snap-0003"
    assert branch_point.save_name == other.save_name
    assert branch_point.year == 3
    assert result.data["branch_point"] == branch_point.model_dump(mode="json")
    assert recording_bridge.args_for("save_world")[-1] == {"folder": other.save_name}
    assert recording_bridge.args_for("load_world") == [{"path": source.save_name}]
    assert fake_world.year == source.year == 1


async def test_branch_from_an_overwritten_snapshot_is_rejected(
    episode: Episode, recording_bridge: RecordingBridge
) -> None:
    manager = make_manager(episodes_dir=episode.path.parent, keep=2)
    source = await manager.take(episode, recording_bridge, reason=SnapshotReason.manual)
    await manager.take(episode, recording_bridge, reason=SnapshotReason.manual)
    await manager.take(episode, recording_bridge, reason=SnapshotReason.manual)
    recording_bridge.calls.clear()
    ctx = context_for(episode, recording_bridge, manager)

    with pytest.raises(HubError, match="overwritten") as error:
        await branch_from(ctx, BranchFromArgs(snapshot_id=source.snapshot_id, slug="what-if"))
    assert error.value.code is HubErrorCode.BAD_ARGS
    assert recording_bridge.calls == []


@pytest.mark.parametrize("keep", [0, 1])
async def test_branch_from_skips_the_branch_point_with_one_slot(
    episode: Episode, recording_bridge: RecordingBridge, caplog: pytest.LogCaptureFixture, keep: int
) -> None:
    manager = make_manager(episodes_dir=episode.path.parent, keep=keep)
    source = await manager.take(episode, recording_bridge, reason=SnapshotReason.manual)
    recording_bridge.calls.clear()
    ctx = context_for(episode, recording_bridge, manager)

    result = await branch_from(ctx, BranchFromArgs(snapshot_id=source.snapshot_id, slug="what-if"))

    assert recording_bridge.names() == ["load_world"]
    assert recording_bridge.args_for("load_world") == [{"path": source.save_name}]
    assert read_snapshots(episode.path) == [source]
    assert result.data["branch_point"] is None
    assert "only one save slot" in result.data["note"]
    assert result.data["note"] in caplog.text


@pytest.mark.parametrize("slug", ["Bad", "bad_slug", "-bad", "bad--slug", " bad "])
async def test_branch_from_rejects_invalid_slug_before_bridge_calls(
    episode: Episode, recording_bridge: RecordingBridge, slug: str
) -> None:
    manager = make_manager(episodes_dir=episode.path.parent)
    source = await manager.take(episode, recording_bridge, reason=SnapshotReason.manual)
    recording_bridge.calls.clear()
    ctx = context_for(episode, recording_bridge, manager)

    with pytest.raises(HubError, match="slug") as error:
        await branch_from(ctx, BranchFromArgs(snapshot_id=source.snapshot_id, slug=slug))
    assert error.value.code is HubErrorCode.BAD_ARGS
    assert recording_bridge.calls == []


async def test_branch_from_rejects_taken_folder_before_bridge_calls(
    episode: Episode, recording_bridge: RecordingBridge
) -> None:
    manager = make_manager(episodes_dir=episode.path.parent)
    Episode.create(episode.path.parent, "what-if", now=WALL)
    source = await manager.take(episode, recording_bridge, reason=SnapshotReason.manual)
    recording_bridge.calls.clear()
    ctx = context_for(episode, recording_bridge, manager)

    with pytest.raises(HubError, match="episode already exists") as error:
        await branch_from(ctx, BranchFromArgs(snapshot_id=source.snapshot_id, slug="what-if"))
    assert error.value.code is HubErrorCode.BAD_ARGS
    assert recording_bridge.calls == []


async def test_branch_from_an_unknown_snapshot_is_not_found(
    episode: Episode, recording_bridge: RecordingBridge
) -> None:
    manager = make_manager(episodes_dir=episode.path.parent)
    ctx = context_for(episode, recording_bridge, manager)
    with pytest.raises(HubError) as error:
        await branch_from(ctx, BranchFromArgs(snapshot_id="snap-0404", slug="what-if"))
    assert error.value.code is HubErrorCode.NOT_FOUND
    assert recording_bridge.args_for("load_world") == []


async def test_a_refused_load_creates_no_episode(
    episode: Episode, recording_bridge: RecordingBridge
) -> None:
    manager = make_manager(episodes_dir=episode.path.parent, bus=StubBus())
    first = await manager.take(episode, recording_bridge, reason=SnapshotReason.periodic)
    recording_bridge.fail["load_world"] = HubError(HubErrorCode.GAME_REJECTED, "no such save")
    ctx = context_for(episode, recording_bridge, manager)
    with pytest.raises(HubError):
        await branch_from(ctx, BranchFromArgs(snapshot_id=first.snapshot_id, slug="what-if"))
    folders = [path.name for path in Path(episode.path).parent.iterdir()]
    assert folders == [episode.record.episode_id]


async def test_the_branch_episode_is_a_full_episode_folder(
    episode: Episode, recording_bridge: RecordingBridge
) -> None:
    manager = make_manager(episodes_dir=episode.path.parent, bus=StubBus())
    first = await manager.take(episode, recording_bridge, reason=SnapshotReason.periodic)
    ctx = context_for(episode, recording_bridge, manager)
    result = await branch_from(ctx, BranchFromArgs(snapshot_id=first.snapshot_id, slug="what-if"))
    folder = Path(episode.path).parent / result.data["episode_id"]
    payload = json.loads((folder / "episode.json").read_text(encoding="utf-8"))
    assert payload["state"]["branched_from"]["snapshot_id"] == first.snapshot_id
    assert (folder / "snapshots.json").read_text(encoding="utf-8") == "[]\n"
    assert (folder / "events.jsonl").is_file()
