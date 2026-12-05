"""Tests for `aigod.studio.recaps.facts`."""

from __future__ import annotations

from pathlib import Path

from recaps_support import (
    make_episode,
    make_god_config,
    make_highlight,
    write_highlights,
    write_sheet,
)

from aigod.contracts.common import Role
from aigod.memory.journal.store import JournalStore
from aigod.studio.characters.store import CharacterStore
from aigod.studio.recaps.facts import collect_facts, parse_episode_first_bullet


def test_collect_facts_orders_top_5_highlights_with_tie_breakers(tmp_path: Path) -> None:
    ep = make_episode(tmp_path)
    highlights = [
        make_highlight("h_low", score=10.0, title="Low score", start_year=1),
        make_highlight("h_tie_b", score=80.0, title="Tie year 5 id b", start_year=5),
        make_highlight("h_tie_a", score=80.0, title="Tie year 5 id a", start_year=5),
        make_highlight("h_tie_early", score=80.0, title="Tie year 3", start_year=3),
        make_highlight("h_top", score=95.0, title="Top score", start_year=20),
        make_highlight("h_mid", score=50.0, title="Mid score", start_year=12),
        make_highlight("h_cut", score=40.0, title="Sixth cut", start_year=2),
    ]
    write_highlights(ep, highlights)

    facts = collect_facts(ep, CharacterStore(tmp_path / "data"), JournalStore(tmp_path / "data"))

    assert [h.highlight_id for h in facts.highlights] == [
        "h_top",
        "h_tie_early",
        "h_tie_a",
        "h_tie_b",
        "h_mid",
    ]


def test_parse_episode_first_bullet_picks_matching_section() -> None:
    ep_id = "20261205-120000-demo"
    summary_md = f"""\
## Long ago
- Ancient history that must be ignored.

## Episode 20261204-000000-prev (2026-12-04)
- Previous episode bullet.

## Episode {ep_id} (2026-12-05)
Some intro paragraph.
- First bullet for this episode
- Second bullet for this episode

## Episode {ep_id}-later (2026-12-06)
- Later episode bullet.
"""
    assert parse_episode_first_bullet(summary_md, ep_id) == "First bullet for this episode"
    assert parse_episode_first_bullet(summary_md, "nonexistent") is None


def test_collect_facts_filters_role_god_and_handles_missing_files(tmp_path: Path) -> None:
    ep = make_episode(tmp_path, gods=["ignis", "aquos", "voice_narrator"])
    data_dir = tmp_path / "data"
    characters = CharacterStore(data_dir)
    journals = JournalStore(data_dir)

    write_sheet(characters, "ignis", "Ignis")
    # aquos has no character sheet -> falls back to "aquos"
    journals.write_summary(
        "ignis",
        f"## Episode {ep.record.episode_id} (2026-12-05)\n- Raised a volcano.\n",
    )
    # aquos has no summary.md -> None

    gods_cfg = [
        make_god_config("ignis", role=Role.god),
        make_god_config("aquos", role=Role.god),
        make_god_config("voice_narrator", role=Role.narrator),
    ]
    facts = collect_facts(ep, characters, journals, gods=gods_cfg)

    assert facts.episode_id == ep.record.episode_id
    assert facts.highlights == ()
    assert [(g.god_id, g.name, g.summary_bullet) for g in facts.gods] == [
        ("ignis", "Ignis", "Raised a volcano."),
        ("aquos", "aquos", None),
    ]
