"""The `highlights` tool: registration, pagination, and the stats bonus."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from highlights_support import make_event, write_events
from pydantic import ValidationError

from aigod.contracts.common import Role
from aigod.contracts.config import GodConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.studio import Highlight
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode
from aigod.core.testing import FixedClock
from aigod.gods.registry import GodIdentity
from aigod.tools._registry import ToolContext, ToolRegistry
from aigod.tools.highlights import HighlightsArgs, highlights, register

WALL = datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)


class FakeStatsReader:
    """`StatsReader` stand-in that reports one fixed population series."""

    def __init__(self, points: list[tuple[int, float]]) -> None:
        self.points = points

    def series(
        self,
        meta: str,
        id: int,
        field: str,
        *,
        from_year: int,
        to_year: int,
    ) -> list[tuple[int, float]]:
        return self.points


def make_ctx(episode: Episode, bridge: Any, *, stats_reader: Any = None) -> ToolContext:
    """A tool context for one episode, with an optional stats reader port."""
    container = ServiceContainer()
    if stats_reader is not None:
        container.set("stats_reader", stats_reader)
    config = GodConfig(id="seer", role=Role.observer, token_env="H13_TOKEN", persona="watcher")
    return ToolContext(
        god=GodIdentity(god_id="seer", role=Role.observer, patron_kingdom_id=None, config=config),
        container=container,
        episode=episode,
        clock=FixedClock(WALL),
        bridge=bridge,
    )


def _episode(tmp_path: Path) -> Episode:
    return Episode.create(tmp_path / "episodes", "tool", now=WALL)


def test_registration_metadata() -> None:
    registry = ToolRegistry()
    register(registry)
    spec = registry.get("highlights")
    assert spec.group == "history"
    assert spec.roles is None
    assert spec.acting is False
    assert spec.price_key is None
    assert spec.description
    assert spec.params is HighlightsArgs


async def test_the_tool_returns_a_page_of_highlights(bridge, tmp_path: Path) -> None:
    episode = _episode(tmp_path)
    write_events(
        episode,
        [
            make_event(1, year=100, importance=90, rec_time=50.0, x=1, y=2, text="Fall"),
            make_event(2, year=200, importance=20, text="Nothing"),
        ],
    )
    result = await highlights(make_ctx(episode, bridge), HighlightsArgs())
    assert result.images == []
    assert set(result.data) == {"total", "offset", "has_more", "highlights"}
    assert result.data["total"] == 2
    assert result.data["offset"] == 0
    assert result.data["has_more"] is False
    titles = [item["title"] for item in result.data["highlights"]]
    assert titles == ["Fall", "Nothing"]
    assert Highlight.model_validate(result.data["highlights"][0]).score == 90.0


async def test_the_tool_paginates(bridge, tmp_path: Path) -> None:
    episode = _episode(tmp_path)
    write_events(
        episode,
        [
            make_event(1, year=100, importance=90, text="first"),
            make_event(2, year=200, importance=80, text="second"),
            make_event(3, year=300, importance=70, text="third"),
        ],
    )
    ctx = make_ctx(episode, bridge)
    first = await highlights(ctx, HighlightsArgs(limit=2))
    assert [item["title"] for item in first.data["highlights"]] == ["first", "second"]
    assert first.data["has_more"] is True

    second = await highlights(ctx, HighlightsArgs(limit=2, offset=2))
    assert [item["title"] for item in second.data["highlights"]] == ["third"]
    assert second.data["has_more"] is False
    assert second.data["total"] == 3


async def test_an_empty_episode_has_no_highlights(bridge, tmp_path: Path) -> None:
    result = await highlights(make_ctx(_episode(tmp_path), bridge), HighlightsArgs())
    assert result.data == {"total": 0, "offset": 0, "has_more": False, "highlights": []}


async def test_the_stats_reader_adds_the_shock_bonus(bridge, tmp_path: Path) -> None:
    episode = _episode(tmp_path)
    write_events(
        episode,
        [
            make_event(1, year=100, importance=25, kingdom_ids=[7]),
            make_event(2, year=103, importance=25, kingdom_ids=[7]),
        ],
    )
    plain = await highlights(make_ctx(episode, bridge), HighlightsArgs())
    assert plain.data["highlights"][0]["score"] == 50.0

    reader = FakeStatsReader([(100, 1000.0), (103, 500.0)])
    shocked = await highlights(make_ctx(episode, bridge, stats_reader=reader), HighlightsArgs())
    assert shocked.data["highlights"][0]["score"] == 70.0


async def test_a_missing_event_log_is_not_found(bridge, tmp_path: Path) -> None:
    episode = _episode(tmp_path)
    (episode.path / "events.jsonl").unlink()
    with pytest.raises(HubError) as exc:
        await highlights(make_ctx(episode, bridge), HighlightsArgs())
    assert exc.value.code == HubErrorCode.NOT_FOUND


def test_every_role_can_ask_for_highlights() -> None:
    registry = ToolRegistry()
    register(registry)
    for role in (Role.god, Role.director, Role.narrator, Role.observer, Role.human):
        config = GodConfig(id="seer", role=role, token_env="H13_TOKEN", persona="watcher")
        identity = GodIdentity(god_id="seer", role=role, patron_kingdom_id=None, config=config)
        assert [spec.name for spec in registry.list_for(identity)] == ["highlights"]


def test_highlights_limit() -> None:
    assert HighlightsArgs().limit == 10
    with pytest.raises(ValidationError):
        HighlightsArgs(limit=51)


@pytest.mark.parametrize("bad_line", [b"invalid", b"{}", b"\xff"])
async def test_invalid_event_log_reports_internal(bridge, tmp_path: Path, bad_line: bytes) -> None:
    episode = _episode(tmp_path)
    (episode.path / "events.jsonl").write_bytes(
        bad_line + b"\n" + make_event(2).model_dump_json().encode()
    )
    with pytest.raises(HubError, match="invalid events.jsonl") as exc:
        await highlights(make_ctx(episode, bridge), HighlightsArgs())
    assert exc.value.code == HubErrorCode.INTERNAL
