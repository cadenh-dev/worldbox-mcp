"""Tests for `journal_write` and `journal_read` MCP tools."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from journal_support import RecordingBridge, make_event, make_hub_config

from aigod.contracts.common import Role
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.app import build_app
from aigod.core.testing import FixedClock, write_test_importance
from aigod.gods.registry import DASHBOARD_TOKEN_ENV
from aigod.tools import load_all
from aigod.tools.memory_journal import _year_from_events_jsonl

_GODS_TOML = """\
[[god]]
id = "ignis"
role = "god"
token_env = "C05_TEST_IGNIS"
persona = "chaotic_trickster"

[[god]]
id = "mira"
role = "god"
token_env = "C05_TEST_MIRA"
persona = "kind_healer"

[[god]]
id = "narrator"
role = "narrator"
token_env = "C05_TEST_NARRATOR"
persona = "narrator"

[[god]]
id = "director"
role = "director"
token_env = "C05_TEST_DIRECTOR"
persona = "director"

[[god]]
id = "watcher"
role = "observer"
token_env = "C05_TEST_OBSERVER"
persona = "observer"
"""


@pytest.fixture
def journal_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    (cfg_dir / "gods.toml").write_text(_GODS_TOML, encoding="utf-8")
    write_test_importance(cfg_dir)
    monkeypatch.setenv("C05_TEST_IGNIS", "tok-ignis")
    monkeypatch.setenv("C05_TEST_MIRA", "tok-mira")
    monkeypatch.setenv("C05_TEST_NARRATOR", "tok-narrator")
    monkeypatch.setenv("C05_TEST_DIRECTOR", "tok-director")
    monkeypatch.setenv("C05_TEST_OBSERVER", "tok-observer")
    monkeypatch.setenv(DASHBOARD_TOKEN_ENV, "tok-dashboard")

    app = build_app(make_hub_config(tmp_path), episode_slug="c05-test", config_dir=cfg_dir)
    app.container.set("clock", FixedClock(datetime(2026, 12, 4, 12, 0, 0, tzinfo=UTC)))
    app.container.set("bridge_port", RecordingBridge())
    return app


def test_memory_journal_tools_registered_free_for_all_roles() -> None:
    registry = load_all()
    for name in ("journal_write", "journal_read"):
        spec = registry.get(name)
        assert spec.group == "memory"
        assert spec.acting is False
        assert spec.price_key is None
        assert spec.roles is None


async def test_journal_write_read_round_trip_order_filter_pagination_and_isolation(
    journal_app,
) -> None:
    container = journal_app.container
    pipeline = container.get("tool_pipeline")
    god_reg = container.get("god_registry")
    clock: FixedClock = container.get("clock")
    ignis = god_reg.get("ignis")
    mira = god_reg.get("mira")
    bridge: RecordingBridge = container.get("bridge_port")
    bus = container.get("event_bus")

    # Publish events via the real event bus (writes events.jsonl); the bridge must never be called.
    await bus.publish(make_event(1, "king_new", "King crowned", year=42))

    r1 = await pipeline.call(
        ignis,
        "journal_write",
        {"text": "  Watch Aletalda closely  ", "tags": ["war", "war", "aletalda"]},
        via="mcp",
    )
    assert r1.data["count"] == 1
    assert r1.data["entry"]["text"] == "Watch Aletalda closely"
    assert r1.data["entry"]["tags"] == ["war", "aletalda"]
    assert r1.data["entry"]["year"] == 42

    clock.advance(5)
    await bus.publish(make_event(2, "city_new", "New city", year=45))
    r2 = await pipeline.call(
        ignis,
        "journal_write",
        {"text": "Second note", "tags": ["plan"]},
        via="mcp",
    )
    assert r2.data["count"] == 2
    assert r2.data["entry"]["year"] == 45

    clock.advance(5)
    r3 = await pipeline.call(
        ignis,
        "journal_write",
        {"text": "Third note", "tags": ["war"]},
        via="mcp",
    )
    assert r3.data["count"] == 3

    # Pagination + newest first.
    page1 = await pipeline.call(ignis, "journal_read", {"limit": 2, "offset": 0}, via="mcp")
    assert page1.data["total"] == 3
    assert page1.data["has_more"] is True
    assert [e["text"] for e in page1.data["entries"]] == ["Third note", "Second note"]

    page2 = await pipeline.call(ignis, "journal_read", {"limit": 2, "offset": 2}, via="mcp")
    assert page2.data["total"] == 3
    assert page2.data["has_more"] is False
    assert [e["text"] for e in page2.data["entries"]] == ["Watch Aletalda closely"]

    # Tag filter.
    war_page = await pipeline.call(ignis, "journal_read", {"tag": "war"}, via="mcp")
    assert war_page.data["total"] == 2
    assert war_page.data["has_more"] is False
    assert [e["text"] for e in war_page.data["entries"]] == [
        "Third note",
        "Watch Aletalda closely",
    ]

    # Another god cannot read ignis's journal.
    mira_page = await pipeline.call(mira, "journal_read", {}, via="mcp")
    assert mira_page.data == {"entries": [], "total": 0, "has_more": False}
    assert bridge.calls == []


async def test_journal_write_year_reads_events_jsonl_and_defaults_to_zero(journal_app) -> None:
    container = journal_app.container
    pipeline = container.get("tool_pipeline")
    ignis = container.get("god_registry").get("ignis")
    bus = container.get("event_bus")

    # No events yet -> year 0.
    res0 = await pipeline.call(ignis, "journal_write", {"text": "Before any event"}, via="mcp")
    assert res0.data["entry"]["year"] == 0

    # Real InMemoryEventBus writes to events.jsonl.
    await bus.publish(make_event(1, "king_killed", "King slain", year=77))
    # Subsequent hub event with year=0 ("unknown") keeps last known world year 77.
    await bus.publish(make_event(2, "god_spoke", "Spoke", year=0))

    res1 = await pipeline.call(ignis, "journal_write", {"text": "After year 77"}, via="mcp")
    assert res1.data["entry"]["year"] == 77


async def test_journal_validation_and_episode_rate_limit(journal_app) -> None:
    container = journal_app.container
    pipeline = container.get("tool_pipeline")
    ignis = container.get("god_registry").get("ignis")

    bad_payloads = [
        {"text": ""},
        {"text": "   "},
        {"text": "x" * 501},
        {"text": "ok", "tags": ["t1", "t2", "t3", "t4", "t5", "t6"]},
        {"text": "ok", "tags": ["BadCase"]},
        {"text": "ok", "tags": ["has space"]},
        {"text": "ok", "tags": ["a" * 25]},
    ]
    for payload in bad_payloads:
        with pytest.raises(HubError) as excinfo:
            await pipeline.call(ignis, "journal_write", payload, via="mcp")
        assert excinfo.value.code == HubErrorCode.BAD_ARGS

    with pytest.raises(HubError) as excinfo:
        await pipeline.call(ignis, "journal_read", {"limit": 0}, via="mcp")
    assert excinfo.value.code == HubErrorCode.BAD_ARGS

    with pytest.raises(HubError) as excinfo:
        await pipeline.call(ignis, "journal_read", {"limit": 51}, via="mcp")
    assert excinfo.value.code == HubErrorCode.BAD_ARGS

    with pytest.raises(HubError) as excinfo:
        await pipeline.call(ignis, "journal_read", {"offset": -1}, via="mcp")
    assert excinfo.value.code == HubErrorCode.BAD_ARGS

    with pytest.raises(HubError) as excinfo:
        await pipeline.call(ignis, "journal_read", {"tag": "BAD TAG"}, via="mcp")
    assert excinfo.value.code == HubErrorCode.BAD_ARGS

    # 200 writes succeed; the 201st in the same episode is RATE_LIMITED.
    for idx in range(200):
        res = await pipeline.call(ignis, "journal_write", {"text": f"note {idx}"}, via="mcp")
        assert res.data["count"] == idx + 1

    with pytest.raises(HubError) as excinfo:
        await pipeline.call(ignis, "journal_write", {"text": "note 200"}, via="mcp")
    assert excinfo.value.code == HubErrorCode.RATE_LIMITED


async def test_journal_boundary_accepts_and_unicode_separators_round_trip(journal_app) -> None:
    container = journal_app.container
    pipeline = container.get("tool_pipeline")
    ignis = container.get("god_registry").get("ignis")

    max_text = "x" * 500
    max_tag = "tag_0123456789abcdef-xyz"
    assert len(max_tag) == 24
    tags = [max_tag, "t2", "t3", "t4", "t5"]

    res_max = await pipeline.call(
        ignis,
        "journal_write",
        {"text": max_text, "tags": tags},
        via="mcp",
    )
    assert res_max.data["entry"]["text"] == max_text
    assert res_max.data["entry"]["tags"] == tags

    sep_text = "alpha\u2028beta\u2029gamma\u0085delta"
    await pipeline.call(ignis, "journal_write", {"text": sep_text}, via="mcp")

    read_back = await pipeline.call(ignis, "journal_read", {"limit": 10}, via="mcp")
    assert read_back.data["total"] == 2
    assert read_back.data["entries"][0]["text"] == sep_text
    assert read_back.data["entries"][1]["text"] == max_text
    assert read_back.data["entries"][1]["tags"] == tags


def test_year_from_events_jsonl_reads_tail_across_chunks_and_separators(tmp_path: Path) -> None:
    events_path = tmp_path / "events.jsonl"
    lines = [
        make_event(1, "city_new", "Early city", year=15).model_dump_json(),
        make_event(
            2,
            "god_spoke",
            "Line\u2028and\u2029and\u0085nel",
            year=42,
            caused_by="ignis",
        ).model_dump_json(),
        make_event(3, "god_spoke", "Hub unknown year", year=0, caused_by="ignis").model_dump_json(),
        '{"seq": 4, "torn": ',
    ]
    events_path.write_bytes(("\r\n".join(lines) + "\r\n").encode("utf-8"))

    # Small chunk_size exercises multi-chunk backward scanning and remainder stitching.
    assert _year_from_events_jsonl(events_path, chunk_size=64) == 42


async def test_journal_accessible_to_all_roles(journal_app) -> None:
    container = journal_app.container
    pipeline = container.get("tool_pipeline")
    god_reg = container.get("god_registry")

    callers = [
        god_reg.get("ignis"),
        god_reg.get("narrator"),
        god_reg.get("director"),
        god_reg.get("watcher"),
        god_reg.by_token("tok-dashboard"),
    ]
    for caller in callers:
        assert caller is not None
        assert caller.role in set(Role)
        written = await pipeline.call(caller, "journal_write", {"text": "role note"}, via="mcp")
        assert written.data["count"] == 1
        read_back = await pipeline.call(caller, "journal_read", {}, via="mcp")
        assert read_back.data["total"] == 1
