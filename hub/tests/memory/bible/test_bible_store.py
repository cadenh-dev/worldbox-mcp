"""Tests for `BibleStore`, `Proposal`, text cleaning, and `bible_context`."""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

import aigod.contracts as contracts_pkg
import aigod.memory.bible.store as store_mod
from aigod.contracts.common import Role
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.memory.bible import (
    MAX_OPEN_PROPOSALS,
    SECTIONS,
    BibleStore,
    Proposal,
    ProposalState,
    bible_context,
    clean_lore_text,
    truncate_section_text,
)

WALL = datetime(2026, 12, 4, 12, 0, 0, tzinfo=UTC)
EPISODE = "20261204-120000-ep1"


def _proposal_args(idx: int = 1, **overrides) -> dict:
    args = {
        "section": "history",
        "text": f"Lore {idx}",
        "author": "ignis",
        "role": Role.god,
        "episode_id": EPISODE,
        "year": 5,
        "wall_time": WALL,
    }
    args.update(overrides)
    return args


def test_proposal_lives_in_memory_bible_not_contracts() -> None:
    assert not hasattr(contracts_pkg, "Proposal")
    proposal = Proposal(proposal_id="p000001", **_proposal_args())
    assert proposal.state == ProposalState.open
    assert proposal.decided_by is None


def test_clean_lore_text_collapses_whitespace_and_escapes_hash() -> None:
    assert clean_lore_text("  The   comet\n\nfell\t hard  ") == "The comet fell hard"
    assert clean_lore_text("# Heading like") == "\\# Heading like"
    assert clean_lore_text("#") == "\\#"
    assert clean_lore_text("alpha\u2028beta\u2029gamma") == "alpha beta gamma"
    assert clean_lore_text("x" * 1000) == "x" * 1000
    with pytest.raises(ValueError):
        clean_lore_text("   \n  ")
    with pytest.raises(ValueError):
        clean_lore_text("x" * 1001)
    with pytest.raises(ValueError):
        clean_lore_text(42)


def test_proposal_text_is_cleaned_on_validation() -> None:
    proposal = Proposal(proposal_id="p000002", **_proposal_args(text="  A\nB  "))
    assert proposal.text == "A B"
    with pytest.raises(ValueError):
        Proposal(proposal_id="p000003", **_proposal_args(text="x" * 1001))


def test_section_files_created_with_heading_on_first_write(tmp_path: Path) -> None:
    store = BibleStore(tmp_path / "data")
    assert store.read_section("history") == ""
    asyncio.run(store.append_line("history", "- first line"))
    assert store.read_section("history") == "# History\n\n- first line\n"
    asyncio.run(store.append_line("history", "- second line"))
    assert store.read_section("history") == "# History\n\n- first line\n- second line\n"
    asyncio.run(store.append_line("rules", "- no gods above the world"))
    assert store.read_section("rules") == "# Rules\n\n- no gods above the world\n"


async def test_history_episode_heading_matches_full_id(tmp_path: Path) -> None:
    store = BibleStore(tmp_path / "data")
    await store.append_history_line(EPISODE + "0", "- Y1: First episode")
    await store.append_history_line(EPISODE, "- Y2: Second episode")
    await store.append_history_line(EPISODE, "- Y3: Still the second episode")

    assert store.read_section("history").splitlines() == [
        "# History",
        "",
        f"## Episode {EPISODE}0",
        "",
        "- Y1: First episode",
        f"## Episode {EPISODE}",
        "",
        "- Y2: Second episode",
        "- Y3: Still the second episode",
    ]


def test_unknown_section_raises_bad_args_listing_sections(tmp_path: Path) -> None:
    store = BibleStore(tmp_path / "data")
    with pytest.raises(HubError) as excinfo:
        store.section_path("dragons")
    assert excinfo.value.code == HubErrorCode.BAD_ARGS
    for section in SECTIONS:
        assert section in excinfo.value.message
    with pytest.raises(HubError):
        asyncio.run(store.append_line("dragons", "- x"))


def test_section_cap_raises_section_full(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(store_mod, "SECTION_CAP", 40)
    store = BibleStore(tmp_path / "data")
    asyncio.run(store.append_line("places", "- short"))
    with pytest.raises(HubError) as excinfo:
        asyncio.run(store.append_line("places", "- this line is far too long to fit"))
    assert excinfo.value.code == HubErrorCode.BAD_ARGS
    assert "section full" in excinfo.value.message
    # The failed append did not change the file.
    assert store.read_section("places") == "# Places\n\n- short\n"


def test_truncate_section_text_keeps_heading_and_newest_tail() -> None:
    content = "# History\n\n" + "\n".join(f"- line {idx:03d}" for idx in range(1, 51)) + "\n"
    text, truncated = truncate_section_text(content, 200)
    assert truncated is True
    assert text.startswith("# History\n")
    assert "- line 050" in text
    assert "- line 001" not in text
    assert len(text) <= 200 + len("# History\n")
    full, truncated = truncate_section_text("# Rules\n\n- short\n", 200)
    assert (full, truncated) == ("# Rules\n\n- short\n", False)


def test_read_index_lists_all_sections(tmp_path: Path) -> None:
    store = BibleStore(tmp_path / "data")
    index = store.list_sections()
    assert [item["section"] for item in index] == list(SECTIONS)
    assert all(item["chars"] == 0 for item in index)
    asyncio.run(store.append_line("gods", "- Ignis"))
    index = store.list_sections()
    gods = next(item for item in index if item["section"] == "gods")
    assert gods["chars"] > 0
    assert "updated_wall" in gods
    others = [item for item in index if item["section"] != "gods"]
    assert all("updated_wall" not in item for item in others)


async def test_propose_assigns_sequential_ids_and_enforces_open_cap(tmp_path: Path) -> None:
    store = BibleStore(tmp_path / "data")
    first = await store.propose(**_proposal_args(1))
    second = await store.propose(**_proposal_args(2, author="mira"))
    assert (first.proposal_id, second.proposal_id) == ("p000001", "p000002")
    assert store.open_proposal_count() == 2
    assert store.count_author_episode("ignis", EPISODE) == 1

    # Fill the open cap with other authors, then one more propose is RATE_LIMITED.
    for idx in range(MAX_OPEN_PROPOSALS - 2):
        await store.propose(**_proposal_args(idx + 3, author=f"a{idx % 10:02d}"))
    assert store.open_proposal_count() == MAX_OPEN_PROPOSALS
    with pytest.raises(HubError) as excinfo:
        await store.propose(**_proposal_args(999, author="new_god"))
    assert excinfo.value.code == HubErrorCode.RATE_LIMITED


async def test_concurrent_proposes_keep_every_proposal(tmp_path: Path) -> None:
    store = BibleStore(tmp_path / "data")
    proposals = await asyncio.gather(
        *(store.propose(**_proposal_args(idx, author=f"g{idx % 5}")) for idx in range(30))
    )
    ids = sorted(p.proposal_id for p in proposals)
    assert ids == [f"p{idx:06d}" for idx in range(1, 31)]
    assert len(store.read_proposals()) == 30


async def test_decide_appends_line_and_marks_state(tmp_path: Path) -> None:
    store = BibleStore(tmp_path / "data")
    proposal = await store.propose(**_proposal_args(text="The comet fell"))
    decided = await store.decide(
        proposal.proposal_id,
        state=ProposalState.accepted,
        decided_by="narrator",
        decided_wall=WALL + timedelta(hours=1),
        line=("history", "- The comet fell _(ignis, year 5)_"),
    )
    assert decided.state == ProposalState.accepted
    assert decided.decided_by == "narrator"
    assert decided.decided_wall == WALL + timedelta(hours=1)
    assert store.read_section("history") == "# History\n\n- The comet fell _(ignis, year 5)_\n"
    assert store.get_proposal(proposal.proposal_id).state == ProposalState.accepted

    with pytest.raises(HubError) as excinfo:
        await store.decide(
            proposal.proposal_id,
            state=ProposalState.rejected,
            decided_by="narrator",
            decided_wall=WALL,
        )
    assert excinfo.value.code == HubErrorCode.BAD_ARGS


async def test_decide_unknown_and_section_full(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = BibleStore(tmp_path / "data")
    proposal = await store.propose(**_proposal_args())
    with pytest.raises(HubError) as excinfo:
        await store.decide(
            "p999999", state=ProposalState.rejected, decided_by="narrator", decided_wall=WALL
        )
    assert excinfo.value.code == HubErrorCode.NOT_FOUND
    with pytest.raises(HubError) as excinfo:
        await store.decide(
            "nope", state=ProposalState.rejected, decided_by="narrator", decided_wall=WALL
        )
    assert excinfo.value.code == HubErrorCode.NOT_FOUND

    monkeypatch.setattr(store_mod, "SECTION_CAP", 30)
    with pytest.raises(HubError) as excinfo:
        await store.decide(
            proposal.proposal_id,
            state=ProposalState.accepted,
            decided_by="narrator",
            decided_wall=WALL,
            line=("history", "- a line that cannot fit into the tiny cap"),
        )
    assert excinfo.value.code == HubErrorCode.BAD_ARGS
    assert "section full" in excinfo.value.message
    # The proposal stays open and no section file was created.
    assert store.get_proposal(proposal.proposal_id).state == ProposalState.open
    assert store.read_section("history") == ""


def test_get_proposal_malformed_id_returns_none(tmp_path: Path) -> None:
    store = BibleStore(tmp_path / "data")
    assert store.get_proposal("p1") is None
    assert store.get_proposal("zzz") is None


def test_decided_proposals_beyond_last_500_are_dropped_on_rewrite(tmp_path: Path) -> None:
    store = BibleStore(tmp_path / "data")
    proposals: list[Proposal] = []
    for idx in range(505):
        proposals.append(
            Proposal(
                proposal_id=f"p{idx + 1:06d}",
                section="history",
                text=f"Lore {idx}",
                author="ignis",
                role=Role.god,
                episode_id=EPISODE,
                year=5,
                wall_time=WALL + timedelta(seconds=idx),
                state=ProposalState.accepted,
                decided_by="narrator",
                decided_wall=WALL + timedelta(seconds=idx),
            )
        )
    open_one = Proposal(proposal_id="p000600", **_proposal_args(600))
    store._write_proposals_file(proposals + [open_one])
    kept = store.read_proposals()
    assert len(kept) == 501  # 500 newest decided + the open one
    assert kept[-1].proposal_id == "p000600"
    kept_ids = {p.proposal_id for p in kept}
    assert "p000001" not in kept_ids  # oldest decided dropped
    assert "p000005" not in kept_ids
    assert "p000006" in kept_ids


def test_torn_proposals_file_counts_as_empty(tmp_path: Path) -> None:
    store = BibleStore(tmp_path / "data")
    store.bible_dir.mkdir(parents=True)
    store.proposals_path.write_text('{"broken": ', encoding="utf-8")
    assert store.read_proposals() == []
    assert store.open_proposal_count() == 0


async def test_atomic_write_retries_on_permission_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = BibleStore(tmp_path / "data")
    real_replace = os.replace
    attempts = {"count": 0}

    def flaky_replace(src, dst):
        attempts["count"] += 1
        if attempts["count"] <= 2:
            raise PermissionError("simulated Windows lock")
        return real_replace(src, dst)

    monkeypatch.setattr(store_mod.os, "replace", flaky_replace)
    await store.append_line("places", "- a hidden valley")
    assert attempts["count"] == 3
    assert store.read_section("places") == "# Places\n\n- a hidden valley\n"


def test_bible_context_order_and_cut(tmp_path: Path) -> None:
    store = BibleStore(tmp_path / "data")
    assert bible_context(store) == ""
    asyncio.run(store.append_line("rules", "- rule one"))
    asyncio.run(store.append_line("gods", "- Ignis, god of fire"))
    asyncio.run(store.append_line("history", "- Y5: the comet fell"))
    asyncio.run(store.append_line("places", "- places are not in the context"))
    context = bible_context(store, max_chars=3000)
    assert context == (
        "# Rules\n\n- rule one\n\n"
        "# Gods\n\n- Ignis, god of fire\n\n"
        "# History\n\n- Y5: the comet fell"
    )
    # A small budget keeps rules and gods and cuts the history tail.
    small = bible_context(store, max_chars=60)
    assert len(small) <= 60
    assert small.startswith("# Rules")
    assert "- Ignis, god of fire" in small
    # Rules alone over budget: cut to max_chars.
    asyncio.run(store.append_line("rules", "- " + "r" * 200))
    cut = bible_context(store, max_chars=50)
    assert len(cut) <= 50
    assert cut.startswith("# Rules")
