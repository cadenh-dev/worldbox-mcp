"""Tests for `load_wiki_data` (`l03-wiki-export` model)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from wiki_support import load_stats_builder, make_episode, make_event, seed_data_dir

from aigod.lore.books.store import BookKind, BookStore
from aigod.lore.wiki.build import build_wiki, plan_wiki
from aigod.lore.wiki.charts import make_single_series_chart
from aigod.lore.wiki.model import (
    MAX_KINGDOM_PAGES,
    MAX_RELIGION_PAGES,
    MAX_TIMELINE_EVENTS,
    MAX_UNIT_PAGES,
    MAX_WAR_PAGES,
    load_wiki_data,
)


def test_war_pairing_ended_ongoing_and_total_war(tmp_path: Path) -> None:
    events = [
        make_event(
            1,
            "diplomacy_war_started",
            year=5,
            importance=65,
            kingdom_ids=[1, 2],
            params={"special1": "Alpha", "special2": "Beta"},
        ),
        make_event(
            2,
            "diplomacy_war_ended",
            year=12,
            importance=50,
            kingdom_ids=[2, 1],
            params={"special1": "Beta", "special2": "Alpha"},
        ),
        make_event(
            3,
            "total_war_started",
            year=20,
            importance=80,
            kingdom_ids=[1],
            caused_by="ignis",
            params={"special1": "Alpha"},
        ),
        make_event(
            4,
            "diplomacy_war_started",
            year=25,
            importance=65,
            kingdom_ids=[2, 3],
            params={"special1": "Beta", "special2": "Gamma"},
        ),
        make_event(5, "king_new", year=30, importance=40, kingdom_ids=[1], actor_ids=[99]),
    ]
    ep = make_episode(tmp_path, events=events)
    data = load_wiki_data(ep)

    assert len(data.wars) == 3
    ended, total, ongoing = data.wars
    assert ended.war_id == 1
    assert ended.start_year == 5
    assert ended.end_year == 12
    assert not ended.ongoing
    assert not ended.is_total_war

    assert total.war_id == 2
    assert total.is_total_war
    assert total.ongoing
    assert total.end_year == 30
    assert total.caused_by == "ignis"

    assert ongoing.war_id == 3
    assert ongoing.ongoing
    assert ongoing.start_year == 25
    assert ongoing.end_year == 30


async def test_notable_units_ranking_sources_and_cap_of_50(tmp_path: Path) -> None:
    events = []
    seq = 1
    # 55 high-importance actors (importance >= 60).
    for actor_id in range(100, 155):
        events.append(
            make_event(
                seq,
                "king_killed",
                year=10,
                importance=60 + (actor_id % 10),
                actor_ids=[actor_id],
                params={"special1": "Alpha", "special2": f"Hero {actor_id}"},
            )
        )
        seq += 1

    # Low-importance actor that should NOT be notable.
    events.append(make_event(seq, "city_new", year=11, importance=25, actor_ids=[9999]))
    seq += 1

    # Champion, king, and book author with lower single-event importance still qualify.
    events.append(
        make_event(
            seq,
            "champion_named",
            year=12,
            importance=50,
            actor_ids=[2001],
            params={"actor_id": 2001, "god_id": "ignis", "name": "Champ Bob"},
        )
    )
    seq += 1
    events.append(
        make_event(
            seq,
            "king_new",
            year=13,
            importance=40,
            kingdom_ids=[1],
            actor_ids=[2002],
            params={"special1": "Alpha", "special2": "King Ada"},
        )
    )
    seq += 1
    events.append(
        make_event(
            seq,
            "god_action",
            year=12,
            importance=30,
            caused_by="ignis",
            params={
                "tool": "write_book",
                "args": {"author_actor_id": 2003, "title": "Chronicle of Fire"},
            },
        )
    )
    seq += 1
    # Give the author extra importance so it ranks inside the top 50.
    events.append(make_event(seq, "favorite_dead", year=15, importance=95, actor_ids=[2003]))

    data_dir = tmp_path / "data"
    await seed_data_dir(data_dir, with_sheet=True, with_book=True, with_bible=False)
    ep = make_episode(tmp_path, events=events)
    data = load_wiki_data(ep, data_dir=data_dir)

    assert len(data.units) == MAX_UNIT_PAGES == 50
    unit_ids = {u.actor_id for u in data.units}
    assert 9999 not in unit_ids
    assert 2003 in unit_ids
    assert data.units[0].actor_id == 2003
    assert data.units[0].importance_sum == 125
    assert "Author" in data.units[0].roles
    assert data.skipped["units"] == 8  # 55 + 3 candidates = 58 -> 8 dropped


def test_limits_and_timeline_cap_note(tmp_path: Path) -> None:
    # 210 kingdoms & 110 religions in world_final.json.
    kingdoms = [
        {
            "type": "kingdom",
            "id": i,
            "name": f"Kingdom {i}",
            "population": 1000 - i,
            "created_year": 1,
            "color_hex": "#112233",
        }
        for i in range(1, 211)
    ]
    religions = [
        {
            "type": "religion",
            "id": i,
            "name": f"Religion {i}",
            "population": 500 - i,
            "created_year": 1,
            "color_hex": "#332211",
        }
        for i in range(1, 111)
    ]
    world_final = {
        "taken_wall": "2026-12-04T12:29:00Z",
        "year": 300,
        "metas": {"kingdom": kingdoms, "religion": religions},
    }

    events = []
    seq = 1
    # 210 wars (started + ended).
    for i in range(1, 211):
        events.append(
            make_event(
                seq,
                "diplomacy_war_started",
                year=i,
                importance=65,
                kingdom_ids=[1, 2],
                params={"special1": "Kingdom 1", "special2": "Kingdom 2"},
            )
        )
        seq += 1
        events.append(
            make_event(
                seq,
                "diplomacy_war_ended",
                year=i,
                importance=40,
                kingdom_ids=[1, 2],
            )
        )
        seq += 1

    # Additional events >= 40 to exceed 2000, plus events < 40.
    for _j in range(1700):
        events.append(make_event(seq, "king_new", year=250, importance=40))
        seq += 1
    for _ in range(20):
        events.append(make_event(seq, "city_new", year=251, importance=25))
        seq += 1

    ep = make_episode(tmp_path, events=events, world_final=world_final)
    data = load_wiki_data(ep)

    assert len(data.kingdoms) == MAX_KINGDOM_PAGES == 200
    assert len(data.religions) == MAX_RELIGION_PAGES == 100
    assert len(data.wars) == MAX_WAR_PAGES == 200
    assert len(data.timeline) == MAX_TIMELINE_EVENTS == 2000
    assert all(ev.importance >= 40 for ev in data.timeline)

    total_ge40 = 210 * 2 + 1700
    assert data.timeline_dropped == total_ge40 - 2000
    assert data.skipped["kingdoms"] == 10
    assert data.skipped["religions"] == 10
    assert data.skipped["wars"] == 10
    assert data.skipped["timeline_events"] == total_ge40 - 2000
    assert any("Timeline capped at 2000 events" in w for w in data.warnings)
    # Newest kept, oldest dropped.
    assert data.timeline[-1].seq == seq - 21


def test_works_without_world_final_and_without_or_corrupt_stats(tmp_path: Path) -> None:
    events = [
        make_event(
            1,
            "kingdom_new",
            year=1,
            importance=55,
            kingdom_ids=[12],
            params={"special1": "Aletalda"},
        ),
        make_event(
            2,
            "religion_new",
            year=2,
            importance=45,
            params={"religion_id": 4, "religion_name": "Solar Faith"},
        ),
        make_event(
            3,
            "diplomacy_war_started",
            year=5,
            importance=65,
            kingdom_ids=[12, 13],
            params={"special1": "Aletalda", "special2": "Borea"},
        ),
    ]
    ep = make_episode(tmp_path, events=events, world_final=None)

    # Missing stats.s3db
    data_missing = load_wiki_data(ep, stats_path=tmp_path / "missing.s3db")
    assert not data_missing.has_snapshot
    assert len(data_missing.kingdoms) == 2
    assert len(data_missing.religions) == 1
    assert data_missing.religions[0].name == "Solar Faith"
    assert len(data_missing.wars) == 1
    assert data_missing.world_chart is None
    assert data_missing.stats_note is not None

    # Corrupt stats.s3db
    bad_db = tmp_path / "corrupt.s3db"
    bad_db.write_bytes(b"not a sqlite database at all")
    data_corrupt = load_wiki_data(ep, stats_path=bad_db)
    assert data_corrupt.world_chart is None
    assert data_corrupt.kingdom_charts == {}
    assert data_corrupt.stats_note is not None
    assert "could not be read" in data_corrupt.stats_note


def test_torn_trailing_jsonl_line_is_skipped_and_charts_loaded_when_valid(tmp_path: Path) -> None:
    db_path = load_stats_builder().build_fixture_db(tmp_path / "stats.s3db", years=10)
    ev = make_event(
        1,
        "kingdom_new",
        year=1,
        importance=55,
        kingdom_ids=[1],
        params={"special1": "Alpha"},
    )
    ep = make_episode(tmp_path, events=[ev])
    with (ep.path / "events.jsonl").open("a", encoding="utf-8", newline="\n") as handle:
        handle.write('{"seq": 2, "truncated": ')

    data = load_wiki_data(ep, stats_path=db_path)
    assert len(data.kingdoms) == 1
    assert data.world_chart is not None
    assert 1 in data.kingdom_charts
    assert len(data.kingdom_charts[1]) >= 2


def test_hostile_champion_ids_cannot_generate_pages(tmp_path: Path) -> None:
    champion = {
        "actor_id": 11,
        "name": "Cinder",
        "title": "Keeper",
        "named_year": 1,
        "state": "alive",
    }
    ep = make_episode(
        tmp_path,
        rules={
            "champions": {
                "gods": {"../../../evil": champion, "ignis": champion},
                "history": [{**champion, "actor_id": 12, "god_id": r"..\evil"}],
            },
        },
    )
    target = tmp_path / "wiki"
    report = build_wiki(ep, target)

    assert [page for page in report.pages if page.startswith("god-")] == ["god-ignis.html"]
    assert (
        sum("skipped champion with invalid god id" in warning for warning in report.warnings) == 2
    )
    assert not list(tmp_path.rglob("evil.html"))
    assert "Cinder" in (target / "god-ignis.html").read_text(encoding="utf-8")


async def test_invalid_book_and_episode_god_ids_cannot_generate_pages(tmp_path: Path) -> None:
    ep = make_episode(tmp_path)
    ep.record.gods.append("invalid/episode-id")
    data_dir = tmp_path / "data"
    await BookStore(data_dir).save(
        book_id=1,
        name="A book",
        kind=BookKind.history,
        text="A" * 210,
        author_name="A scribe",
        god_id=r"invalid\book-id",
        god_name="An unknown god",
        year=1,
    )

    data, files, _report = plan_wiki(ep, data_dir=data_dir)

    assert [god.god_id for god in data.gods] == ["ignis"]
    assert "An unknown god" in files["book-1.html"]
    assert 'href="god-invalid' not in files["book-1.html"]


def test_build_charts_drop_bad_values_and_skip_empty_series(tmp_path: Path) -> None:
    db_path = load_stats_builder().build_fixture_db(tmp_path / "stats.s3db", years=5)
    with sqlite3.connect(db_path) as db:
        db.executemany(
            "UPDATE WorldYearly1 SET population_civ = ? WHERE timestamp = ?",
            [(None, 0), ("invalid", 60), (float("inf"), 120), (float("nan"), 180)],
        )
        db.execute("UPDATE KingdomYearly1 SET deaths = NULL WHERE id = 1")
    ep = make_episode(
        tmp_path,
        events=[make_event(1, "kingdom_new", kingdom_ids=[1], params={"special1": "Alpha"})],
    )

    data, files, _report = plan_wiki(ep, stats_path=db_path)

    assert data.world_chart is not None
    assert data.world_chart.series[0].points == ((5, 500.0),)
    assert "<td>500</td>" in files["index.html"]
    assert "Population" in {chart.y_label for chart in data.kingdom_charts[1]}
    assert "Deaths" not in {chart.y_label for chart in data.kingdom_charts[1]}
    assert (
        make_single_series_chart(
            title="Empty", y_label="Y", series_label="S", points=[(1, float("nan"))]
        )
        is None
    )


@pytest.mark.parametrize("error", [TypeError, ValueError])
def test_invalid_stats_series_reports_charts_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: type[Exception]
) -> None:
    db_path = load_stats_builder().build_fixture_db(tmp_path / "stats.s3db", years=1)
    ep = make_episode(tmp_path)

    def invalid_series(*args: object, **kwargs: object) -> None:
        raise error("invalid stats series")

    monkeypatch.setattr("aigod.lore.wiki.model.StatsReader.series", invalid_series)
    data, files, _report = plan_wiki(ep, stats_path=db_path)

    assert data.world_chart is None
    assert "Charts skipped:" in files["index.html"]
