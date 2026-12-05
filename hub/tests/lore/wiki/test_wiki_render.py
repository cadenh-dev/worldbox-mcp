# ruff: noqa: E501
"""Tests for `render_wiki` and SVG charts (`l03-wiki-export`)."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path

from wiki_support import load_stats_builder, make_episode, make_event, seed_data_dir

from aigod.lore.wiki.build import plan_wiki
from aigod.lore.wiki.charts import ChartData, ChartSeriesData, render_chart_block
from aigod.lore.wiki.model import (
    BookEntry,
    EventRef,
    GodEntry,
    KingdomEntry,
    UnitEntry,
    WarEntry,
    WikiData,
    load_wiki_data,
)
from aigod.lore.wiki.render import render_wiki

_HREF_RE = re.compile(r'href="([^"]+)"')
_SVG_RE = re.compile(r"<svg\b[^>]*>.*?</svg>", re.DOTALL)


def test_golden_html_small_kingdom_and_index() -> None:
    data = WikiData(
        episode_id="20261204-120000-golden",
        scenario_id="last_pantheon",
        started_wall="2026-12-04T12:00:00Z",
        ended_wall="2026-12-04T12:30:00Z",
        latest_year=10,
        has_snapshot=False,
        snapshot_wall=None,
        snapshot_year=None,
        kingdoms=(
            KingdomEntry(
                kingdom_id=12,
                name="Aletalda",
                population=None,
                created_year=1,
                color_hex="#112233",
                from_snapshot=False,
                king_actor_ids=(5531,),
                war_ids=(3,),
                events=(
                    EventRef(
                        seq=1,
                        type="kingdom_new",
                        source="game",
                        year=1,
                        text="The kingdom of Aletalda was founded",
                        importance=55,
                        caused_by="ignis",
                        kingdom_ids=(12,),
                        actor_ids=(),
                    ),
                ),
            ),
        ),
        gods=(
            GodEntry(
                god_id="ignis",
                display_name="Ignis",
                title="Architect of Ash",
                domain="fire",
                personality="proud",
                color_hex="#E8572A",
                catchphrases=(),
                champions=(),
                prophecies=(),
                book_ids=(),
                events=(),
            ),
        ),
        wars=(
            WarEntry(
                war_id=3,
                title="War: Aletalda vs Borea",
                is_total_war=False,
                kingdom_ids=(12,),
                attacker_name="Aletalda",
                defender_name="Borea",
                start_year=5,
                end_year=10,
                ongoing=True,
                caused_by=None,
                events=(),
            ),
        ),
        religions=(),
        units=(
            UnitEntry(
                actor_id=5531,
                name="King Bob",
                importance_sum=70,
                roles=("King",),
                kingdom_ids=(12,),
                book_ids=(),
                events=(),
            ),
        ),
        books=(),
        timeline=(),
        timeline_dropped=0,
        bible_sections={},
        world_chart=None,
        kingdom_charts={},
        stats_note=None,
        skipped={},
        warnings=(),
    )

    files = render_wiki(data)
    assert files == render_wiki(data)  # deterministic output

    expected_index = """\
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>World Wiki — 20261204-120000-golden</title>
  <link rel="stylesheet" href="wiki.css">
</head>
<body>
  <header>
    <h1>World Wiki — 20261204-120000-golden</h1>
    <nav>
      <a href="index.html">Index</a>
      <a href="timeline.html">Timeline</a>
      <span class="muted">Episode: 20261204-120000-golden</span>
    </nav>
  </header>
  <main>
<section>
  <h2>World Overview</h2>
  <dl class="meta-list">
    <div><dt>Episode</dt><dd>20261204-120000-golden</dd></div>
    <div><dt>Scenario</dt><dd>last_pantheon</dd></div>
    <div><dt>Started</dt><dd>2026-12-04T12:00:00Z</dd></div>
    <div><dt>Ended</dt><dd>2026-12-04T12:30:00Z</dd></div>
    <div><dt>Latest Year</dt><dd>10</dd></div>
    <div><dt>World Snapshot</dt><dd>no world snapshot</dd></div>
  </dl>
</section>
<section>
  <h2>World Population</h2>
  <p class="muted">No world population series available.</p>
</section>
<section>
  <h2>Kingdoms (1)</h2>
  <ul>
    <li><span class="swatch" style="background:#112233"></span><a href="kingdom-12.html">Aletalda</a></li>
  </ul>
</section>
<section>
  <h2>Gods (1)</h2>
  <ul>
    <li><span class="swatch" style="background:#E8572A"></span><a href="god-ignis.html">Ignis</a> — Architect of Ash</li>
  </ul>
</section>
<section>
  <h2>Wars (1)</h2>
  <ul>
    <li><a href="war-3.html">War: Aletalda vs Borea</a> (started year 5, ongoing at year 10)</li>
  </ul>
</section>
<section>
  <h2>Religions (0)</h2>
  <p class="muted">No religions recorded.</p>
</section>
<section>
  <h2>Notable Units (1)</h2>
  <ul>
    <li><a href="unit-5531.html">King Bob</a> (score 70)</li>
  </ul>
</section>
<section>
  <h2>Books (0)</h2>
  <p class="muted">No books recorded.</p>
</section>
  </main>
</body>
</html>
"""
    assert files["index.html"] == expected_index

    expected_kingdom = """\
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Aletalda</title>
  <link rel="stylesheet" href="wiki.css">
</head>
<body>
  <header>
    <h1>Aletalda</h1>
    <nav>
      <a href="index.html">Index</a>
      <a href="timeline.html">Timeline</a>
      <span class="muted">Episode: 20261204-120000-golden</span>
    </nav>
  </header>
  <main>
<section>
  <h2>Summary</h2>
  <dl class="meta-list">
    <div><dt>Kingdom ID</dt><dd>12</dd></div>
    <div><dt>Population</dt><dd>Unknown</dd></div>
    <div><dt>Founded Year</dt><dd>1</dd></div>
    <div><dt>Source</dt><dd><span class="swatch" style="background:#112233"></span>Events only</dd></div>
  </dl>
</section>
<section>
  <h2>Historical Stats</h2>
  <p class="muted">No stats recorded for this kingdom.</p>
</section>
<section>
  <h2>Rulers</h2>
  <ul><li><a href="unit-5531.html">King Bob</a></li></ul>
</section>
<section>
  <h2>Wars</h2>
  <ul><li><a href="war-3.html">War: Aletalda vs Borea</a> (started year 5, ongoing at year 10)</li></ul>
</section>
<section>
  <h2>Events</h2>
  <table>
    <thead><tr><th>Year</th><th>Imp</th><th>Type</th><th>God</th><th>Event</th><th>Links</th></tr></thead>
    <tbody>
      <tr><td>1</td><td>55</td><td>kingdom_new</td><td><a href="god-ignis.html">Ignis</a></td><td>The kingdom of Aletalda was founded</td><td><a href="kingdom-12.html">Aletalda</a></td></tr>
    </tbody>
  </table>
</section>
  </main>
</body>
</html>
"""
    assert files["kingdom-12.html"] == expected_kingdom


def test_escaping_renders_script_ampersand_and_book_markup_inert() -> None:
    chart_title = 'Chart " onload="evil() & <svg>'
    legend = 'Series " & <script>'
    data = WikiData(
        episode_id="20261204-120000-esc",
        scenario_id=None,
        started_wall="2026-12-04T12:00:00Z",
        ended_wall=None,
        latest_year=5,
        has_snapshot=False,
        snapshot_wall=None,
        snapshot_year=None,
        kingdoms=(
            KingdomEntry(
                kingdom_id=1,
                name='<script>alert("x")</script> & Co',
                population=10,
                created_year=1,
                color_hex=None,
                from_snapshot=False,
                king_actor_ids=(),
                war_ids=(),
                events=(),
            ),
        ),
        gods=(
            GodEntry(
                god_id="ignis",
                display_name="<script>God & name</script>",
                title="Title <i> &",
                domain=None,
                personality=None,
                color_hex=None,
                catchphrases=(),
                champions=(),
                prophecies=(),
                book_ids=(7,),
                events=(),
            ),
        ),
        wars=(
            WarEntry(
                war_id=3,
                title="War <em> &",
                is_total_war=False,
                kingdom_ids=(),
                attacker_name="North",
                defender_name="South",
                start_year=4,
                end_year=5,
                ongoing=False,
                caused_by=None,
                events=(),
            ),
        ),
        religions=(),
        units=(
            UnitEntry(
                actor_id=2,
                name="Unit <img> &",
                importance_sum=60,
                roles=(),
                kingdom_ids=(),
                book_ids=(),
                events=(),
            ),
        ),
        books=(
            BookEntry(
                book_id=7,
                name="Book <script> & Lore",
                kind="tale",
                year=4,
                god_id="ignis",
                god_name="Ignis & Ash",
                author_name="<img src=x>",
                author_actor_id=None,
                text="Line with <b>bold</b> and\t&amp; entity.\x00\nNext\rLine\x7f",
            ),
        ),
        timeline=(
            EventRef(
                seq=1,
                type="god_action",
                source="game",
                year=5,
                text="Event <script> &\x00\t\n\r\x1f\x7f text",
                importance=60,
                caused_by="ignis",
                kingdom_ids=(),
                actor_ids=(),
            ),
        ),
        timeline_dropped=0,
        bible_sections={"history": "Rule <script> & order"},
        world_chart=ChartData(
            title=chart_title,
            x_label="Year",
            y_label="Value",
            series=(ChartSeriesData(legend, ((1, 10.0),)), ChartSeriesData("B", ((1, 5.0),))),
        ),
        kingdom_charts={},
        stats_note=None,
    )

    files = render_wiki(data)
    assert "<script>" not in files["index.html"]
    assert "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt; &amp; Co" in files["index.html"]
    assert "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt; &amp; Co" in files["kingdom-1.html"]
    assert (
        '<pre class="book-text">Line with &lt;b&gt;bold&lt;/b&gt; and\t&amp;amp; entity.\nNext\rLine</pre>'
        in files["book-7.html"]
    )
    assert "<img src=x>" not in files["book-7.html"]
    assert "<script>" not in files["book-7.html"]
    # Tab, newline and carriage return become spaces outside <pre>; others are dropped.
    assert "Event &lt;script&gt; &amp;    text" in files["timeline.html"]
    assert "&lt;script&gt;God &amp; name&lt;/script&gt;" in files["god-ignis.html"]
    assert "Title &lt;i&gt; &amp;" in files["god-ignis.html"]
    assert "War &lt;em&gt; &amp;" in files["war-3.html"]
    assert "Unit &lt;img&gt; &amp;" in files["unit-2.html"]
    svg = _SVG_RE.search(files["index.html"])
    assert svg is not None
    root = ET.fromstring(svg.group(0))
    assert root.attrib["aria-label"] == chart_title
    assert "onload" not in root.attrib
    assert legend in list(root.itertext())


async def test_all_internal_links_resolve_and_missing_targets_are_plain_text(
    tmp_path: Path,
) -> None:
    db_path = load_stats_builder().build_fixture_db(tmp_path / "stats.s3db", years=10)
    data_dir = tmp_path / "data"
    await seed_data_dir(data_dir)
    events = [
        make_event(
            1,
            "king_killed",
            year=3,
            importance=70,
            caused_by="ignis",
            kingdom_ids=[1, 999],  # 999 is not in world_final and has a page from events;
            actor_ids=[10, 8888],  # test non-notable actor below
            params={"special1": "Alpha", "special2": "King One", "special3": "Foe"},
        ),
        make_event(
            2,
            "city_new",
            year=4,
            importance=45,  # >= 40 so appears in timeline, < 60 so actor 7777 has NO unit page
            kingdom_ids=[1],
            actor_ids=[7777],
            text="City founded by unit 7777",
        ),
        make_event(
            3,
            "diplomacy_war_started",
            year=5,
            importance=65,
            kingdom_ids=[1, 2],
            params={"special1": "Alpha", "special2": "Beta"},
        ),
    ]
    world_final = {
        "taken_wall": "2026-12-04T12:20:00Z",
        "year": 10,
        "metas": {
            "kingdom": [
                {
                    "type": "kingdom",
                    "id": 1,
                    "name": "Alpha",
                    "population": 1090,
                    "created_year": 1,
                    "color_hex": "#2563EB",
                }
            ],
            "religion": [
                {
                    "type": "religion",
                    "id": 4,
                    "name": "Sun",
                    "population": 500,
                    "created_year": 1,
                    "color_hex": "#F59E0B",
                }
            ],
        },
    }
    ep = make_episode(tmp_path, events=events, world_final=world_final)
    _data, files, _report = plan_wiki(ep, stats_path=db_path, data_dir=data_dir)

    assert "unit-7777.html" not in files
    assert "Unit 7777" in files["timeline.html"]
    assert 'href="unit-7777.html"' not in files["timeline.html"]

    # Every href across every HTML file must exist in `files`.
    for filename, content in files.items():
        if not filename.endswith(".html"):
            continue
        for href in _HREF_RE.findall(content):
            assert href in files, f"{filename} has broken link to {href}"


def test_charts_are_valid_svg_with_labelled_axes_and_fallback_table(tmp_path: Path) -> None:
    db_path = load_stats_builder().build_fixture_db(tmp_path / "stats.s3db", years=12)
    events = [
        make_event(
            1,
            "kingdom_new",
            year=1,
            importance=55,
            kingdom_ids=[1],
            params={"special1": "Al\x00pha"},
        )
    ]
    ep = make_episode(tmp_path, events=events)
    data = load_wiki_data(ep, stats_path=db_path)
    files = render_wiki(data)

    for page_name in ("index.html", "kingdom-1.html"):
        html_text = files[page_name]
        svgs = _SVG_RE.findall(html_text)
        assert svgs, f"expected inline SVG in {page_name}"
        for svg in svgs:
            root = ET.fromstring(svg)
            assert root.tag.endswith("svg")
            if page_name == "kingdom-1.html":
                assert root.attrib["aria-label"].startswith("Alpha")
            text_content = "".join(root.itertext())
            assert "Year" in text_content
        assert '<table class="chart-table">' in html_text

    # Also test multi-series distinct hues and single-point safety.
    chart = ChartData(
        title="Comparison",
        x_label="Year",
        y_label="Value",
        series=(
            ChartSeriesData("A", ((1, 10.0), (2, 20.0)), "#2563eb"),
            ChartSeriesData("B", ((1, 5.0), (2, 15.0)), "#dc2626"),
        ),
    )
    block = render_chart_block(chart)
    svg_match = _SVG_RE.search(block)
    assert svg_match is not None
    root = ET.fromstring(svg_match.group(0))
    strokes = {el.attrib.get("stroke") for el in root.iter() if el.tag.endswith("polyline")}
    assert strokes == {"#2563eb", "#dc2626"}
    assert "Comparison" in block
    assert '<table class="chart-table">' in block


def test_chart_fallback_formats_nonfinite_values() -> None:
    chart = ChartData(
        title="Population",
        x_label="Year",
        y_label="Population",
        series=(ChartSeriesData("World", ((1, float("inf")), (2, float("nan")))),),
    )

    block = render_chart_block(chart)
    assert "<td>1</td><td>-</td>" in block
    assert "<td>2</td><td>-</td>" in block


def test_escape_text_keeps_words_apart_outside_pre_and_whitespace_inside() -> None:
    from aigod.lore.wiki.escaping import escape_text

    assert escape_text("line1\nline2\tx\ry\x00z") == "line1 line2 x yz"
    assert escape_text("line1\nline2\x01", preformatted=True) == "line1\nline2"
    assert escape_text("<b>&") == "&lt;b&gt;&amp;"
