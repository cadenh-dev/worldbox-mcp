"""Camera tools: bridge calls, camera cues, roles, OBS scenes (E5 p12 item 1)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from support import DIRECTOR_TOKEN_ENV, WALL, FakeNow, FakeObsPort, RecordingBridge, make_event

from aigod.contracts.common import Role
from aigod.contracts.config import GodConfig, GodsFile
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.logs import Via
from aigod.contracts.studio import Cue, CueKind
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode, JsonlReader
from aigod.core.testing import FixedClock
from aigod.director.auto import (
    COOLDOWN_S,
    DIRECTOR_QUIET_S,
    HUMAN_BACKOFF_S,
    AutoDirector,
)
from aigod.director.service import DIRECTOR_ACTIVITY_PORT, OBS_PORT
from aigod.gods.registry import DASHBOARD_TOKEN_ENV, GodIdentity, GodRegistry
from aigod.mcp_server.pipeline import ToolPipeline
from aigod.studio.cues.log import CueLog
from aigod.tools import ToolContext, load_all

CAMERA_TOOLS = ("camera_move", "camera_follow", "camera_fit", "ui_clean", "set_scene")
BRIDGE_TOOLS = ("camera_move", "camera_follow", "camera_fit", "ui_clean")


def identity(role: Role = Role.director, god_id: str = "chronos") -> GodIdentity:
    """One caller with `role`."""
    return GodIdentity(
        god_id=god_id,
        role=role,
        patron_kingdom_id=None,
        config=GodConfig(id=god_id, role=role, token_env=DIRECTOR_TOKEN_ENV, persona="director"),
    )


@pytest.fixture
def ctx(
    episode: Episode, clock: FixedClock, cue_log: CueLog, bridge_port: RecordingBridge
) -> ToolContext:
    """A director's tool context over the recording bridge and the cue log."""
    container = ServiceContainer()
    container.set("cue_log", cue_log)
    return ToolContext(
        god=identity(),
        container=container,
        episode=episode,
        clock=clock,
        bridge=bridge_port,
    )


async def run(name: str, ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    """Validate like the pipeline does, then call the handler."""
    spec = load_all().get(name)
    result = await spec.handler(ctx, spec.params.model_validate(args))
    return result.data


def cues_written(episode: Episode) -> list[Cue]:
    """Every cue in the episode's `cues.jsonl`."""
    return list(JsonlReader(episode.path / "cues.jsonl", Cue))


# --- registration and roles -----------------------------------------------------------------


def test_every_camera_tool_is_director_and_human_only() -> None:
    registry = load_all()
    for name in CAMERA_TOOLS:
        spec = registry.get(name)
        assert spec.group == "camera"
        assert spec.roles == frozenset({Role.director, Role.human})
        assert spec.acting is False
        assert spec.price_key is None
        assert "intent" not in spec.input_schema()["properties"]


async def test_a_god_is_refused_by_the_pipeline(
    bridge, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AIGOD_P12_GOD_TOKEN", "tok-god")
    monkeypatch.setenv(DIRECTOR_TOKEN_ENV, "tok-director")
    monkeypatch.setenv(DASHBOARD_TOKEN_ENV, "tok-human")
    gods = GodsFile(
        god=[
            GodConfig(id="ignis", role=Role.god, token_env="AIGOD_P12_GOD_TOKEN", persona="fire"),
            GodConfig(
                id="chronos", role=Role.director, token_env=DIRECTOR_TOKEN_ENV, persona="time"
            ),
        ]
    )
    registry = GodRegistry(gods)
    episode = Episode.create(tmp_path / "episodes", "camera-roles")
    container = ServiceContainer()
    container.set("god_registry", registry)
    container.set("tool_registry", load_all())
    container.set("episode", episode)
    container.set("clock", FixedClock(WALL, rec=5.0))
    container.set("bridge_port", bridge)
    pipeline = ToolPipeline(container)

    with pytest.raises(HubError) as exc_info:
        await pipeline.call(registry.get("ignis"), "camera_move", {"x": 10, "y": 10}, Via.mcp)
    assert exc_info.value.code == HubErrorCode.FORBIDDEN_ROLE

    result = await pipeline.call(
        registry.get("chronos"), "camera_move", {"x": 10, "y": 10}, Via.mcp
    )
    assert result.data["started"] is True


# --- the automatic director learns who is at the camera ---------------------------------------


@pytest.fixture
def studio(
    bridge_port: RecordingBridge,
    episode: Episode,
    clock: FixedClock,
    cue_log: CueLog,
    now: FakeNow,
    monkeypatch: pytest.MonkeyPatch,
):
    """The real pipeline over the tool registry, with the automatic director as its port."""
    monkeypatch.setenv(DIRECTOR_TOKEN_ENV, "tok-director")
    monkeypatch.setenv(DASHBOARD_TOKEN_ENV, "tok-human")
    registry = GodRegistry(
        GodsFile(
            god=[
                GodConfig(
                    id="chronos", role=Role.director, token_env=DIRECTOR_TOKEN_ENV, persona="time"
                )
            ]
        )
    )
    director = AutoDirector(bridge_port, clock, cue_log=cue_log, now=now)
    container = ServiceContainer()
    container.set("god_registry", registry)
    container.set("tool_registry", load_all())
    container.set("episode", episode)
    container.set("clock", clock)
    container.set("bridge_port", bridge_port)
    container.set("cue_log", cue_log)
    container.set(DIRECTOR_ACTIVITY_PORT, director)
    pipeline = ToolPipeline(container)
    human = registry.human_identity()
    assert human is not None
    return pipeline, registry.get("chronos"), human, director


async def test_a_director_god_camera_move_stands_the_automatic_director_down(
    studio, bridge_port: RecordingBridge, episode: Episode, now: FakeNow
) -> None:
    """Through the real pipeline: camera tools publish no god_action, so the tool reports itself."""
    pipeline, chronos, _human, director = studio
    await pipeline.call(chronos, "camera_move", {"x": 10, "y": 10}, Via.mcp)
    assert cues_written(episode)[0].god_id == "chronos"
    bridge_port.calls.clear()

    now.advance(COOLDOWN_S)
    await director.handle(make_event(1, importance=95, x=30, y=40))
    assert bridge_port.args_of("aigod_camera_move") == []

    now.advance(DIRECTOR_QUIET_S - COOLDOWN_S)  # 120 s: still the god's camera
    await director.handle(make_event(2, importance=95, x=30, y=40))
    assert bridge_port.args_of("aigod_camera_move") == []

    now.advance(1)  # 121 s
    await director.handle(make_event(3, importance=95, x=30, y=40))
    assert len(bridge_port.args_of("aigod_camera_move")) == 1


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("camera_follow", {"actor_id": 3}),
        ("camera_fit", {}),
        ("ui_clean", {"on": True}),
    ],
)
async def test_every_camera_tool_of_a_director_god_stands_the_director_down(
    tool: str, args: dict[str, Any], studio, bridge_port: RecordingBridge, now: FakeNow
) -> None:
    pipeline, chronos, _human, director = studio
    await pipeline.call(chronos, tool, args, Via.mcp)
    bridge_port.calls.clear()
    now.advance(30)
    await director.handle(make_event(1, importance=95, x=30, y=40))
    assert bridge_port.args_of("aigod_camera_move") == []


async def test_the_human_camera_move_costs_only_the_ten_second_backoff(
    studio, bridge_port: RecordingBridge, episode: Episode, now: FakeNow
) -> None:
    pipeline, _chronos, human, director = studio
    await director.handle(make_event(1, importance=90, x=30, y=40))  # the director's own shot
    now.advance(COOLDOWN_S)
    await pipeline.call(human, "camera_move", {"x": 70, "y": 70}, Via.mcp)
    assert cues_written(episode)[-1].god_id == "human"
    bridge_port.calls.clear()

    await director.handle(make_event(2, importance=95, x=30, y=40))
    assert bridge_port.args_of("aigod_camera_move") == []  # the human moved the camera

    now.advance(HUMAN_BACKOFF_S)
    await director.tick()
    assert len(bridge_port.args_of("aigod_camera_move")) == 1  # not 120 s


# --- camera_move ----------------------------------------------------------------------------


async def test_camera_move_sends_the_tile_and_logs_a_camera_cue(
    ctx: ToolContext, bridge_port: RecordingBridge, episode: Episode
) -> None:
    result = await run("camera_move", ctx, {"x": 30.4, "y": 31})
    assert bridge_port.args_of("aigod_camera_move") == [{"x": 30.4, "y": 31}]
    assert result["started"] is True
    assert result["cue_id"] == "c000001"

    (cue,) = cues_written(episode)
    assert cue.kind == CueKind.camera
    assert (cue.x, cue.y) == (30, 31)
    assert cue.god_id == "chronos"
    assert cue.params["tool"] == "camera_move"


async def test_camera_move_passes_zoom_and_duration(
    ctx: ToolContext, bridge_port: RecordingBridge
) -> None:
    await run("camera_move", ctx, {"x": 12, "y": 13, "zoom": 18, "duration_s": 1.5})
    assert bridge_port.args_of("aigod_camera_move") == [
        {"x": 12, "y": 13, "zoom": 18, "duration_s": 1.5}
    ]


async def test_camera_move_rejects_a_duration_the_bridge_would_refuse(
    ctx: ToolContext,
) -> None:
    spec = load_all().get("camera_move")
    with pytest.raises(Exception, match="duration_s"):
        spec.params.model_validate({"x": 1, "y": 1, "duration_s": 45})


# --- camera_follow --------------------------------------------------------------------------


async def test_camera_follow_re_applies_the_clean_plate(
    ctx: ToolContext, bridge_port: RecordingBridge, episode: Episode
) -> None:
    await run("ui_clean", ctx, {"on": True})
    bridge_port.calls.clear()

    result = await run("camera_follow", ctx, {"actor_id": 7})
    assert bridge_port.args_of("aigod_camera_follow") == [{"actor_id": 7}]
    assert bridge_port.args_of("aigod_ui_get") == [{}]
    assert bridge_port.args_of("aigod_ui_set") == [{"main_hidden": True}]
    assert bridge_port.main_hidden is True
    assert result["main_hidden_reapplied"] is True

    follow_cue = cues_written(episode)[-1]
    assert follow_cue.kind == CueKind.camera
    assert follow_cue.params == {"tool": "camera_follow", "actor_id": 7}


async def test_camera_follow_leaves_the_ui_alone_when_the_plate_was_off(
    ctx: ToolContext, bridge_port: RecordingBridge
) -> None:
    result = await run("camera_follow", ctx, {"actor_id": 7, "zoom": 30})
    assert bridge_port.args_of("aigod_camera_follow") == [{"actor_id": 7, "zoom": 30}]
    assert bridge_port.args_of("aigod_ui_set") == []
    assert result["main_hidden_reapplied"] is False


# --- camera_fit and ui_clean -----------------------------------------------------------------


async def test_camera_fit_fits_the_world(
    ctx: ToolContext, bridge_port: RecordingBridge, episode: Episode
) -> None:
    await run("camera_fit", ctx, {})
    assert bridge_port.args_of("aigod_camera_fit_world") == [{}]
    assert cues_written(episode)[0].params == {"tool": "camera_fit"}


async def test_ui_clean_hides_and_restores_the_main_ui(
    ctx: ToolContext, bridge_port: RecordingBridge, episode: Episode
) -> None:
    await run("ui_clean", ctx, {"on": True})
    assert bridge_port.main_hidden is True
    await run("ui_clean", ctx, {"on": False})
    assert bridge_port.main_hidden is False
    written = cues_written(episode)
    assert [cue.params["main_hidden"] for cue in written] == [True, False]


# --- set_scene ------------------------------------------------------------------------------


async def test_set_scene_switches_the_obs_scene(ctx: ToolContext, episode: Episode) -> None:
    obs = FakeObsPort()
    ctx.container.set(OBS_PORT, obs)
    result = await run("set_scene", ctx, {"name": "map"})
    assert obs.scenes == ["map"]
    assert result["scene"] == "map"
    assert cues_written(episode)[0].params == {"tool": "set_scene", "scene": "map"}


async def test_set_scene_without_obs_is_not_found(ctx: ToolContext) -> None:
    with pytest.raises(HubError) as exc_info:
        await run("set_scene", ctx, {"name": "map"})
    assert exc_info.value.code == HubErrorCode.NOT_FOUND
    assert exc_info.value.message == "OBS is not enabled"


# --- cues -----------------------------------------------------------------------------------


@pytest.mark.parametrize("name", BRIDGE_TOOLS)
async def test_every_bridge_tool_logs_one_camera_cue(
    name: str, ctx: ToolContext, episode: Episode
) -> None:
    args: dict[str, Any] = {
        "camera_move": {"x": 4, "y": 5},
        "camera_follow": {"actor_id": 9},
        "camera_fit": {},
        "ui_clean": {"on": True},
    }[name]
    result = await run(name, ctx, args)
    written = cues_written(episode)
    assert len(written) == 1
    assert written[0].kind == CueKind.camera
    assert written[0].start_rec == 10.0
    assert result["cue_id"] == written[0].cue_id


async def test_no_cue_outside_a_recording(
    episode: Episode, cue_log: CueLog, bridge_port: RecordingBridge
) -> None:
    quiet = FixedClock(WALL, rec=None)
    container = ServiceContainer()
    container.set("cue_log", CueLog(quiet, episode))
    ctx = ToolContext(
        god=identity(), container=container, episode=episode, clock=quiet, bridge=bridge_port
    )
    result = await run("camera_move", ctx, {"x": 4, "y": 5})
    assert "cue_id" not in result
    assert (episode.path / "cues.jsonl").read_text(encoding="utf-8").strip() == ""


# --- against the whole fake game --------------------------------------------------------------


async def test_camera_move_then_get_shows_the_new_pose(
    bridge, fake_world, episode: Episode, clock: FixedClock
) -> None:
    container = ServiceContainer()
    ctx = ToolContext(
        god=identity(), container=container, episode=episode, clock=clock, bridge=bridge
    )
    await run("camera_move", ctx, {"x": 30, "y": 31, "zoom": 40, "duration_s": 0})
    pose = await bridge.call("aigod_camera_get", {})
    assert (pose["x"], pose["y"]) == (30, 31)
    assert pose["zoom"] == 40
    assert pose["moving"] is False


async def test_camera_follow_clears_then_restores_the_clean_plate(
    bridge, fake_world, episode: Episode, clock: FixedClock
) -> None:
    target = fake_world.actors[0]
    await bridge.call("aigod_ui_set", {"main_hidden": True})
    container = ServiceContainer()
    ctx = ToolContext(
        god=identity(), container=container, episode=episode, clock=clock, bridge=bridge
    )
    result = await run("camera_follow", ctx, {"actor_id": target.id})
    assert result["main_hidden_reapplied"] is True
    state = await bridge.call("aigod_ui_get", {})
    assert state["main_hidden"] is True
    pose = await bridge.call("aigod_camera_get", {})
    assert pose["follow_actor_id"] == target.id
