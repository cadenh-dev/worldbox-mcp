"""Tests for the `bible_*` MCP tools."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path

import pytest
from bible_support import RecordingBridge, make_event, make_hub_config

import aigod.memory.bible.store as store_mod
from aigod.contracts.common import Role
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.app import build_app
from aigod.core.testing import FixedClock, write_test_importance
from aigod.gods.registry import DASHBOARD_TOKEN_ENV
from aigod.memory.bible import MAX_OPEN_PROPOSALS, SECTIONS, BibleStore
from aigod.tools import load_all, memory_bible

_GODS_TOML = """\
[[god]]
id = "ignis"
role = "god"
token_env = "C06_TEST_IGNIS"
persona = "chaotic_trickster"

[[god]]
id = "mira"
role = "god"
token_env = "C06_TEST_MIRA"
persona = "kind_healer"

[[god]]
id = "narrator"
role = "narrator"
token_env = "C06_TEST_NARRATOR"
persona = "narrator"

[[god]]
id = "watcher"
role = "observer"
token_env = "C06_TEST_OBSERVER"
persona = "observer"
"""


@pytest.fixture
def bible_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    (cfg_dir / "gods.toml").write_text(_GODS_TOML, encoding="utf-8")
    write_test_importance(cfg_dir)
    monkeypatch.setenv("C06_TEST_IGNIS", "tok-ignis")
    monkeypatch.setenv("C06_TEST_MIRA", "tok-mira")
    monkeypatch.setenv("C06_TEST_NARRATOR", "tok-narrator")
    monkeypatch.setenv("C06_TEST_OBSERVER", "tok-observer")
    monkeypatch.setenv(DASHBOARD_TOKEN_ENV, "tok-dashboard")

    app = build_app(make_hub_config(tmp_path), episode_slug="c06-test", config_dir=cfg_dir)
    app.container.set("clock", FixedClock(datetime(2026, 12, 4, 12, 0, 0, tzinfo=UTC)))
    app.container.set("bridge_port", RecordingBridge())
    return app


def _identities(app):
    reg = app.container.get("god_registry")
    return {
        "ignis": reg.get("ignis"),
        "mira": reg.get("mira"),
        "narrator": reg.get("narrator"),
        "watcher": reg.get("watcher"),
        "human": reg.by_token("tok-dashboard"),
    }


def test_bible_tools_registered_free_with_expected_roles() -> None:
    registry = load_all()
    for name in ("bible_read", "bible_propose", "bible_proposals"):
        spec = registry.get(name)
        assert spec.group == "memory"
        assert spec.acting is False
        assert spec.price_key is None
        assert spec.roles is None
    for name in ("bible_accept", "bible_reject"):
        spec = registry.get(name)
        assert spec.group == "memory"
        assert spec.acting is False
        assert spec.price_key is None
        assert spec.roles == frozenset({Role.narrator, Role.human})


async def test_bible_read_index_and_section_and_unknown_section(bible_app) -> None:
    container = bible_app.container
    pipeline = container.get("tool_pipeline")
    ignis = _identities(bible_app)["ignis"]

    index = await pipeline.call(ignis, "bible_read", {}, via="mcp")
    assert [s["section"] for s in index.data["sections"]] == list(SECTIONS)
    assert index.data["open_proposals"] == 0
    assert all(s["chars"] == 0 for s in index.data["sections"])

    proposed = await pipeline.call(
        ignis, "bible_propose", {"section": "places", "text": "A hidden valley"}, via="mcp"
    )
    assert proposed.data == {"proposal_id": "p000001"}

    index = await pipeline.call(ignis, "bible_read", {}, via="mcp")
    assert index.data["open_proposals"] == 1

    section = await pipeline.call(ignis, "bible_read", {"section": "places"}, via="mcp")
    assert section.data == {"section": "places", "text": "", "truncated": False}

    with pytest.raises(HubError) as excinfo:
        await pipeline.call(ignis, "bible_read", {"section": "dragons"}, via="mcp")
    assert excinfo.value.code == HubErrorCode.BAD_ARGS
    for name in SECTIONS:
        assert name in excinfo.value.message

    for bad in ({"max_chars": 199}, {"max_chars": 20001}, {"max_chars": True}):
        with pytest.raises(HubError) as excinfo:
            await pipeline.call(ignis, "bible_read", bad, via="mcp")
        assert excinfo.value.code == HubErrorCode.BAD_ARGS


async def test_bible_read_long_section_returns_heading_plus_newest_tail(bible_app) -> None:
    container = bible_app.container
    pipeline = container.get("tool_pipeline")
    ignis = _identities(bible_app)["ignis"]
    store: BibleStore = container.get("bible_store")

    lines = [f"- lore line {idx:03d} of the age" for idx in range(1, 41)]
    for line in lines:
        await store.append_line("history", line)

    result = await pipeline.call(
        ignis, "bible_read", {"section": "history", "max_chars": 200}, via="mcp"
    )
    assert result.data["section"] == "history"
    assert result.data["truncated"] is True
    assert result.data["text"].startswith("# History\n")
    assert "- lore line 040 of the age" in result.data["text"]
    assert "- lore line 001 of the age" not in result.data["text"]

    full = await pipeline.call(
        ignis, "bible_read", {"section": "history", "max_chars": 20000}, via="mcp"
    )
    assert full.data["truncated"] is False
    assert "- lore line 001 of the age" in full.data["text"]


async def test_propose_accept_appends_exact_line_and_reject(bible_app) -> None:
    container = bible_app.container
    pipeline = container.get("tool_pipeline")
    ids = _identities(bible_app)
    ignis, narrator, human = ids["ignis"], ids["narrator"], ids["human"]
    store: BibleStore = container.get("bible_store")
    bus = container.get("event_bus")

    await bus.publish(make_event(1, "king_killed", "King slain", year=42, importance=70))

    proposed = await pipeline.call(
        ignis, "bible_propose", {"section": "history", "text": "  King Bob\nwas slain "}, via="mcp"
    )
    pid = proposed.data["proposal_id"]

    listing = await pipeline.call(ignis, "bible_proposals", {}, via="mcp")
    assert listing.data["total"] == 1
    assert listing.data["has_more"] is False
    assert listing.data["proposals"][0]["proposal_id"] == pid
    assert listing.data["proposals"][0]["text"] == "King Bob was slain"
    assert listing.data["proposals"][0]["year"] == 42
    assert listing.data["proposals"][0]["author"] == "ignis"
    assert listing.data["proposals"][0]["state"] == "open"

    accepted = await pipeline.call(narrator, "bible_accept", {"proposal_id": pid}, via="mcp")
    assert accepted.data["proposal"]["state"] == "accepted"
    assert accepted.data["proposal"]["decided_by"] == "narrator"
    assert store.read_section("history") == (
        "# History\n\n- King Bob was slain _(ignis, year 42)_\n"
    )

    # Already decided -> BAD_ARGS.
    with pytest.raises(HubError) as excinfo:
        await pipeline.call(narrator, "bible_accept", {"proposal_id": pid}, via="mcp")
    assert excinfo.value.code == HubErrorCode.BAD_ARGS
    with pytest.raises(HubError) as excinfo:
        await pipeline.call(human, "bible_reject", {"proposal_id": pid}, via="mcp")
    assert excinfo.value.code == HubErrorCode.BAD_ARGS

    # Unknown id -> NOT_FOUND.
    with pytest.raises(HubError) as excinfo:
        await pipeline.call(narrator, "bible_accept", {"proposal_id": "p999999"}, via="mcp")
    assert excinfo.value.code == HubErrorCode.NOT_FOUND
    with pytest.raises(HubError) as excinfo:
        await pipeline.call(narrator, "bible_reject", {"proposal_id": "nope"}, via="mcp")
    assert excinfo.value.code == HubErrorCode.NOT_FOUND

    # Reject leaves the section untouched.
    second = await pipeline.call(
        ignis, "bible_propose", {"section": "places", "text": "Valley of mist"}, via="mcp"
    )
    pid2 = second.data["proposal_id"]
    rejected = await pipeline.call(human, "bible_reject", {"proposal_id": pid2}, via="mcp")
    assert rejected.data["proposal"]["state"] == "rejected"
    assert rejected.data["proposal"]["decided_by"] == "human"
    assert store.read_section("history") == (
        "# History\n\n- King Bob was slain _(ignis, year 42)_\n"
    )

    # Text override on accept.
    third = await pipeline.call(
        ignis, "bible_propose", {"section": "history", "text": "ignored text"}, via="mcp"
    )
    pid3 = third.data["proposal_id"]
    await pipeline.call(
        narrator,
        "bible_accept",
        {"proposal_id": pid3, "text": "Overridden line"},
        via="mcp",
    )
    assert store.read_section("history").endswith("- Overridden line _(ignis, year 42)_\n")


async def test_accept_year_unknown_when_zero(bible_app) -> None:
    container = bible_app.container
    pipeline = container.get("tool_pipeline")
    ids = _identities(bible_app)
    store: BibleStore = container.get("bible_store")
    # No events published -> year 0.
    proposed = await pipeline.call(
        ids["ignis"], "bible_propose", {"section": "places", "text": "A quiet vale"}, via="mcp"
    )
    listing = await pipeline.call(ids["ignis"], "bible_proposals", {}, via="mcp")
    assert listing.data["proposals"][0]["year"] == 0
    await pipeline.call(
        ids["narrator"], "bible_accept", {"proposal_id": proposed.data["proposal_id"]}, via="mcp"
    )
    assert store.read_section("places") == "# Places\n\n- A quiet vale _(ignis, year unknown)_\n"


async def test_proposals_pagination_newest_first_and_state_filter(bible_app) -> None:
    container = bible_app.container
    pipeline = container.get("tool_pipeline")
    ids = _identities(bible_app)
    ignis, narrator = ids["ignis"], ids["narrator"]
    for idx in range(5):
        await pipeline.call(
            ignis, "bible_propose", {"section": "factions", "text": f"Faction {idx}"}, via="mcp"
        )
    await pipeline.call(narrator, "bible_accept", {"proposal_id": "p000001"}, via="mcp")
    await pipeline.call(narrator, "bible_reject", {"proposal_id": "p000002"}, via="mcp")

    page = await pipeline.call(
        ignis, "bible_proposals", {"state": "open", "limit": 2, "offset": 0}, via="mcp"
    )
    assert page.data["total"] == 3
    assert page.data["has_more"] is True
    assert [p["proposal_id"] for p in page.data["proposals"]] == ["p000005", "p000004"]
    page2 = await pipeline.call(
        ignis, "bible_proposals", {"state": "open", "limit": 2, "offset": 2}, via="mcp"
    )
    assert page2.data["has_more"] is False
    assert [p["proposal_id"] for p in page2.data["proposals"]] == ["p000003"]

    accepted = await pipeline.call(ignis, "bible_proposals", {"state": "accepted"}, via="mcp")
    assert [p["proposal_id"] for p in accepted.data["proposals"]] == ["p000001"]
    rejected = await pipeline.call(ignis, "bible_proposals", {"state": "rejected"}, via="mcp")
    assert [p["proposal_id"] for p in rejected.data["proposals"]] == ["p000002"]

    with pytest.raises(HubError) as excinfo:
        await pipeline.call(ignis, "bible_proposals", {"limit": 0}, via="mcp")
    assert excinfo.value.code == HubErrorCode.BAD_ARGS
    with pytest.raises(HubError) as excinfo:
        await pipeline.call(ignis, "bible_proposals", {"offset": -1}, via="mcp")
    assert excinfo.value.code == HubErrorCode.BAD_ARGS


async def test_propose_validation_and_cleaning(bible_app) -> None:
    container = bible_app.container
    pipeline = container.get("tool_pipeline")
    ignis = _identities(bible_app)["ignis"]

    bad_payloads = [
        {"section": "history", "text": ""},
        {"section": "history", "text": "   \n "},
        {"section": "history", "text": "x" * 1001},
        {"section": "dragons", "text": "ok"},
        {"text": "ok"},
    ]
    for payload in bad_payloads:
        with pytest.raises(HubError) as excinfo:
            await pipeline.call(ignis, "bible_propose", payload, via="mcp")
        assert excinfo.value.code == HubErrorCode.BAD_ARGS

    # 1000 chars is fine; newlines collapse and a leading # is escaped.
    res = await pipeline.call(
        ignis,
        "bible_propose",
        {"section": "rules", "text": "# " + "y" * 997},
        via="mcp",
    )
    listing = await pipeline.call(ignis, "bible_proposals", {}, via="mcp")
    stored = next(
        p for p in listing.data["proposals"] if p["proposal_id"] == res.data["proposal_id"]
    )
    assert stored["text"] == "\\# " + "y" * 997
    assert len(stored["text"]) == 1000


async def test_propose_per_identity_episode_limit(bible_app) -> None:
    container = bible_app.container
    pipeline = container.get("tool_pipeline")
    ignis = _identities(bible_app)["ignis"]
    for idx in range(20):
        res = await pipeline.call(
            ignis, "bible_propose", {"section": "places", "text": f"Place {idx}"}, via="mcp"
        )
        assert res.data["proposal_id"] == f"p{idx + 1:06d}"
    with pytest.raises(HubError) as excinfo:
        await pipeline.call(
            ignis, "bible_propose", {"section": "places", "text": "one too many"}, via="mcp"
        )
    assert excinfo.value.code == HubErrorCode.RATE_LIMITED


async def test_concurrent_proposes_share_the_last_identity_slot(
    bible_app, monkeypatch: pytest.MonkeyPatch
) -> None:
    container = bible_app.container
    pipeline = container.get("tool_pipeline")
    ignis = _identities(bible_app)["ignis"]
    for idx in range(19):
        await pipeline.call(
            ignis, "bible_propose", {"section": "places", "text": f"Place {idx}"}, via="mcp"
        )

    # Ensure both tool calls reach the year lookup before either can write.
    both_ready = asyncio.Event()
    arrivals = 0

    async def wait_for_both(_ctx) -> int:
        nonlocal arrivals
        arrivals += 1
        if arrivals == 2:
            both_ready.set()
        await asyncio.wait_for(both_ready.wait(), timeout=5)
        return 0

    monkeypatch.setattr(memory_bible, "_latest_known_year", wait_for_both)
    results = await asyncio.gather(
        *(
            pipeline.call(
                ignis, "bible_propose", {"section": "places", "text": f"Last {idx}"}, via="mcp"
            )
            for idx in range(2)
        ),
        return_exceptions=True,
    )

    errors = [result for result in results if isinstance(result, Exception)]
    assert len(errors) == 1
    assert isinstance(errors[0], HubError)
    assert errors[0].code == HubErrorCode.RATE_LIMITED
    store: BibleStore = container.get("bible_store")
    assert len(store.read_proposals()) == 20


async def test_propose_open_cap_200_rate_limited(bible_app) -> None:
    container = bible_app.container
    pipeline = container.get("tool_pipeline")
    ids = _identities(bible_app)
    store: BibleStore = container.get("bible_store")
    episode_id = container.get("episode").record.episode_id
    for idx in range(MAX_OPEN_PROPOSALS):
        await store.propose(
            section="places",
            text=f"Lore {idx}",
            author=f"a{idx % 20:02d}",
            role=Role.god,
            episode_id=episode_id,
            year=1,
            wall_time=datetime(2026, 12, 4, 12, 0, 0, tzinfo=UTC),
        )
    assert store.open_proposal_count() == MAX_OPEN_PROPOSALS
    with pytest.raises(HubError) as excinfo:
        await pipeline.call(
            ids["mira"], "bible_propose", {"section": "places", "text": "too many open"}, via="mcp"
        )
    assert excinfo.value.code == HubErrorCode.RATE_LIMITED


async def test_section_full_accept_is_bad_args_and_stays_open(
    bible_app, monkeypatch: pytest.MonkeyPatch
) -> None:
    container = bible_app.container
    pipeline = container.get("tool_pipeline")
    ids = _identities(bible_app)
    monkeypatch.setattr(store_mod, "SECTION_CAP", 40)
    proposed = await pipeline.call(
        ids["ignis"], "bible_propose", {"section": "places", "text": "A crowded vale"}, via="mcp"
    )
    pid = proposed.data["proposal_id"]
    with pytest.raises(HubError) as excinfo:
        await pipeline.call(ids["narrator"], "bible_accept", {"proposal_id": pid}, via="mcp")
    assert excinfo.value.code == HubErrorCode.BAD_ARGS
    assert "section full" in excinfo.value.message
    listing = await pipeline.call(ids["ignis"], "bible_proposals", {}, via="mcp")
    assert listing.data["proposals"][0]["state"] == "open"


async def test_roles_god_and_observer_cannot_accept_or_reject(bible_app) -> None:
    container = bible_app.container
    pipeline = container.get("tool_pipeline")
    ids = _identities(bible_app)
    proposed = await pipeline.call(
        ids["ignis"], "bible_propose", {"section": "gods", "text": "Ignis is first"}, via="mcp"
    )
    pid = proposed.data["proposal_id"]
    for caller in (ids["ignis"], ids["watcher"]):
        for tool in ("bible_accept", "bible_reject"):
            with pytest.raises(HubError) as excinfo:
                await pipeline.call(caller, tool, {"proposal_id": pid}, via="mcp")
            assert excinfo.value.code == HubErrorCode.FORBIDDEN_ROLE
    # Narrator and human can.
    await pipeline.call(ids["narrator"], "bible_accept", {"proposal_id": pid}, via="mcp")


async def test_bible_read_propose_proposals_available_to_all_roles(bible_app) -> None:
    container = bible_app.container
    pipeline = container.get("tool_pipeline")
    ids = _identities(bible_app)
    bridge: RecordingBridge = container.get("bridge_port")
    for caller in ids.values():
        index = await pipeline.call(caller, "bible_read", {}, via="mcp")
        assert "sections" in index.data
        proposed = await pipeline.call(
            caller,
            "bible_propose",
            {"section": "rules", "text": f"note from {caller.god_id}"},
            via="mcp",
        )
        assert proposed.data["proposal_id"].startswith("p")
        listing = await pipeline.call(caller, "bible_proposals", {}, via="mcp")
        assert listing.data["total"] >= 1
    assert bridge.calls == []


async def test_propose_year_comes_from_bus_events_without_bridge(bible_app) -> None:
    container = bible_app.container
    pipeline = container.get("tool_pipeline")
    ignis = _identities(bible_app)["ignis"]
    bridge: RecordingBridge = container.get("bridge_port")

    events_path = container.get("episode").path / "events.jsonl"
    events_path.write_text(
        make_event(1, "city_new", "City founded", year=15).model_dump_json()
        + "\n"
        + make_event(2, "king_killed", "King slain", year=77).model_dump_json()
        + "\n"
        + make_event(3, "god_spoke", "Hub unknown year", year=0).model_dump_json()
        + "\n",
        encoding="utf-8",
    )
    await pipeline.call(
        ignis, "bible_propose", {"section": "rules", "text": "after events"}, via="mcp"
    )
    listing = await pipeline.call(ignis, "bible_proposals", {"limit": 1}, via="mcp")
    assert listing.data["proposals"][0]["year"] == 77
    assert bridge.calls == []


async def test_latest_known_year_is_zero_without_event_bus(tmp_path: Path) -> None:
    from types import SimpleNamespace

    from aigod.tools.memory_bible import _latest_known_year

    ctx = SimpleNamespace(
        container=SimpleNamespace(contains=lambda name: False),
        episode=SimpleNamespace(path=tmp_path),
    )
    assert await _latest_known_year(ctx) == 0


def test_year_lookup_ignores_events_outside_bounded_tail(tmp_path: Path) -> None:
    events_path = tmp_path / "events.jsonl"
    older = make_event(1, "city_new", "City founded", year=15).model_dump_json()
    unknown = make_event(2, "god_spoke", "Unknown year", year=0).model_dump_json()
    events_path.write_text(older + "\n" + (unknown + "\n") * 1400, encoding="utf-8")
    assert events_path.stat().st_size - len(older) > 256 * 1024
    assert memory_bible._year_from_events_jsonl(events_path) == 0
