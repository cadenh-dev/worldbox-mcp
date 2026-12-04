"""Tests for episode fact gathering, `summary.md` rolling, custom fallback, and `memory_context`."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from journal_support import make_action, make_episode, make_event

from aigod.memory.journal import (
    EpisodeFacts,
    JournalEntry,
    JournalStore,
    TemplateSummarizer,
    build_episode_facts,
    memory_context,
    summarize_episode,
)


async def test_template_summary_from_synthetic_episode_folder(tmp_path: Path) -> None:
    episodes_dir = tmp_path / "episodes"
    store = JournalStore(tmp_path / "data")
    ep = make_episode(episodes_dir, "dawn", datetime(2026, 12, 1, 10, 0, 0, tzinfo=UTC))

    # Remove decisions.jsonl and events.jsonl to verify missing files count as empty.
    (ep.path / "decisions.jsonl").unlink()
    (ep.path / "events.jsonl").unlink()
    (ep.path / "cues.jsonl").unlink()

    facts = build_episode_facts(ep.path, "ignis", store)
    assert facts.ok_actions == 0
    assert facts.refused_actions == 0
    assert facts.mana_spent == 0
    assert facts.key_moments == []
    assert facts.first_spoke is None
    assert facts.last_spoke is None
    assert facts.journal_count == 0

    rendered = await summarize_episode(ep.path, "ignis", store)
    expected_body = "- A quiet age."
    assert rendered == expected_body
    assert store.summary_text("ignis") == (
        f"## Episode {ep.record.episode_id} (2026-12-01)\n\n{expected_body}\n"
    )

    # Now verify deterministic template formatting with populated synthetic logs.
    ep2 = make_episode(episodes_dir, "war", datetime(2026, 12, 2, 10, 0, 0, tzinfo=UTC))
    decisions_lines = [
        make_action(1, "ignis", "cast", ok=True, cost=20).model_dump_json(),
        make_action(2, "ignis", "cast", ok=True, cost=15).model_dump_json(),
        make_action(3, "ignis", "spawn", ok=False, cost=50).model_dump_json(),
        make_action(4, "mira", "cast", ok=True, cost=99).model_dump_json(),
        '{"broken": ',
    ]
    (ep2.path / "decisions.jsonl").write_text("\n".join(decisions_lines) + "\n", encoding="utf-8")

    events_lines = [
        make_event(
            1,
            "god_spoke",
            "ignis spoke",
            year=10,
            importance=35,
            caused_by="ignis",
            params={"text": "Let the embers rise!"},
        ).model_dump_json(),
        make_event(
            2,
            "king_killed",
            "King Bob was slain",
            year=12,
            importance=70,
            caused_by="ignis",
        ).model_dump_json(),
        make_event(
            3,
            "city_destroyed",
            "Oldkeep fell",
            year=14,
            importance=70,
            caused_by="ignis",
        ).model_dump_json(),
        make_event(
            4,
            "kingdom_destroyed",
            "Aletalda fell",
            year=15,
            importance=90,
            caused_by="ignis",
        ).model_dump_json(),
        make_event(
            5,
            "god_spoke",
            "ignis spoke again",
            year=16,
            importance=35,
            caused_by="ignis",
            params={"text": "Ashes remain."},
        ).model_dump_json(),
        "not json",
    ]
    (ep2.path / "events.jsonl").write_text("\n".join(events_lines) + "\n", encoding="utf-8")
    store.append(
        "ignis",
        JournalEntry(
            wall_time=datetime(2026, 12, 2, 10, 5, 0, tzinfo=UTC),
            episode_id=ep2.record.episode_id,
            year=15,
            text="Aletalda crumbled",
            tags=["war"],
        ),
    )

    body2 = await summarize_episode(ep2.path, "ignis", store)
    assert body2 == "\n".join(
        [
            "- Actions: 2 ok, 1 refused (cast x2, spawn x1)",
            "- Mana spent: 35",
            "- Key moments: Y15: Aletalda fell; Y12: King Bob was slain; Y14: Oldkeep fell",
            '- Said: "Let the embers rise!" ... "Ashes remain."',
            "- Journal entries: 1",
        ]
    )


async def test_six_episodes_fold_oldest_into_long_ago_idempotent_and_cap(tmp_path: Path) -> None:
    episodes_dir = tmp_path / "episodes"
    store = JournalStore(tmp_path / "data")
    base = datetime(2026, 12, 1, 0, 0, 0, tzinfo=UTC)

    episodes = []
    for idx in range(6):
        ep = make_episode(episodes_dir, f"ep{idx + 1}", base + timedelta(days=idx))
        if idx == 0:
            ev = make_event(
                1,
                "kingdom_new",
                "Suncrest rose",
                year=5,
                importance=55,
                caused_by="ignis",
            )
            (ep.path / "events.jsonl").write_text(ev.model_dump_json() + "\n", encoding="utf-8")
        episodes.append(ep)

    # Summarize out of order to check ordering by started_wall as well.
    for ep in [episodes[2], episodes[0], episodes[1], episodes[3], episodes[4], episodes[5]]:
        await summarize_episode(ep.path, "ignis", store)

    text = store.summary_text("ignis")
    assert text.startswith("## Long ago\n\n")
    assert f"- {episodes[0].record.episode_id}: Y5: Suncrest rose" in text
    headings = [line for line in text.splitlines() if line.startswith("## Episode ")]
    assert len(headings) == 5
    assert headings == [
        f"## Episode {ep.record.episode_id} ({ep.record.started_wall.strftime('%Y-%m-%d')})"
        for ep in episodes[1:]
    ]

    # Re-summarizing an episode replaces its section instead of duplicating it.
    ev_updated = make_event(
        1,
        "king_killed",
        "New moment in ep6",
        year=99,
        importance=80,
        caused_by="ignis",
    )
    (episodes[5].path / "events.jsonl").write_text(
        ev_updated.model_dump_json() + "\n", encoding="utf-8"
    )
    await summarize_episode(episodes[5].path, "ignis", store)
    text_after = store.summary_text("ignis")
    assert text_after.count(f"## Episode {episodes[5].record.episode_id}") == 1
    assert "Y99: New moment in ep6" in text_after

    # Long ago cap at 1,200 characters drops oldest bullets.
    for extra in range(6, 30):
        ep = make_episode(episodes_dir, f"ep{extra + 1}", base + timedelta(days=extra))
        ev = make_event(
            1,
            "kingdom_destroyed",
            f"Grand battle {extra} " + ("x" * 70),
            year=extra * 10,
            importance=90,
            caused_by="ignis",
        )
        (ep.path / "events.jsonl").write_text(ev.model_dump_json() + "\n", encoding="utf-8")
        await summarize_episode(ep.path, "ignis", store)

    capped_text = store.summary_text("ignis")
    long_ago_section = capped_text.split("\n\n## Episode ", 1)[0]
    assert long_ago_section.startswith("## Long ago\n\n")
    assert len(long_ago_section) <= 1200
    assert episodes[0].record.episode_id not in long_ago_section


async def test_raising_custom_summarizer_falls_back_to_template_and_trims(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    episodes_dir = tmp_path / "episodes"
    store = JournalStore(tmp_path / "data")
    ep = make_episode(episodes_dir, "boom", datetime(2026, 12, 1, 0, 0, 0, tzinfo=UTC))

    class FailingSummarizer:
        async def summarize(self, god_id: str, facts: EpisodeFacts) -> str:
            raise RuntimeError("llm down")

    with caplog.at_level(logging.ERROR, logger="aigod.memory.journal.summary"):
        result = await summarize_episode(ep.path, "ignis", store, summarizer=FailingSummarizer())

    expected = await TemplateSummarizer().summarize(
        "ignis", build_episode_facts(ep.path, "ignis", store)
    )
    assert result == expected
    assert any("falling back to template" in rec.message for rec in caplog.records)

    class VerboseSummarizer:
        async def summarize(self, god_id: str, facts: EpisodeFacts) -> str:
            return "- " + ("z" * 1000)

    trimmed = await summarize_episode(ep.path, "ignis", store, summarizer=VerboseSummarizer())
    assert len(trimmed) == 800


async def test_memory_context_content_and_trimming_order(tmp_path: Path) -> None:
    store = JournalStore(tmp_path / "data")
    assert memory_context("ignis", store) == ""

    # Populate 12 journal entries; only last 10 should appear, one line each.
    base = datetime(2026, 12, 1, 0, 0, 0, tzinfo=UTC)
    for idx in range(12):
        store.append(
            "ignis",
            JournalEntry(
                wall_time=base + timedelta(seconds=idx),
                episode_id="20261201-000000-ep1",
                year=idx + 1,
                text=f"Line one {idx}\nLine two",
                tags=["tag1"],
            ),
        )

    # Create a summary.md longer than 3,000 characters: Long ago + 5 sections of ~750 chars each.
    episodes_dir = tmp_path / "episodes"
    long_ago_lines = [f"- 202611{10 + i:02d}-000000-old{i}: Y{i}: Older event" for i in range(6)]
    sections_blocks = []
    for idx in range(5):
        ep = make_episode(episodes_dir, f"ep{idx + 1}", base + timedelta(days=idx))
        body = f"- Actions: {idx + 1} ok\n- Key moments: Y{idx + 1}: " + ("M" * 680)
        sections_blocks.append(
            (
                ep.record.episode_id,
                f"## Episode {ep.record.episode_id} (2026-12-0{idx + 1})\n\n{body}",
            )
        )

    full_summary = (
        "## Long ago\n\n"
        + "\n".join(long_ago_lines)
        + "\n\n"
        + "\n\n".join(b for _, b in sections_blocks)
        + "\n"
    )
    assert len(full_summary) > 3000
    store.write_summary("ignis", full_summary)

    ctx = memory_context("ignis", store)
    summary_part, journal_part = ctx.split("\n\nRecent journal:\n", 1)

    # Summary part was trimmed <= 3000 chars by dropping Long ago first, then oldest episodes.
    assert len(summary_part) <= 3000
    assert "## Long ago" not in summary_part
    assert sections_blocks[0][0] not in summary_part
    assert sections_blocks[-1][0] in summary_part

    journal_lines = journal_part.splitlines()
    assert len(journal_lines) == 10
    assert "Line one 1 " not in journal_part
    assert "Line one 2 Line two" in journal_lines[0]
    assert "Line one 11 Line two" in journal_lines[-1]


async def test_god_spoke_with_unicode_line_separators_appears_in_summary(tmp_path: Path) -> None:
    episodes_dir = tmp_path / "episodes"
    store = JournalStore(tmp_path / "data")
    ep = make_episode(episodes_dir, "sep", datetime(2026, 12, 3, 10, 0, 0, tzinfo=UTC))

    events_lines = [
        make_event(
            1,
            "god_spoke",
            "ignis spoke",
            year=10,
            importance=35,
            caused_by="ignis",
            params={"text": "First\u2028fire\u2029and"},
        ).model_dump_json(),
        make_event(
            2,
            "god_spoke",
            "ignis spoke",
            year=11,
            importance=35,
            caused_by="ignis",
            params={"text": "Final\u0085embers"},
        ).model_dump_json(),
    ]
    (ep.path / "events.jsonl").write_bytes(("\r\n".join(events_lines) + "\r\n").encode("utf-8"))

    facts = build_episode_facts(ep.path, "ignis", store)
    assert facts.first_spoke == "First\u2028fire\u2029and"
    assert facts.last_spoke == "Final\u0085embers"

    body = await summarize_episode(ep.path, "ignis", store)
    assert '- Said: "First fire and" ... "Final embers"' in body
    assert '- Said: "First fire and" ... "Final embers"' in store.summary_text("ignis")


async def test_custom_summarizer_escapes_leading_hash_lines(tmp_path: Path) -> None:
    episodes_dir = tmp_path / "episodes"
    store = JournalStore(tmp_path / "data")
    base = datetime(2026, 12, 1, 0, 0, 0, tzinfo=UTC)
    ep1 = make_episode(episodes_dir, "ep1", base)
    ep2 = make_episode(episodes_dir, "ep2", base + timedelta(days=1))

    class HeadingSummarizer:
        async def summarize(self, god_id: str, facts: EpisodeFacts) -> str:
            del god_id
            return (
                f"- Summary for {facts.episode_id}\n"
                "## Long ago\n"
                "- Fake old bullet\n"
                "  ## Episode 20261201-000000-fake (2026-12-01)"
            )

    body = await summarize_episode(ep1.path, "ignis", store, summarizer=HeadingSummarizer())
    assert "\\## Long ago" in body
    assert "  \\## Episode 20261201-000000-fake (2026-12-01)" in body

    await summarize_episode(ep2.path, "ignis", store, summarizer=HeadingSummarizer())
    # Re-summarizing ep1 must still see both real sections and zero Long ago sections.
    await summarize_episode(ep1.path, "ignis", store, summarizer=HeadingSummarizer())

    text = store.summary_text("ignis")
    lines = text.splitlines()
    assert "## Long ago" not in lines
    assert lines.count(f"## Episode {ep1.record.episode_id} (2026-12-01)") == 1
    assert lines.count(f"## Episode {ep2.record.episode_id} (2026-12-02)") == 1
    assert "\\## Long ago" in text
