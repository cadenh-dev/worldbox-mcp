"""Pure HTML and CSS rendering for the static world wiki (`WikiData -> files`)."""

from __future__ import annotations

from collections.abc import Iterable

from aigod.lore.wiki.charts import render_chart_block, safe_hex_color
from aigod.lore.wiki.escaping import escape_text as _esc
from aigod.lore.wiki.model import (
    BookEntry,
    EventRef,
    GodEntry,
    KingdomEntry,
    ReligionEntry,
    UnitEntry,
    WarEntry,
    WikiData,
)

WIKI_CSS = """\
:root {
  --bg: #f8fafc;
  --fg: #0f172a;
  --muted: #475569;
  --card: #ffffff;
  --border: #e2e8f0;
  --accent: #1d4ed8;
  --warn-bg: #fef3c7;
  --warn-fg: #92400e;
}
* { box-sizing: border-box; }
body {
  margin: 0;
  padding: 0 1rem 3rem;
  font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
  line-height: 1.55;
  background: var(--bg);
  color: var(--fg);
}
header, main {
  max-width: 960px;
  margin: 0 auto;
}
header {
  padding: 1.25rem 0 0.75rem;
  border-bottom: 2px solid var(--border);
  margin-bottom: 1.25rem;
}
header h1 {
  margin: 0 0 0.4rem;
  font-size: 1.65rem;
}
nav {
  display: flex;
  flex-wrap: wrap;
  gap: 0.75rem;
  font-size: 0.95rem;
}
a {
  color: var(--accent);
  text-decoration: none;
}
a:hover {
  text-decoration: underline;
}
section {
  background: var(--card);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 1rem 1.25rem;
  margin-bottom: 1rem;
}
h2 {
  margin-top: 0;
  font-size: 1.2rem;
  border-bottom: 1px solid var(--border);
  padding-bottom: 0.35rem;
}
.meta-list {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 0.5rem 1rem;
  margin: 0;
}
.meta-list dt {
  font-size: 0.8rem;
  text-transform: uppercase;
  color: var(--muted);
}
.meta-list dd {
  margin: 0;
  font-weight: 600;
}
.swatch {
  display: inline-block;
  width: 0.85rem;
  height: 0.85rem;
  border-radius: 3px;
  vertical-align: middle;
  margin-right: 0.35rem;
  border: 1px solid rgba(0, 0, 0, 0.2);
}
.note {
  background: var(--warn-bg);
  color: var(--warn-fg);
  padding: 0.5rem 0.75rem;
  border-radius: 6px;
  font-size: 0.92rem;
  margin: 0.5rem 0;
}
.muted {
  color: var(--muted);
}
table {
  width: 100%;
  border-collapse: collapse;
  font-size: 0.92rem;
}
th, td {
  text-align: left;
  padding: 0.4rem 0.5rem;
  border-bottom: 1px solid var(--border);
}
th {
  font-weight: 600;
  color: var(--muted);
}
.chart-block {
  margin: 0.75rem 0 1.25rem;
}
.chart-block figcaption {
  font-weight: 600;
  margin-bottom: 0.35rem;
}
.wiki-chart {
  max-width: 100%;
  height: auto;
  display: block;
  background: #ffffff;
  border: 1px solid var(--border);
  border-radius: 6px;
}
.chart-table {
  margin-top: 0.5rem;
  font-size: 0.85rem;
}
pre.book-text, pre.bible-text {
  white-space: pre-wrap;
  word-wrap: break-word;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  background: #f1f5f9;
  padding: 0.85rem 1rem;
  border-radius: 6px;
  border: 1px solid var(--border);
}
"""


def kingdom_filename(kingdom_id: int) -> str:
    """Relative HTML filename for a kingdom."""
    return f"kingdom-{kingdom_id}.html"


def god_filename(god_id: str) -> str:
    """Relative HTML filename for a god."""
    return f"god-{god_id}.html"


def war_filename(war_id: int) -> str:
    """Relative HTML filename for a war."""
    return f"war-{war_id}.html"


def religion_filename(religion_id: int) -> str:
    """Relative HTML filename for a religion."""
    return f"religion-{religion_id}.html"


def unit_filename(actor_id: int) -> str:
    """Relative HTML filename for a notable unit."""
    return f"unit-{actor_id}.html"


def book_filename(book_id: int) -> str:
    """Relative HTML filename for a book."""
    return f"book-{book_id}.html"


def render_wiki(data: WikiData) -> dict[str, str]:
    """Render all static HTML pages and `wiki.css` from `data`."""
    kingdoms_by_id = {k.kingdom_id: k for k in data.kingdoms}
    gods_by_id = {g.god_id: g for g in data.gods}
    wars_by_id = {w.war_id: w for w in data.wars}
    units_by_id = {u.actor_id: u for u in data.units}
    books_by_id = {b.book_id: b for b in data.books}

    generated_pages: frozenset[str] = frozenset(
        {
            "index.html",
            "timeline.html",
            *(kingdom_filename(k.kingdom_id) for k in data.kingdoms),
            *(god_filename(g.god_id) for g in data.gods),
            *(war_filename(w.war_id) for w in data.wars),
            *(religion_filename(r.religion_id) for r in data.religions),
            *(unit_filename(u.actor_id) for u in data.units),
            *(book_filename(b.book_id) for b in data.books),
        }
    )

    files: dict[str, str] = {"wiki.css": WIKI_CSS}
    files["index.html"] = _render_index(data, generated_pages)
    files["timeline.html"] = _render_timeline(
        data, kingdoms_by_id, gods_by_id, units_by_id, generated_pages
    )

    for kingdom in data.kingdoms:
        files[kingdom_filename(kingdom.kingdom_id)] = _render_kingdom(
            data,
            kingdom,
            wars_by_id,
            units_by_id,
            gods_by_id,
            generated_pages,
        )

    for god in data.gods:
        files[god_filename(god.god_id)] = _render_god(
            data, god, books_by_id, units_by_id, kingdoms_by_id, generated_pages
        )

    for war in data.wars:
        files[war_filename(war.war_id)] = _render_war(
            data, war, kingdoms_by_id, gods_by_id, generated_pages
        )

    for religion in data.religions:
        files[religion_filename(religion.religion_id)] = _render_religion(
            data, religion, kingdoms_by_id, gods_by_id, generated_pages
        )

    for unit in data.units:
        files[unit_filename(unit.actor_id)] = _render_unit(
            data, unit, kingdoms_by_id, books_by_id, gods_by_id, generated_pages
        )

    for book in data.books:
        files[book_filename(book.book_id)] = _render_book(
            data, book, gods_by_id, units_by_id, generated_pages
        )

    return files


def _link(target: str, label: str, generated_pages: frozenset[str]) -> str:
    if target in generated_pages:
        return f'<a href="{_esc(target)}">{_esc(label)}</a>'
    return _esc(label)


def _kingdom_link(
    kingdom_id: int,
    kingdoms_by_id: dict[int, KingdomEntry],
    generated_pages: frozenset[str],
) -> str:
    entry = kingdoms_by_id.get(kingdom_id)
    label = entry.name if entry is not None else f"Kingdom {kingdom_id}"
    return _link(kingdom_filename(kingdom_id), label, generated_pages)


def _god_link(
    god_id: str | None,
    gods_by_id: dict[str, GodEntry],
    generated_pages: frozenset[str],
) -> str:
    if god_id is None:
        return "-"
    if god_id == "nature":
        return "nature"
    entry = gods_by_id.get(god_id)
    label = entry.display_name if entry is not None else god_id
    return _link(god_filename(god_id), label, generated_pages)


def _unit_link(
    actor_id: int,
    units_by_id: dict[int, UnitEntry],
    generated_pages: frozenset[str],
) -> str:
    entry = units_by_id.get(actor_id)
    label = entry.name if entry is not None else f"Unit {actor_id}"
    return _link(unit_filename(actor_id), label, generated_pages)


def _page_shell(title: str, episode_id: str, body: str) -> str:
    return (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '  <meta charset="utf-8">\n'
        '  <meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"  <title>{_esc(title)}</title>\n"
        '  <link rel="stylesheet" href="wiki.css">\n'
        "</head>\n"
        "<body>\n"
        "  <header>\n"
        f"    <h1>{_esc(title)}</h1>\n"
        "    <nav>\n"
        '      <a href="index.html">Index</a>\n'
        '      <a href="timeline.html">Timeline</a>\n'
        f'      <span class="muted">Episode: {_esc(episode_id)}</span>\n'
        "    </nav>\n"
        "  </header>\n"
        "  <main>\n"
        f"{body}\n"
        "  </main>\n"
        "</body>\n"
        "</html>\n"
    )


def _render_index(data: WikiData, generated_pages: frozenset[str]) -> str:
    snapshot_text = (
        f"Snapshot at year {data.snapshot_year} ({data.snapshot_wall or 'unknown time'})"
        if data.has_snapshot
        else "no world snapshot"
    )
    overview_items = [
        ("Episode", _esc(data.episode_id)),
        ("Scenario", _esc(data.scenario_id or "-")),
        ("Started", _esc(data.started_wall)),
        ("Ended", _esc(data.ended_wall or "in progress")),
        ("Latest Year", _esc(data.latest_year)),
        ("World Snapshot", _esc(snapshot_text)),
    ]
    overview_dl = "\n".join(
        f"    <div><dt>{_esc(k)}</dt><dd>{v}</dd></div>" for k, v in overview_items
    )
    warnings_html = "".join(f'  <p class="note">{_esc(w)}</p>\n' for w in data.warnings)

    if data.world_chart is not None:
        chart_html = render_chart_block(data.world_chart)
    elif data.stats_note:
        chart_html = f'<p class="note">{_esc(data.stats_note)}</p>'
    else:
        chart_html = '<p class="muted">No world population series available.</p>'

    sections: list[str] = [
        (
            f'<section>\n  <h2>World Overview</h2>\n  <dl class="meta-list">\n'
            f"{overview_dl}\n  </dl>\n{warnings_html}</section>"
        ),
        f"<section>\n  <h2>World Population</h2>\n  {chart_html}\n</section>",
        _render_index_list(
            "Kingdoms",
            [
                f"<li>{_color_swatch(k.color_hex)}"
                f"{_link(kingdom_filename(k.kingdom_id), k.name, generated_pages)}"
                f"{_pop_suffix(k.population)}</li>"
                for k in data.kingdoms
            ],
            "No kingdoms recorded.",
        ),
        _render_index_list(
            "Gods",
            [
                f"<li>{_color_swatch(g.color_hex)}"
                f"{_link(god_filename(g.god_id), g.display_name, generated_pages)}"
                f"{f' — {_esc(g.title)}' if g.title else ''}</li>"
                for g in data.gods
            ],
            "No gods recorded.",
        ),
        _render_index_list(
            "Wars",
            [
                f"<li>{_link(war_filename(w.war_id), w.title, generated_pages)} "
                f"({_esc(_war_span_label(w))})</li>"
                for w in data.wars
            ],
            "No wars recorded.",
        ),
        _render_index_list(
            "Religions",
            [
                f"<li>{_color_swatch(r.color_hex)}"
                f"{_link(religion_filename(r.religion_id), r.name, generated_pages)}"
                f"{_pop_suffix(r.population)}</li>"
                for r in data.religions
            ],
            "No religions recorded.",
        ),
        _render_index_list(
            "Notable Units",
            [
                f"<li>{_link(unit_filename(u.actor_id), u.name, generated_pages)} "
                f"(score {u.importance_sum})</li>"
                for u in data.units
            ],
            "No notable units recorded.",
        ),
        _render_index_list(
            "Books",
            [
                f"<li>{_link(book_filename(b.book_id), b.name, generated_pages)} "
                f"({_esc(b.kind)}, year {b.year})</li>"
                for b in data.books
            ],
            "No books recorded.",
        ),
    ]

    if data.bible_sections:
        bible_parts = "\n".join(
            f"<h3>{_esc(name.capitalize())}</h3>\n"
            f'<pre class="bible-text">{_esc(text, preformatted=True)}</pre>'
            for name, text in sorted(data.bible_sections.items())
        )
        sections.append(f"<section>\n  <h2>World Bible</h2>\n  {bible_parts}\n</section>")

    return _page_shell(f"World Wiki — {data.episode_id}", data.episode_id, "\n".join(sections))


def _render_index_list(title: str, items: list[str], empty_text: str) -> str:
    if not items:
        body = f'<p class="muted">{_esc(empty_text)}</p>'
    else:
        body = "<ul>\n" + "\n".join(f"    {item}" for item in items) + "\n  </ul>"
    return f"<section>\n  <h2>{_esc(title)} ({len(items)})</h2>\n  {body}\n</section>"


def _render_kingdom(
    data: WikiData,
    kingdom: KingdomEntry,
    wars_by_id: dict[int, WarEntry],
    units_by_id: dict[int, UnitEntry],
    gods_by_id: dict[str, GodEntry],
    generated_pages: frozenset[str],
) -> str:
    source_note = "World snapshot" if kingdom.from_snapshot else "Events only"
    pop_text = kingdom.population if kingdom.population is not None else "Unknown"
    created_text = kingdom.created_year if kingdom.created_year is not None else "Unknown"
    meta_html = (
        '<dl class="meta-list">\n'
        f"    <div><dt>Kingdom ID</dt><dd>{kingdom.kingdom_id}</dd></div>\n"
        f"    <div><dt>Population</dt><dd>{pop_text}</dd></div>\n"
        f"    <div><dt>Founded Year</dt><dd>{created_text}</dd></div>\n"
        f"    <div><dt>Source</dt><dd>"
        f"{_color_swatch(kingdom.color_hex)}{_esc(source_note)}</dd></div>\n"
        "  </dl>"
    )

    charts = data.kingdom_charts.get(kingdom.kingdom_id, ())
    if charts:
        charts_html = "\n".join(render_chart_block(c) for c in charts)
    elif data.stats_note:
        charts_html = f'<p class="note">{_esc(data.stats_note)}</p>'
    else:
        charts_html = '<p class="muted">No stats recorded for this kingdom.</p>'

    kings_html = (
        "<ul>"
        + "".join(
            f"<li>{_unit_link(aid, units_by_id, generated_pages)}</li>"
            for aid in kingdom.king_actor_ids
        )
        + "</ul>"
        if kingdom.king_actor_ids
        else '<p class="muted">No kings recorded.</p>'
    )

    war_items: list[str] = []
    for wid in kingdom.war_ids:
        war = wars_by_id.get(wid)
        label = war.title if war is not None else f"War {wid}"
        suffix = f" ({_esc(_war_span_label(war))})" if war is not None else ""
        war_items.append(f"<li>{_link(war_filename(wid), label, generated_pages)}{suffix}</li>")
    wars_html = (
        "<ul>" + "".join(war_items) + "</ul>"
        if war_items
        else '<p class="muted">No wars recorded.</p>'
    )

    events_html = _render_events_table(
        kingdom.events, {kingdom.kingdom_id: kingdom}, gods_by_id, units_by_id, generated_pages
    )

    body = "\n".join(
        [
            f"<section>\n  <h2>Summary</h2>\n  {meta_html}\n</section>",
            f"<section>\n  <h2>Historical Stats</h2>\n  {charts_html}\n</section>",
            f"<section>\n  <h2>Rulers</h2>\n  {kings_html}\n</section>",
            f"<section>\n  <h2>Wars</h2>\n  {wars_html}\n</section>",
            f"<section>\n  <h2>Events</h2>\n  {events_html}\n</section>",
        ]
    )
    return _page_shell(kingdom.name, data.episode_id, body)


def _render_god(
    data: WikiData,
    god: GodEntry,
    books_by_id: dict[int, BookEntry],
    units_by_id: dict[int, UnitEntry],
    kingdoms_by_id: dict[int, KingdomEntry],
    generated_pages: frozenset[str],
) -> str:
    profile_rows = [
        ("God ID", _esc(god.god_id)),
        ("Name", f"{_color_swatch(god.color_hex)}{_esc(god.display_name)}"),
        ("Title", _esc(god.title or "-")),
        ("Domain", _esc(god.domain or "-")),
        ("Personality", _esc(god.personality or "-")),
    ]
    profile_dl = "\n".join(
        f"    <div><dt>{_esc(k)}</dt><dd>{v}</dd></div>" for k, v in profile_rows
    )
    catchphrases_html = ""
    if god.catchphrases:
        items = "".join(f"<li>{_esc(phrase)}</li>" for phrase in god.catchphrases)
        catchphrases_html = f"<h3>Catchphrases</h3><ul>{items}</ul>"

    champions_html = (
        "<ul>"
        + "".join(
            f"<li>{_link(unit_filename(c.actor_id), c.name, generated_pages)} "
            f"({_esc(c.state)}, named year {c.named_year}"
            f"{f', fell year {c.fell_year}' if c.fell_year is not None else ''})</li>"
            for c in god.champions
        )
        + "</ul>"
        if god.champions
        else '<p class="muted">No champions named.</p>'
    )

    prophecies_html = (
        "<ul>"
        + "".join(
            f'<li>"{_esc(p.text)}" — {_esc(p.state)} '
            f"(deadline year {p.deadline_year}, stake {p.stake})</li>"
            for p in god.prophecies
        )
        + "</ul>"
        if god.prophecies
        else '<p class="muted">No prophecies declared.</p>'
    )

    books_items = []
    for bid in god.book_ids:
        book = books_by_id.get(bid)
        if book is not None:
            books_items.append(
                f"<li>{_link(book_filename(bid), book.name, generated_pages)} "
                f"({_esc(book.kind)}, year {book.year})</li>"
            )
    books_html = (
        "<ul>" + "".join(books_items) + "</ul>"
        if books_items
        else '<p class="muted">No books authored.</p>'
    )

    events_html = _render_events_table(
        god.events, kingdoms_by_id, {god.god_id: god}, units_by_id, generated_pages
    )

    body = "\n".join(
        [
            (
                f'<section>\n  <h2>Profile</h2>\n  <dl class="meta-list">\n'
                f"{profile_dl}\n  </dl>\n  {catchphrases_html}\n</section>"
            ),
            f"<section>\n  <h2>Champions</h2>\n  {champions_html}\n</section>",
            f"<section>\n  <h2>Prophecies</h2>\n  {prophecies_html}\n</section>",
            f"<section>\n  <h2>Books</h2>\n  {books_html}\n</section>",
            f"<section>\n  <h2>Attributed Events</h2>\n  {events_html}\n</section>",
        ]
    )
    return _page_shell(f"God: {god.display_name}", data.episode_id, body)


def _render_war(
    data: WikiData,
    war: WarEntry,
    kingdoms_by_id: dict[int, KingdomEntry],
    gods_by_id: dict[str, GodEntry],
    generated_pages: frozenset[str],
) -> str:
    combatants = [_kingdom_link(kid, kingdoms_by_id, generated_pages) for kid in war.kingdom_ids]
    combatants_html = (
        ", ".join(combatants) if combatants else _esc(f"{war.attacker_name} vs {war.defender_name}")
    )
    instigator = _god_link(war.caused_by, gods_by_id, generated_pages)
    meta_html = (
        '<dl class="meta-list">\n'
        f"    <div><dt>War ID</dt><dd>{war.war_id}</dd></div>\n"
        f"    <div><dt>Type</dt><dd>{'Total War' if war.is_total_war else 'War'}</dd></div>\n"
        f"    <div><dt>Status</dt><dd>{_esc(_war_span_label(war))}</dd></div>\n"
        f"    <div><dt>Instigator</dt><dd>{instigator}</dd></div>\n"
        "  </dl>"
    )
    events_html = _render_events_table(war.events, kingdoms_by_id, gods_by_id, {}, generated_pages)
    body = "\n".join(
        [
            (
                f"<section>\n  <h2>Summary</h2>\n  {meta_html}\n"
                f"  <p><strong>Combatants:</strong> {combatants_html}</p>\n</section>"
            ),
            f"<section>\n  <h2>Chronicle</h2>\n  {events_html}\n</section>",
        ]
    )
    return _page_shell(war.title, data.episode_id, body)


def _render_religion(
    data: WikiData,
    religion: ReligionEntry,
    kingdoms_by_id: dict[int, KingdomEntry],
    gods_by_id: dict[str, GodEntry],
    generated_pages: frozenset[str],
) -> str:
    source_note = "World snapshot" if religion.from_snapshot else "Events only"
    pop_text = religion.population if religion.population is not None else "Unknown"
    created_text = religion.created_year if religion.created_year is not None else "Unknown"
    meta_html = (
        '<dl class="meta-list">\n'
        f"    <div><dt>Religion ID</dt><dd>{religion.religion_id}</dd></div>\n"
        f"    <div><dt>Followers</dt><dd>{pop_text}</dd></div>\n"
        f"    <div><dt>Founded Year</dt><dd>{created_text}</dd></div>\n"
        f"    <div><dt>Source</dt><dd>"
        f"{_color_swatch(religion.color_hex)}{_esc(source_note)}</dd></div>\n"
        "  </dl>"
    )
    events_html = _render_events_table(
        religion.events, kingdoms_by_id, gods_by_id, {}, generated_pages
    )
    body = "\n".join(
        [
            f"<section>\n  <h2>Summary</h2>\n  {meta_html}\n</section>",
            f"<section>\n  <h2>Events</h2>\n  {events_html}\n</section>",
        ]
    )
    return _page_shell(religion.name, data.episode_id, body)


def _render_unit(
    data: WikiData,
    unit: UnitEntry,
    kingdoms_by_id: dict[int, KingdomEntry],
    books_by_id: dict[int, BookEntry],
    gods_by_id: dict[str, GodEntry],
    generated_pages: frozenset[str],
) -> str:
    roles = ", ".join(unit.roles) if unit.roles else "Notable Unit"
    kingdoms_html = (
        ", ".join(_kingdom_link(kid, kingdoms_by_id, generated_pages) for kid in unit.kingdom_ids)
        if unit.kingdom_ids
        else "-"
    )
    meta_html = (
        '<dl class="meta-list">\n'
        f"    <div><dt>Actor ID</dt><dd>{unit.actor_id}</dd></div>\n"
        f"    <div><dt>Roles</dt><dd>{_esc(roles)}</dd></div>\n"
        f"    <div><dt>Importance Score</dt><dd>{unit.importance_sum}</dd></div>\n"
        f"    <div><dt>Kingdoms</dt><dd>{kingdoms_html}</dd></div>\n"
        "  </dl>"
    )

    book_items = []
    for bid in unit.book_ids:
        book = books_by_id.get(bid)
        if book is not None:
            book_link = _link(book_filename(bid), book.name, generated_pages)
            book_items.append(f"<li>{book_link} (year {book.year})</li>")
    books_section = (
        f"<section>\n  <h2>Authored Books</h2>\n  <ul>{''.join(book_items)}</ul>\n</section>"
        if book_items
        else ""
    )

    events_html = _render_events_table(
        unit.events, kingdoms_by_id, gods_by_id, {unit.actor_id: unit}, generated_pages
    )
    parts = [
        f"<section>\n  <h2>Summary</h2>\n  {meta_html}\n</section>",
    ]
    if books_section:
        parts.append(books_section)
    parts.append(f"<section>\n  <h2>Events</h2>\n  {events_html}\n</section>")
    return _page_shell(unit.name, data.episode_id, "\n".join(parts))


def _render_book(
    data: WikiData,
    book: BookEntry,
    gods_by_id: dict[str, GodEntry],
    units_by_id: dict[int, UnitEntry],
    generated_pages: frozenset[str],
) -> str:
    if book.author_actor_id is not None:
        author_html = _link(unit_filename(book.author_actor_id), book.author_name, generated_pages)
    else:
        author_html = _esc(book.author_name)
    god_html = _link(god_filename(book.god_id), book.god_name, generated_pages)
    del gods_by_id, units_by_id
    meta_html = (
        '<dl class="meta-list">\n'
        f"    <div><dt>Book ID</dt><dd>{book.book_id}</dd></div>\n"
        f"    <div><dt>Kind</dt><dd>{_esc(book.kind)}</dd></div>\n"
        f"    <div><dt>Year</dt><dd>{book.year}</dd></div>\n"
        f"    <div><dt>Author</dt><dd>{author_html}</dd></div>\n"
        f"    <div><dt>Written By God</dt><dd>{god_html}</dd></div>\n"
        "  </dl>"
    )
    text_html = f'<pre class="book-text">{_esc(book.text, preformatted=True)}</pre>'
    body = "\n".join(
        [
            f"<section>\n  <h2>Metadata</h2>\n  {meta_html}\n</section>",
            f"<section>\n  <h2>Text</h2>\n  {text_html}\n</section>",
        ]
    )
    return _page_shell(book.name, data.episode_id, body)


def _render_timeline(
    data: WikiData,
    kingdoms_by_id: dict[int, KingdomEntry],
    gods_by_id: dict[str, GodEntry],
    units_by_id: dict[int, UnitEntry],
    generated_pages: frozenset[str],
) -> str:
    note_html = ""
    if data.timeline_dropped > 0:
        note_html = (
            f'<p class="note">Timeline capped at 2000 events (importance &ge; 40); '
            f"{data.timeline_dropped} oldest events dropped.</p>"
        )
    table_html = _render_events_table(
        data.timeline, kingdoms_by_id, gods_by_id, units_by_id, generated_pages
    )
    body = (
        f"<section>\n  <h2>Events (importance &ge; 40)</h2>\n"
        f"  {note_html}\n  {table_html}\n</section>"
    )
    return _page_shell("World Timeline", data.episode_id, body)


def _render_events_table(
    events: Iterable[EventRef],
    kingdoms_by_id: dict[int, KingdomEntry],
    gods_by_id: dict[str, GodEntry],
    units_by_id: dict[int, UnitEntry],
    generated_pages: frozenset[str],
) -> str:
    rows: list[str] = []
    for event in events:
        k_links = ", ".join(
            _kingdom_link(kid, kingdoms_by_id, generated_pages) for kid in event.kingdom_ids
        )
        u_links = ", ".join(
            _unit_link(aid, units_by_id, generated_pages) for aid in event.actor_ids
        )
        refs = " | ".join(part for part in (k_links, u_links) if part) or "-"
        rows.append(
            "<tr>"
            f"<td>{event.year}</td>"
            f"<td>{event.importance}</td>"
            f"<td>{_esc(event.type)}</td>"
            f"<td>{_god_link(event.caused_by, gods_by_id, generated_pages)}</td>"
            f"<td>{_esc(event.text)}</td>"
            f"<td>{refs}</td>"
            "</tr>"
        )
    if not rows:
        return '<p class="muted">No events recorded.</p>'
    return (
        "<table>\n"
        "    <thead><tr><th>Year</th><th>Imp</th><th>Type</th><th>God</th>"
        "<th>Event</th><th>Links</th></tr></thead>\n"
        f"    <tbody>\n      {''.join(rows)}\n    </tbody>\n"
        "  </table>"
    )


def _color_swatch(color_hex: str | None) -> str:
    if not color_hex:
        return ""
    safe = safe_hex_color(color_hex, "")
    if not safe:
        return ""
    return f'<span class="swatch" style="background:{safe}"></span>'


def _pop_suffix(population: int | None) -> str:
    if population is None:
        return ""
    return f" (pop {population:,})"


def _war_span_label(war: WarEntry) -> str:
    if war.ongoing:
        start = f"started year {war.start_year}, " if war.start_year is not None else ""
        return f"{start}ongoing at year {war.end_year}"
    if war.start_year is not None and war.end_year is not None:
        return f"years {war.start_year}–{war.end_year}"
    if war.end_year is not None:
        return f"ended year {war.end_year}"
    return "unknown dates"
