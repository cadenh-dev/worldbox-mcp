"""Tests for `aigod.studio.thumbnails.content`."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from aigod.contracts.common import Emotion, Role
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Attribution, Event, EventSource
from aigod.contracts.logs import ActionRecord, Via
from aigod.contracts.studio import CharacterSheet, CreatedWith, Highlight, Voice
from aigod.core.episode import Episode
from aigod.highlights.store import write_highlights
from aigod.studio.characters.store import CharacterStore
from aigod.studio.thumbnails.content import (
    NEUTRAL_GREY,
    choose_best_highlight,
    choose_title,
    choose_top_gods,
)


def _make_sheet(
    god_id: str,
    *,
    name: str,
    color_hex: str,
    portraits: dict[Emotion, str] | None = None,
) -> CharacterSheet:
    return CharacterSheet(
        god_id=god_id,
        name=name,
        title="The Watcher",
        domain="sky",
        personality="calm",
        appearance_prompt="portrait",
        color_hex=color_hex,
        voice=Voice(engine="kokoro", voice_id="am_adam", speed=1.0, pitch=0.0),
        catchphrases=["So it goes."],
        portraits={} if portraits is None else portraits,
        created_with=CreatedWith(image_backend="solid_color", model="pending", seed=1),
        version=1,
    )


def _make_action(seq: int, god_id: str, *, ok: bool = True) -> ActionRecord:
    return ActionRecord(
        seq=seq,
        god_id=god_id,
        role=Role.god,
        tool="smite",
        args={},
        ok=ok,
        cost=5,
        mana_after=95,
        year=10,
        wall_time=datetime(2026, 1, 1, tzinfo=UTC),
        latency_ms=10,
        via=Via.mcp,
    )


def _make_event(
    seq: int,
    text: str,
    *,
    x: int | None = None,
    y: int | None = None,
    importance: int = 80,
) -> Event:
    return Event(
        seq=seq,
        type="worldlog_king_killed",
        source=EventSource.game,
        year=10 + seq,
        game_time=float(seq),
        wall_time=datetime(2026, 1, 1, tzinfo=UTC),
        x=x,
        y=y,
        text=text,
        params={},
        caused_by="ignis",
        attribution=Attribution.direct,
        importance=importance,
    )


def test_choose_best_highlight_picks_first_with_place(tmp_path: Path) -> None:
    episode = Episode.create(tmp_path / "episodes", "placed")
    unplaced = Highlight(
        highlight_id="hl-1",
        score=95.0,
        title="Global Age Shift",
        start_year=1,
        end_year=1,
        x=None,
        y=None,
        event_seqs=[1],
        gods=["ignis"],
    )
    placed = Highlight(
        highlight_id="hl-2",
        score=80.0,
        title="Siege of Oakhold",
        start_year=5,
        end_year=6,
        x=42,
        y=19,
        event_seqs=[2],
        gods=["ignis"],
    )
    write_highlights(episode.path, [unplaced, placed])

    chosen = choose_best_highlight(episode.path)
    assert chosen.highlight_id == "hl-2"
    assert (chosen.x, chosen.y) == (42, 19)


def test_choose_best_highlight_builds_when_missing(tmp_path: Path) -> None:
    episode = Episode.create(tmp_path / "episodes", "from-events")
    events = [
        _make_event(1, "A quiet rain", x=None, y=None, importance=10),
        _make_event(2, "Dragon burns Ironvale", x=33, y=44, importance=90),
    ]
    (episode.path / "events.jsonl").write_text(
        "\n".join(event.model_dump_json() for event in events) + "\n",
        encoding="utf-8",
    )

    chosen = choose_best_highlight(episode.path)
    assert (chosen.x, chosen.y) == (33, 44)
    assert chosen.title == "Dragon burns Ironvale"


def test_choose_best_highlight_raises_not_found_without_place(tmp_path: Path) -> None:
    episode = Episode.create(tmp_path / "episodes", "no-place")
    write_highlights(
        episode.path,
        [
            Highlight(
                highlight_id="hl-1",
                score=50.0,
                title="Abstract omen",
                start_year=1,
                end_year=1,
                x=None,
                y=None,
                event_seqs=[1],
                gods=[],
            )
        ],
    )

    with pytest.raises(HubError) as exc_info:
        choose_best_highlight(episode.path)
    assert exc_info.value.code == HubErrorCode.NOT_FOUND
    assert "no highlight with a place" in str(exc_info.value)


def test_choose_top_gods_counts_ok_ties_and_fallbacks(tmp_path: Path) -> None:
    episode = Episode.create(tmp_path / "episodes", "gods")
    data_dir = tmp_path / "data"
    store = CharacterStore(data_dir)

    ignis_portrait = store.god_dir("ignis") / "portraits" / "neutral.png"
    ignis_portrait.parent.mkdir(parents=True, exist_ok=True)
    ignis_portrait.write_bytes(b"png-stub")
    store.save(
        _make_sheet(
            "ignis",
            name="Ignis",
            color_hex="#E8572A",
            portraits={Emotion.neutral: "portraits/neutral.png"},
        )
    )
    store.save(_make_sheet("zephyr", name="Zephyr", color_hex="#44AA88"))

    # zeta: 3 ok, but not in CharacterStore or roster -> excluded
    # aqua: 2 ok, in roster only -> neutral grey fallback
    # ignis: 2 ok, in CharacterStore with portrait -> beats zephyr (tie on 2, ignis < zephyr)
    # beta: 1 ok, plus 3 failed -> only 1 ok counts
    records = [
        _make_action(1, "zeta", ok=True),
        _make_action(2, "zeta", ok=True),
        _make_action(3, "zeta", ok=True),
        _make_action(4, "zephyr", ok=True),
        _make_action(5, "zephyr", ok=True),
        _make_action(6, "ignis", ok=True),
        _make_action(7, "ignis", ok=True),
        _make_action(8, "aqua", ok=True),
        _make_action(9, "aqua", ok=True),
        _make_action(10, "beta", ok=True),
        _make_action(11, "beta", ok=False),
        _make_action(12, "beta", ok=False),
        _make_action(13, "beta", ok=False),
    ]
    (episode.path / "decisions.jsonl").write_text(
        "\n".join(rec.model_dump_json() for rec in records) + "\n",
        encoding="utf-8",
    )

    top = choose_top_gods(episode.path, data_dir, roster_ids={"aqua", "beta"})
    assert [g.god_id for g in top] == ["aqua", "ignis"]

    assert top[0].name == "aqua"
    assert top[0].color_hex == NEUTRAL_GREY
    assert top[0].portrait_path is None

    assert top[1].name == "Ignis"
    assert top[1].color_hex == "#E8572A"
    assert top[1].portrait_path == ignis_portrait


def test_choose_title_override_and_word_boundary_cut() -> None:
    highlight = Highlight(
        highlight_id="hl-1",
        score=75.0,
        title="Default Highlight Title That Is Already Quite Long And Descriptive",
        start_year=1,
        end_year=1,
        x=1,
        y=2,
        event_seqs=[1],
        gods=[],
    )
    assert len(choose_title(highlight)) <= 60
    assert choose_title(highlight) == "Default Highlight Title That Is Already Quite Long And"
    assert choose_title(highlight, "Custom Episode Title") == "Custom Episode Title"
