"""Tests for highlight selection, clip range math, slugs, and descriptions."""

from __future__ import annotations

from pathlib import Path

import pytest
from shorts_support import make_highlight, write_highlights, write_sheet

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.episode import Episode
from aigod.studio.characters.store import CharacterStore
from aigod.studio.shorts.select import (
    clip_range,
    format_description,
    make_slug,
    read_highlights,
    select_clips,
)


def test_select_order_top_n_and_skip_without_rec_times() -> None:
    highlights = [
        make_highlight("hl-no-rec", score=999.0, start_rec=None, end_rec=None),
        make_highlight("hl-no-end", score=950.0, start_rec=10.0, end_rec=None),
        make_highlight("hl-low", score=50.0, start_rec=10.0, end_rec=30.0),
        make_highlight("hl-tie-b", score=80.0, start_rec=20.0, end_rec=40.0),
        make_highlight("hl-tie-a", score=80.0, start_rec=20.0, end_rec=40.0),
        make_highlight("hl-tie-earlier", score=80.0, start_rec=15.0, end_rec=35.0),
        make_highlight("hl-top", score=120.0, start_rec=50.0, end_rec=70.0),
    ]

    selected = select_clips(highlights, duration_s=200.0, top=3)

    assert [c.highlight.highlight_id for c in selected] == [
        "hl-top",
        "hl-tie-earlier",
        "hl-tie-a",
    ]
    assert [c.rank for c in selected] == [1, 2, 3]
    assert selected[0].filename.startswith("01_")
    assert selected[1].filename.startswith("02_")
    assert selected[2].filename.startswith("03_")


@pytest.mark.parametrize("bad_top", [0, -1, 21, True])
def test_select_rejects_invalid_top(bad_top: object) -> None:
    with pytest.raises(HubError) as exc_info:
        select_clips([make_highlight("hl-1")], duration_s=100.0, top=bad_top)  # type: ignore[arg-type]
    assert exc_info.value.code == HubErrorCode.BAD_ARGS


def test_read_highlights_missing_or_empty_raises_not_found(episode: Episode) -> None:
    with pytest.raises(HubError) as missing:
        read_highlights(episode.path)
    assert missing.value.code == HubErrorCode.NOT_FOUND
    assert "aigod highlights" in missing.value.message

    write_highlights(episode, [])
    with pytest.raises(HubError) as empty:
        read_highlights(episode.path)
    assert empty.value.code == HubErrorCode.NOT_FOUND
    assert "aigod highlights" in empty.value.message


def test_select_all_without_rec_times_raises_not_found() -> None:
    with pytest.raises(HubError) as exc_info:
        select_clips([make_highlight("hl-1", start_rec=None, end_rec=None)], duration_s=100.0)
    assert exc_info.value.code == HubErrorCode.NOT_FOUND


def test_clip_range_padding_min_max_and_clamping() -> None:
    # Standard +/- 2s padding when padded length >= 15s and <= 60s.
    assert clip_range(20.0, 40.0, 120.0) == (18.0, 42.0)

    # Shorter than 15s: padded [18, 26] (8s), extends both sides equally by 3.5s -> [14.5, 29.5].
    assert clip_range(20.0, 24.0, 120.0) == (14.5, 29.5)

    # Near 0: padded [0, 7] (7s), extends to 15s clamped at 0 -> [0.0, 15.0].
    assert clip_range(1.0, 5.0, 120.0) == (0.0, 15.0)

    # Near duration: padded [113, 120] (7s), extends to 15s clamped at 120 -> [105.0, 120.0].
    assert clip_range(115.0, 119.0, 120.0) == (105.0, 120.0)

    # Recording shorter than 15s: clamped to [0.0, duration].
    assert clip_range(1.0, 2.5, 4.0) == (0.0, 4.0)

    # Longer than 60s: keep start, end at start + 60.
    assert clip_range(10.0, 90.0, 120.0) == (8.0, 68.0)


def test_slugs_and_fallback() -> None:
    assert make_slug("King Bob's Wrath!!", "hl-1") == "king-bob-s-wrath"
    assert make_slug("Café of Æther & Ash", "hl-2") == "cafe-of-ther-ash"

    long_title = "This Is A Very Long Highlight Title That Exceeds Forty Characters Easily"
    slug = make_slug(long_title, "hl-3")
    assert len(slug) <= 40
    assert not slug.endswith("-")
    assert slug == "this-is-a-very-long-highlight-title-that"

    # Non-ASCII / punctuation-only title falls back to highlight-<id>.
    assert make_slug("！！！", "hl_42") == "highlight-hl-42"


def test_description_template(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "data")
    write_sheet(store, "ignis", "Ignis")

    multi_year = make_highlight(
        "hl-1",
        title="Fall of Oakhaven",
        start_year=140,
        end_year=145,
        gods=["ignis", "mira"],
    )
    assert (
        format_description(multi_year, store)
        == "Fall of Oakhaven. Years 140\u2013145. With Ignis, mira."
    )

    same_year = make_highlight(
        "hl-2",
        title="The Meteor",
        start_year=200,
        end_year=200,
        gods=["ignis"],
    )
    assert format_description(same_year, store) == "The Meteor. Year 200. With Ignis."

    no_gods = make_highlight(
        "hl-3",
        title="Wildfire",
        start_year=12,
        end_year=15,
        gods=[],
    )
    assert format_description(no_gods, store) == "Wildfire. Years 12\u201315."
