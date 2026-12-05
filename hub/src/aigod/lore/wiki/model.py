"""Load episode, lore, studio, and stats data into an in-memory `WikiData` model."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from aigod.contracts.bridge import MetaSummary
from aigod.contracts.common import GOD_ID_RE, format_wall_time
from aigod.contracts.errors import HubError
from aigod.contracts.events import Event
from aigod.contracts.logs import ActionRecord
from aigod.contracts.rules import Prophecy
from aigod.contracts.studio import CharacterSheet
from aigod.core.episode import Episode, JsonlReader
from aigod.lore.books.store import BookStore
from aigod.lore.wiki.charts import (
    DEFAULT_PALETTE,
    ChartData,
    make_single_series_chart,
    safe_hex_color,
)
from aigod.lore.wiki.snapshot import WORLD_FINAL_FILENAME
from aigod.memory.bible.store import BibleStore
from aigod.rules.champions.models import ChampionRecord
from aigod.stats.reader import StatsReader
from aigod.studio.characters.store import CharacterStore

logger = logging.getLogger(__name__)

MAX_KINGDOM_PAGES = 200
MAX_RELIGION_PAGES = 100
MAX_WAR_PAGES = 200
MAX_UNIT_PAGES = 50
MAX_TIMELINE_EVENTS = 2000
TIMELINE_MIN_IMPORTANCE = 40
NOTABLE_EVENT_IMPORTANCE = 60
MAX_CHART_POINTS = 60

_BYLINE_RE = re.compile(
    r"^_(?P<kind>[^_]+) by (?P<author>.+?), year (?P<year>-?\d+); written by (?P<god>.+)_$"
)
_KING_EVENTS = frozenset(
    {"king_new", "king_left", "king_fled_capital", "king_fled_city", "king_dead", "king_killed"}
)
_KINGDOM_NAME_EVENTS = frozenset(
    {
        "kingdom_new",
        "kingdom_destroyed",
        "kingdom_shattered",
        "kingdom_fractured",
        "city_new",
        "city_destroyed",
        *_KING_EVENTS,
    }
)
_WAR_START_EVENTS = frozenset({"diplomacy_war_started", "total_war_started"})


@dataclass(frozen=True)
class EventRef:
    """Compact event projection stored inside `WikiData`."""

    seq: int
    type: str
    source: str
    year: int
    text: str
    importance: int
    caused_by: str | None
    kingdom_ids: tuple[int, ...]
    actor_ids: tuple[int, ...]


@dataclass(frozen=True)
class KingdomEntry:
    """One kingdom wiki entry."""

    kingdom_id: int
    name: str
    population: int | None
    created_year: int | None
    color_hex: str | None
    from_snapshot: bool
    king_actor_ids: tuple[int, ...]
    war_ids: tuple[int, ...]
    events: tuple[EventRef, ...]


@dataclass(frozen=True)
class ReligionEntry:
    """One religion wiki entry."""

    religion_id: int
    name: str
    population: int | None
    created_year: int | None
    color_hex: str | None
    from_snapshot: bool
    events: tuple[EventRef, ...]


@dataclass(frozen=True)
class WarEntry:
    """One war wiki entry."""

    war_id: int
    title: str
    is_total_war: bool
    kingdom_ids: tuple[int, ...]
    attacker_name: str
    defender_name: str
    start_year: int | None
    end_year: int | None
    ongoing: bool
    caused_by: str | None
    events: tuple[EventRef, ...]


@dataclass(frozen=True)
class ChampionInfo:
    """Champion summary displayed on god and unit pages."""

    god_id: str
    actor_id: int
    name: str
    title: str
    named_year: int
    state: str
    fell_year: int | None


@dataclass(frozen=True)
class ProphecyInfo:
    """Prophecy summary displayed on a god page."""

    prophecy_id: str
    god_id: str
    text: str
    deadline_year: int
    stake: int
    state: str
    resolved_year: int | None
    payout: int


@dataclass(frozen=True)
class GodEntry:
    """One god wiki entry."""

    god_id: str
    display_name: str
    title: str | None
    domain: str | None
    personality: str | None
    color_hex: str | None
    catchphrases: tuple[str, ...]
    champions: tuple[ChampionInfo, ...]
    prophecies: tuple[ProphecyInfo, ...]
    book_ids: tuple[int, ...]
    events: tuple[EventRef, ...]


@dataclass(frozen=True)
class UnitEntry:
    """One notable unit wiki entry."""

    actor_id: int
    name: str
    importance_sum: int
    roles: tuple[str, ...]
    kingdom_ids: tuple[int, ...]
    book_ids: tuple[int, ...]
    events: tuple[EventRef, ...]


@dataclass(frozen=True)
class BookEntry:
    """One book wiki entry."""

    book_id: int
    name: str
    kind: str
    year: int
    god_id: str
    god_name: str
    author_name: str
    author_actor_id: int | None
    text: str


@dataclass(frozen=True)
class WikiData:
    """Complete in-memory wiki model ready for pure HTML/SVG rendering."""

    episode_id: str
    scenario_id: str | None
    started_wall: str
    ended_wall: str | None
    latest_year: int
    has_snapshot: bool
    snapshot_wall: str | None
    snapshot_year: int | None
    kingdoms: tuple[KingdomEntry, ...]
    gods: tuple[GodEntry, ...]
    wars: tuple[WarEntry, ...]
    religions: tuple[ReligionEntry, ...]
    units: tuple[UnitEntry, ...]
    books: tuple[BookEntry, ...]
    timeline: tuple[EventRef, ...]
    timeline_dropped: int
    bible_sections: dict[str, str]
    world_chart: ChartData | None
    kingdom_charts: dict[int, tuple[ChartData, ...]]
    stats_note: str | None
    skipped: dict[str, int] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()


def load_wiki_data(
    episode: Episode | str | Path,
    *,
    data_dir: str | Path | None = None,
    stats_path: str | Path | None = None,
) -> WikiData:
    """Load all episode, lore, character, and stats inputs into `WikiData`."""
    ep = episode if isinstance(episode, Episode) else Episode.open(episode)
    warnings: list[str] = []
    skipped: dict[str, int] = {}

    events = _load_events(ep.path, warnings)
    decisions = _load_decisions(ep.path, warnings)
    champions, prophecies = _load_rules(ep.path, warnings)
    snapshot_meta = _load_world_final(ep.path, warnings)

    resolved_data = _resolve_data_dir(ep.path, data_dir)
    bible_sections = _load_bible(resolved_data) if resolved_data is not None else {}
    books_raw = _load_books(resolved_data) if resolved_data is not None else []
    sheets = _load_sheets(resolved_data) if resolved_data is not None else {}

    snapshot_year = snapshot_meta["year"] if snapshot_meta is not None else None
    event_max_year = max((e.year for e in events if e.year > 0), default=0)
    latest_year = max(snapshot_year or 0, event_max_year)

    author_links = _collect_book_authors(events, decisions, books_raw)
    books = _build_books(books_raw, author_links, sheets)

    kingdoms, skipped_kingdoms = _build_kingdoms(events, snapshot_meta, warnings, skipped)
    religions, skipped_religions = _build_religions(events, snapshot_meta, warnings, skipped)
    del skipped_kingdoms, skipped_religions

    wars = _build_wars(events, latest_year, warnings, skipped)
    wars_by_kingdom: dict[int, list[int]] = defaultdict(list)
    for war in wars:
        for kid in war.kingdom_ids:
            if war.war_id not in wars_by_kingdom[kid]:
                wars_by_kingdom[kid].append(war.war_id)
    kingdoms = [
        KingdomEntry(
            kingdom_id=k.kingdom_id,
            name=k.name,
            population=k.population,
            created_year=k.created_year,
            color_hex=k.color_hex,
            from_snapshot=k.from_snapshot,
            king_actor_ids=k.king_actor_ids,
            war_ids=tuple(wars_by_kingdom.get(k.kingdom_id, ())),
            events=k.events,
        )
        for k in kingdoms
    ]
    units = _build_units(events, champions, books, author_links, warnings, skipped)
    gods = _build_gods(ep, events, sheets, champions, prophecies, books)
    timeline, timeline_dropped = _build_timeline(events, warnings, skipped)

    world_chart, kingdom_charts, stats_note = _load_charts(stats_path, kingdoms, warnings)

    return WikiData(
        episode_id=ep.record.episode_id,
        scenario_id=ep.record.scenario_id,
        started_wall=format_wall_time(ep.record.started_wall),
        ended_wall=(
            format_wall_time(ep.record.ended_wall) if ep.record.ended_wall is not None else None
        ),
        latest_year=latest_year,
        has_snapshot=snapshot_meta is not None,
        snapshot_wall=snapshot_meta["taken_wall"] if snapshot_meta is not None else None,
        snapshot_year=snapshot_year,
        kingdoms=tuple(kingdoms),
        gods=tuple(gods),
        wars=tuple(wars),
        religions=tuple(religions),
        units=tuple(units),
        books=tuple(books),
        timeline=tuple(timeline),
        timeline_dropped=timeline_dropped,
        bible_sections=bible_sections,
        world_chart=world_chart,
        kingdom_charts=kingdom_charts,
        stats_note=stats_note,
        skipped=skipped,
        warnings=tuple(warnings),
    )


def _resolve_data_dir(ep_path: Path, explicit: str | Path | None) -> Path | None:
    if explicit is not None:
        return Path(explicit)
    sibling = ep_path.parent.parent / "data"
    if sibling.is_dir():
        return sibling
    return None


def _to_ref(event: Event) -> EventRef:
    return EventRef(
        seq=event.seq,
        type=event.type,
        source=event.source.value,
        year=event.year,
        text=event.text,
        importance=event.importance,
        caused_by=event.caused_by,
        kingdom_ids=tuple(event.kingdom_ids),
        actor_ids=tuple(event.actor_ids),
    )


def _load_events(ep_path: Path, warnings: list[str]) -> list[Event]:
    path = ep_path / "events.jsonl"
    if not path.is_file():
        warnings.append("events.jsonl not found; event sections are empty.")
        return []
    try:
        events = list(JsonlReader(path, Event))
    except (HubError, ValidationError, ValueError, UnicodeDecodeError) as exc:
        logger.warning("could not read events.jsonl in %s: %s", ep_path, exc)
        warnings.append(f"events.jsonl could not be fully parsed: {exc}")
        return []
    events.sort(key=lambda e: e.seq)
    return events


def _load_decisions(ep_path: Path, warnings: list[str]) -> list[ActionRecord]:
    path = ep_path / "decisions.jsonl"
    if not path.is_file():
        return []
    try:
        return list(JsonlReader(path, ActionRecord))
    except (HubError, ValidationError, ValueError, UnicodeDecodeError) as exc:
        logger.warning("could not read decisions.jsonl in %s: %s", ep_path, exc)
        warnings.append(f"decisions.jsonl skipped: {exc}")
        return []


def _load_rules(
    ep_path: Path, warnings: list[str]
) -> tuple[list[ChampionInfo], list[ProphecyInfo]]:
    path = ep_path / "rules.json"
    if not path.is_file():
        return [], []
    raw = path.read_text(encoding="utf-8", errors="replace").strip()
    if not raw:
        return [], []
    try:
        data = json.loads(raw)
    except ValueError as exc:
        warnings.append(f"rules.json could not be parsed: {exc}")
        return [], []
    if not isinstance(data, dict):
        return [], []

    champions: list[ChampionInfo] = []
    seen_champions: set[tuple[str, int, int]] = set()
    champ_block = data.get("champions")
    if isinstance(champ_block, dict):
        gods_map = champ_block.get("gods")
        if isinstance(gods_map, dict):
            for god_id, row in gods_map.items():
                if GOD_ID_RE.fullmatch(god_id) is None:
                    warnings.append(f"rules.json skipped champion with invalid god id {god_id!r}")
                    continue
                try:
                    rec = ChampionRecord.load(god_id, row)
                except (KeyError, TypeError, ValueError):
                    continue
                key = (rec.god_id, rec.actor_id, rec.named_year)
                seen_champions.add(key)
                champions.append(
                    ChampionInfo(
                        god_id=rec.god_id,
                        actor_id=rec.actor_id,
                        name=rec.name,
                        title=rec.title,
                        named_year=rec.named_year,
                        state=rec.state.value,
                        fell_year=rec.fell_year,
                    )
                )
        history = champ_block.get("history")
        if isinstance(history, list):
            for row in history:
                if not isinstance(row, dict):
                    continue
                god_id = row.get("god_id")
                if not isinstance(god_id, str) or GOD_ID_RE.fullmatch(god_id) is None:
                    warnings.append(f"rules.json skipped champion with invalid god id {god_id!r}")
                    continue
                try:
                    rec = ChampionRecord.load(god_id, {**row, "state": row.get("state", "fallen")})
                except (KeyError, TypeError, ValueError):
                    continue
                key = (rec.god_id, rec.actor_id, rec.named_year)
                if key in seen_champions:
                    continue
                seen_champions.add(key)
                champions.append(
                    ChampionInfo(
                        god_id=rec.god_id,
                        actor_id=rec.actor_id,
                        name=rec.name,
                        title=rec.title,
                        named_year=rec.named_year,
                        state=rec.state.value,
                        fell_year=rec.fell_year,
                    )
                )

    prophecies: list[ProphecyInfo] = []
    proph_block = data.get("prophecies")
    if isinstance(proph_block, dict):
        items = proph_block.get("items")
        if isinstance(items, dict):
            for row in items.values():
                if not isinstance(row, dict) or "prophecy" not in row:
                    continue
                try:
                    prophecy = Prophecy.model_validate(row["prophecy"])
                except (ValidationError, ValueError):
                    continue
                payout_raw = row.get("payout", 0)
                payout = (
                    int(payout_raw)
                    if isinstance(payout_raw, int) and not isinstance(payout_raw, bool)
                    else 0
                )
                prophecies.append(
                    ProphecyInfo(
                        prophecy_id=prophecy.prophecy_id,
                        god_id=prophecy.god_id,
                        text=prophecy.text,
                        deadline_year=prophecy.deadline_year,
                        stake=prophecy.stake,
                        state=prophecy.state.value,
                        resolved_year=prophecy.resolved_year,
                        payout=payout,
                    )
                )

    champions.sort(key=lambda c: (c.named_year, c.god_id, c.actor_id))
    prophecies.sort(key=lambda p: (p.deadline_year, p.prophecy_id))
    return champions, prophecies


def _load_world_final(ep_path: Path, warnings: list[str]) -> dict[str, Any] | None:
    path = ep_path / WORLD_FINAL_FILENAME
    if not path.is_file():
        return None
    try:
        raw = path.read_text(encoding="utf-8", errors="replace").strip()
        data = json.loads(raw)
    except (OSError, ValueError) as exc:
        warnings.append(f"world_final.json could not be parsed: {exc}")
        return None
    if not isinstance(data, dict) or not isinstance(data.get("metas"), dict):
        warnings.append("world_final.json is malformed and was ignored")
        return None

    year = data.get("year")
    parsed_year = year if isinstance(year, int) and not isinstance(year, bool) else 0
    taken_wall = data.get("taken_wall")
    parsed_wall = taken_wall if isinstance(taken_wall, str) and taken_wall else None

    metas: dict[str, list[MetaSummary]] = {}
    for meta_type, rows in data["metas"].items():
        if not isinstance(meta_type, str) or not isinstance(rows, list):
            continue
        parsed_rows: list[MetaSummary] = []
        for item in rows:
            try:
                parsed_rows.append(MetaSummary.model_validate(item))
            except (ValidationError, ValueError):
                continue
        metas[meta_type] = parsed_rows

    return {"taken_wall": parsed_wall, "year": parsed_year, "metas": metas}


def _load_bible(data_dir: Path) -> dict[str, str]:
    store = BibleStore(data_dir)
    sections: dict[str, str] = {}
    for item in store.list_sections():
        name = item["section"]
        content = store.read_section(name).strip()
        if content:
            sections[name] = content
    return sections


def _load_books(data_dir: Path) -> list[dict[str, Any]]:
    store = BookStore(data_dir)
    entries: list[dict[str, Any]] = []
    offset = 0
    while True:
        page = store.list(limit=100, offset=offset)
        batch = page.get("books", [])
        if not batch:
            break
        for item in batch:
            book_id = item["book_id"]
            full = store.read(book_id)
            if full is None:
                continue
            byline_author, byline_god = _parse_book_byline(store.book_path(book_id))
            full["author_name"] = byline_author or "Unknown author"
            full["god_name"] = byline_god or full["god_id"]
            entries.append(full)
        if not page.get("has_more"):
            break
        offset += len(batch)
    entries.sort(key=lambda b: (b["year"], b["book_id"]))
    return entries


def _parse_book_byline(path: Path) -> tuple[str | None, str | None]:
    if not path.is_file():
        return None, None
    lines = path.read_text(encoding="utf-8", errors="replace").split("\n")
    if len(lines) < 2:
        return None, None
    match = _BYLINE_RE.fullmatch(lines[1].strip())
    if match is None:
        return None, None
    return match.group("author"), match.group("god")


def _load_sheets(data_dir: Path) -> dict[str, CharacterSheet]:
    store = CharacterStore(data_dir)
    return {sheet.god_id: sheet for sheet in store.list_sheets()}


def _collect_book_authors(
    events: list[Event],
    decisions: list[ActionRecord],
    books_raw: list[dict[str, Any]],
) -> dict[int, int]:
    """Map `book_id -> author_actor_id` using `god_action` events and `decisions.jsonl`."""
    candidates: list[tuple[str, int, str | None, int]] = []
    for event in events:
        if event.type != "god_action":
            continue
        if event.params.get("tool") != "write_book":
            continue
        args = event.params.get("args")
        if not isinstance(args, dict):
            continue
        actor_id = args.get("author_actor_id")
        if _is_int(actor_id) and event.caused_by:
            title = args.get("title")
            clean_title = title if isinstance(title, str) else None
            candidates.append((event.caused_by, event.year, clean_title, int(actor_id)))

    for rec in decisions:
        if rec.tool != "write_book" or not rec.ok:
            continue
        actor_id = rec.args.get("author_actor_id")
        if _is_int(actor_id):
            title = rec.args.get("title")
            year = rec.year if rec.year is not None else 0
            candidates.append(
                (rec.god_id, year, title if isinstance(title, str) else None, int(actor_id))
            )

    mapping: dict[int, int] = {}
    for book in books_raw:
        book_id = book["book_id"]
        for god_id, year, title, actor_id in candidates:
            if god_id == book["god_id"] and (
                (title is not None and title == book["name"]) or year == book["year"]
            ):
                mapping[book_id] = actor_id
                break
    return mapping


def _build_books(
    books_raw: list[dict[str, Any]],
    author_links: dict[int, int],
    sheets: dict[str, CharacterSheet],
) -> list[BookEntry]:
    result: list[BookEntry] = []
    for raw in books_raw:
        book_id = int(raw["book_id"])
        god_id = str(raw["god_id"])
        sheet = sheets.get(god_id)
        god_name = raw.get("god_name") or (sheet.name if sheet is not None else god_id)
        result.append(
            BookEntry(
                book_id=book_id,
                name=str(raw["name"]),
                kind=str(raw["kind"]),
                year=int(raw["year"]),
                god_id=god_id,
                god_name=str(god_name),
                author_name=str(raw.get("author_name") or "Unknown author"),
                author_actor_id=author_links.get(book_id),
                text=str(raw["text"]),
            )
        )
    return result


def _build_kingdoms(
    events: list[Event],
    snapshot_meta: dict[str, Any] | None,
    warnings: list[str],
    skipped: dict[str, int],
) -> tuple[list[KingdomEntry], int]:
    snap_by_id: dict[int, MetaSummary] = {}
    if snapshot_meta is not None:
        for item in snapshot_meta["metas"].get("kingdom", []):
            snap_by_id[item.id] = item

    inferred_names: dict[int, str] = {}
    inferred_created: dict[int, int] = {}
    kings_by_kingdom: dict[int, list[int]] = defaultdict(list)
    events_by_kingdom: dict[int, list[EventRef]] = defaultdict(list)

    for event in events:
        ref = _to_ref(event)
        for kid in event.kingdom_ids:
            events_by_kingdom[kid].append(ref)
        if event.type in _KINGDOM_NAME_EVENTS and len(event.kingdom_ids) == 1:
            kid = event.kingdom_ids[0]
            name = _str_param(event.params, "special1")
            if name and kid not in inferred_names:
                inferred_names[kid] = name
            if event.type == "kingdom_new" and event.year > 0 and kid not in inferred_created:
                inferred_created[kid] = event.year
        elif event.type in _WAR_START_EVENTS or event.type == "diplomacy_war_ended":
            if len(event.kingdom_ids) >= 1:
                s1 = _str_param(event.params, "special1")
                if s1 and event.kingdom_ids[0] not in inferred_names:
                    inferred_names[event.kingdom_ids[0]] = s1
            if len(event.kingdom_ids) >= 2:
                s2 = _str_param(event.params, "special2")
                if s2 and event.kingdom_ids[1] not in inferred_names:
                    inferred_names[event.kingdom_ids[1]] = s2

        if event.type == "king_new" and event.kingdom_ids and event.actor_ids:
            kid = event.kingdom_ids[0]
            for aid in event.actor_ids:
                if aid not in kings_by_kingdom[kid]:
                    kings_by_kingdom[kid].append(aid)

    all_ids = sorted(set(snap_by_id) | set(events_by_kingdom))
    preliminary: list[KingdomEntry] = []
    for kid in all_ids:
        snap = snap_by_id.get(kid)
        name = snap.name if snap is not None else inferred_names.get(kid, f"Kingdom {kid}")
        preliminary.append(
            KingdomEntry(
                kingdom_id=kid,
                name=name,
                population=snap.population if snap is not None else None,
                created_year=(snap.created_year if snap is not None else inferred_created.get(kid)),
                color_hex=snap.color_hex if snap is not None else None,
                from_snapshot=snap is not None,
                king_actor_ids=tuple(kings_by_kingdom.get(kid, ())),
                war_ids=(),
                events=tuple(events_by_kingdom.get(kid, ())),
            )
        )

    preliminary.sort(
        key=lambda k: (
            0 if k.from_snapshot else 1,
            -(k.population if k.population is not None else 0),
            k.kingdom_id,
        )
    )
    dropped = max(0, len(preliminary) - MAX_KINGDOM_PAGES)
    if dropped:
        skipped["kingdoms"] = dropped
        warnings.append(f"Kingdom pages capped at {MAX_KINGDOM_PAGES}: {dropped} dropped.")
    return preliminary[:MAX_KINGDOM_PAGES], dropped


def _build_religions(
    events: list[Event],
    snapshot_meta: dict[str, Any] | None,
    warnings: list[str],
    skipped: dict[str, int],
) -> tuple[list[ReligionEntry], int]:
    snap_by_id: dict[int, MetaSummary] = {}
    if snapshot_meta is not None:
        for item in snapshot_meta["metas"].get("religion", []):
            snap_by_id[item.id] = item

    inferred_names: dict[int, str] = {}
    inferred_created: dict[int, int] = {}
    events_by_rel: dict[int, list[EventRef]] = defaultdict(list)

    for event in events:
        rid = _religion_id_from_event(event)
        if rid is None:
            continue
        events_by_rel[rid].append(_to_ref(event))
        name = _str_param(event.params, "religion_name") or _str_param(event.params, "special1")
        if name and rid not in inferred_names:
            inferred_names[rid] = name
        if event.year > 0 and rid not in inferred_created:
            inferred_created[rid] = event.year

    all_ids = sorted(set(snap_by_id) | set(events_by_rel))
    preliminary: list[ReligionEntry] = []
    for rid in all_ids:
        snap = snap_by_id.get(rid)
        name = snap.name if snap is not None else inferred_names.get(rid, f"Religion {rid}")
        preliminary.append(
            ReligionEntry(
                religion_id=rid,
                name=name,
                population=snap.population if snap is not None else None,
                created_year=(snap.created_year if snap is not None else inferred_created.get(rid)),
                color_hex=snap.color_hex if snap is not None else None,
                from_snapshot=snap is not None,
                events=tuple(events_by_rel.get(rid, ())),
            )
        )

    preliminary.sort(
        key=lambda r: (
            0 if r.from_snapshot else 1,
            -(r.population if r.population is not None else 0),
            r.religion_id,
        )
    )
    dropped = max(0, len(preliminary) - MAX_RELIGION_PAGES)
    if dropped:
        skipped["religions"] = dropped
        warnings.append(f"Religion pages capped at {MAX_RELIGION_PAGES}: {dropped} dropped.")
    return preliminary[:MAX_RELIGION_PAGES], dropped


def _religion_id_from_event(event: Event) -> int | None:
    rid = event.params.get("religion_id")
    if _is_int(rid):
        return int(rid)
    if "religion" in event.type:
        raw_id = event.params.get("id")
        if _is_int(raw_id):
            return int(raw_id)
    return None


@dataclass
class _MutableWar:
    war_id: int
    is_total_war: bool
    kingdom_ids: tuple[int, ...]
    attacker_name: str
    defender_name: str
    start_year: int | None
    end_year: int | None
    ongoing: bool
    caused_by: str | None
    events: list[EventRef]


def _build_wars(
    events: list[Event],
    latest_year: int,
    warnings: list[str],
    skipped: dict[str, int],
) -> list[WarEntry]:
    wars: list[_MutableWar] = []
    open_wars: list[_MutableWar] = []
    next_id = 1

    for event in events:
        if event.type in _WAR_START_EVENTS:
            is_total = event.type == "total_war_started"
            kids = tuple(event.kingdom_ids)
            attacker = _str_param(event.params, "special1") or (
                f"Kingdom {kids[0]}" if len(kids) >= 1 else "Unknown"
            )
            defender = _str_param(event.params, "special2") or (
                f"Kingdom {kids[1]}" if len(kids) >= 2 else ("All" if is_total else "Unknown")
            )
            war = _MutableWar(
                war_id=next_id,
                is_total_war=is_total,
                kingdom_ids=kids,
                attacker_name=attacker,
                defender_name=defender,
                start_year=event.year,
                end_year=None,
                ongoing=True,
                caused_by=event.caused_by,
                events=[_to_ref(event)],
            )
            next_id += 1
            wars.append(war)
            open_wars.append(war)
        elif event.type == "diplomacy_war_ended":
            matched = _match_open_war(open_wars, event)
            if matched is not None:
                open_wars.remove(matched)
                matched.end_year = event.year
                matched.ongoing = False
                matched.events.append(_to_ref(event))
            else:
                kids = tuple(event.kingdom_ids)
                attacker = _str_param(event.params, "special1") or (
                    f"Kingdom {kids[0]}" if len(kids) >= 1 else "Unknown"
                )
                defender = _str_param(event.params, "special2") or (
                    f"Kingdom {kids[1]}" if len(kids) >= 2 else "Unknown"
                )
                war = _MutableWar(
                    war_id=next_id,
                    is_total_war=False,
                    kingdom_ids=kids,
                    attacker_name=attacker,
                    defender_name=defender,
                    start_year=None,
                    end_year=event.year,
                    ongoing=False,
                    caused_by=event.caused_by,
                    events=[_to_ref(event)],
                )
                next_id += 1
                wars.append(war)

    # Cap at 200: keep newest wars, drop oldest with a note.
    if len(wars) > MAX_WAR_PAGES:
        dropped = len(wars) - MAX_WAR_PAGES
        skipped["wars"] = dropped
        warnings.append(f"War pages capped at {MAX_WAR_PAGES}: {dropped} oldest dropped.")
        wars = wars[-MAX_WAR_PAGES:]

    entries: list[WarEntry] = []
    for war in wars:
        title = (
            f"Total War of {war.attacker_name}"
            if war.is_total_war and war.defender_name in ("All", "Unknown")
            else f"War: {war.attacker_name} vs {war.defender_name}"
        )
        entries.append(
            WarEntry(
                war_id=war.war_id,
                title=title,
                is_total_war=war.is_total_war,
                kingdom_ids=war.kingdom_ids,
                attacker_name=war.attacker_name,
                defender_name=war.defender_name,
                start_year=war.start_year,
                end_year=war.end_year if not war.ongoing else latest_year,
                ongoing=war.ongoing,
                caused_by=war.caused_by,
                events=tuple(war.events),
            )
        )
    return entries


def _match_open_war(open_wars: list[_MutableWar], event: Event) -> _MutableWar | None:
    end_kids = frozenset(event.kingdom_ids)
    if end_kids:
        for war in open_wars:
            if frozenset(war.kingdom_ids) == end_kids:
                return war
        for war in open_wars:
            war_kids = frozenset(war.kingdom_ids)
            if war.is_total_war and war_kids and (war_kids <= end_kids or end_kids <= war_kids):
                return war
        return None
    s1 = _str_param(event.params, "special1")
    s2 = _str_param(event.params, "special2")
    end_names = frozenset(name for name in (s1, s2) if name)
    if end_names:
        for war in open_wars:
            war_names = frozenset(
                name
                for name in (war.attacker_name, war.defender_name)
                if name not in ("", "Unknown", "All")
            )
            if war_names == end_names:
                return war
    return None


def _build_units(
    events: list[Event],
    champions: list[ChampionInfo],
    books: list[BookEntry],
    author_links: dict[int, int],
    warnings: list[str],
    skipped: dict[str, int],
) -> list[UnitEntry]:
    candidates: set[int] = set()
    importance_sum: dict[int, int] = defaultdict(int)
    event_count: dict[int, int] = defaultdict(int)
    events_by_unit: dict[int, list[EventRef]] = defaultdict(list)
    kingdoms_by_unit: dict[int, set[int]] = defaultdict(set)
    roles_by_unit: dict[int, set[str]] = defaultdict(set)
    names_by_unit: dict[int, str] = {}

    for champ in champions:
        candidates.add(champ.actor_id)
        roles_by_unit[champ.actor_id].add(f"Champion of {champ.god_id}")
        names_by_unit.setdefault(champ.actor_id, champ.name)

    for book_id, actor_id in author_links.items():
        candidates.add(actor_id)
        roles_by_unit[actor_id].add("Author")
        for book in books:
            if (
                book.book_id == book_id
                and book.author_name
                and book.author_name != "Unknown author"
            ):
                names_by_unit.setdefault(actor_id, book.author_name)

    for event in events:
        ref = _to_ref(event)
        referenced: set[int] = set(event.actor_ids)

        if event.type == "champion_named":
            aid = event.params.get("actor_id")
            if _is_int(aid):
                referenced.add(int(aid))
                candidates.add(int(aid))
                god_id = _str_param(event.params, "god_id")
                roles_by_unit[int(aid)].add(f"Champion of {god_id}" if god_id else "Champion")
                cname = _str_param(event.params, "name")
                if cname:
                    names_by_unit.setdefault(int(aid), cname)

        if event.type == "god_action" and event.params.get("tool") == "write_book":
            args = event.params.get("args")
            if isinstance(args, dict) and _is_int(args.get("author_actor_id")):
                aid = int(args["author_actor_id"])
                referenced.add(aid)
                candidates.add(aid)
                roles_by_unit[aid].add("Author")

        if event.type == "king_new":
            for aid in event.actor_ids:
                candidates.add(aid)
                roles_by_unit[aid].add("King")

        if event.importance >= NOTABLE_EVENT_IMPORTANCE:
            for aid in referenced:
                candidates.add(aid)

        for aid in referenced:
            importance_sum[aid] += event.importance
            event_count[aid] += 1
            events_by_unit[aid].append(ref)
            kingdoms_by_unit[aid].update(event.kingdom_ids)

        if event.type in _KING_EVENTS or event.type in ("favorite_dead", "favorite_killed"):
            if event.actor_ids:
                s2 = _str_param(event.params, "special2")
                if s2:
                    names_by_unit.setdefault(event.actor_ids[0], s2)
            if len(event.actor_ids) >= 2:
                s3 = _str_param(event.params, "special3")
                if s3:
                    names_by_unit.setdefault(event.actor_ids[1], s3)

    ranked_ids = sorted(
        candidates,
        key=lambda aid: (-importance_sum[aid], -event_count[aid], aid),
    )
    if len(ranked_ids) > MAX_UNIT_PAGES:
        dropped = len(ranked_ids) - MAX_UNIT_PAGES
        skipped["units"] = dropped
        warnings.append(f"Notable unit pages capped at {MAX_UNIT_PAGES}: {dropped} dropped.")
    kept_ids = ranked_ids[:MAX_UNIT_PAGES]

    books_by_unit: dict[int, list[int]] = defaultdict(list)
    for book in books:
        if book.author_actor_id is not None:
            books_by_unit[book.author_actor_id].append(book.book_id)

    units: list[UnitEntry] = []
    for aid in kept_ids:
        units.append(
            UnitEntry(
                actor_id=aid,
                name=names_by_unit.get(aid, f"Unit {aid}"),
                importance_sum=importance_sum[aid],
                roles=tuple(sorted(roles_by_unit.get(aid, set()))),
                kingdom_ids=tuple(sorted(kingdoms_by_unit.get(aid, set()))),
                book_ids=tuple(books_by_unit.get(aid, ())),
                events=tuple(events_by_unit.get(aid, ())),
            )
        )
    return units


def _build_gods(
    ep: Episode,
    events: list[Event],
    sheets: dict[str, CharacterSheet],
    champions: list[ChampionInfo],
    prophecies: list[ProphecyInfo],
    books: list[BookEntry],
) -> list[GodEntry]:
    god_ids = {god_id for god_id in ep.record.gods if GOD_ID_RE.fullmatch(god_id)}
    god_ids.update(sheets.keys())
    for event in events:
        if event.caused_by and event.caused_by != "nature":
            god_ids.add(event.caused_by)
    for champ in champions:
        god_ids.add(champ.god_id)
    for proph in prophecies:
        god_ids.add(proph.god_id)
    god_ids.update(book.god_id for book in books if GOD_ID_RE.fullmatch(book.god_id))

    events_by_god: dict[str, list[EventRef]] = defaultdict(list)
    for event in events:
        if event.caused_by and event.caused_by != "nature":
            events_by_god[event.caused_by].append(_to_ref(event))

    result: list[GodEntry] = []
    for god_id in sorted(god_ids):
        sheet = sheets.get(god_id)
        result.append(
            GodEntry(
                god_id=god_id,
                display_name=sheet.name if sheet is not None else god_id,
                title=sheet.title if sheet is not None else None,
                domain=sheet.domain if sheet is not None else None,
                personality=sheet.personality if sheet is not None else None,
                color_hex=sheet.color_hex if sheet is not None else None,
                catchphrases=tuple(sheet.catchphrases) if sheet is not None else (),
                champions=tuple(c for c in champions if c.god_id == god_id),
                prophecies=tuple(p for p in prophecies if p.god_id == god_id),
                book_ids=tuple(b.book_id for b in books if b.god_id == god_id),
                events=tuple(events_by_god.get(god_id, ())),
            )
        )
    return result


def _build_timeline(
    events: list[Event],
    warnings: list[str],
    skipped: dict[str, int],
) -> tuple[list[EventRef], int]:
    notable = [_to_ref(e) for e in events if e.importance >= TIMELINE_MIN_IMPORTANCE]
    dropped = max(0, len(notable) - MAX_TIMELINE_EVENTS)
    if dropped:
        skipped["timeline_events"] = dropped
        warnings.append(
            f"Timeline capped at {MAX_TIMELINE_EVENTS} events (importance >= "
            f"{TIMELINE_MIN_IMPORTANCE}): {dropped} oldest dropped."
        )
        notable = notable[-MAX_TIMELINE_EVENTS:]
    return notable, dropped


def _load_charts(
    stats_path: str | Path | None,
    kingdoms: list[KingdomEntry],
    warnings: list[str],
) -> tuple[ChartData | None, dict[int, tuple[ChartData, ...]], str | None]:
    if stats_path is None:
        note = "Charts skipped: no stats.s3db path configured."
        warnings.append(note)
        return None, {}, note
    path = Path(stats_path)
    if not path.is_file():
        note = f"Charts skipped: stats database not found at {path.name}."
        warnings.append(note)
        return None, {}, note

    reader = StatsReader(path)
    world_chart: ChartData | None = None
    kingdom_charts: dict[int, tuple[ChartData, ...]] = {}
    note: str | None = None
    try:
        try:
            world_points = reader.series("World", 0, "population_civ", max_points=MAX_CHART_POINTS)
            if world_points:
                world_chart = make_single_series_chart(
                    title="World Civilized Population",
                    y_label="Population",
                    series_label="World Population",
                    points=world_points,
                    color=DEFAULT_PALETTE[0],
                )
        except HubError as exc:
            if exc.code.value != "BAD_ARGS":
                raise
        # Query per-kingdom charts (population + chosen fields).
        for kingdom in kingdoms:
            charts_for_k: list[ChartData] = []
            pop_color = safe_hex_color(kingdom.color_hex, DEFAULT_PALETTE[0])
            for field_name, y_label, color, skip_if_all_zero in (
                ("population", "Population", pop_color, False),
                ("deaths", "Deaths", DEFAULT_PALETTE[1], False),
                ("army", "Army", DEFAULT_PALETTE[2], True),
            ):
                try:
                    pts = reader.series(
                        "Kingdom",
                        kingdom.kingdom_id,
                        field_name,
                        max_points=MAX_CHART_POINTS,
                    )
                except HubError as exc:
                    if exc.code.value == "BAD_ARGS":
                        continue
                    raise
                chart = make_single_series_chart(
                    title=f"{kingdom.name} — {y_label}",
                    y_label=y_label,
                    series_label=y_label,
                    points=pts,
                    color=color,
                )
                if chart is None:
                    continue
                if skip_if_all_zero and all(val == 0 for _, val in chart.series[0].points):
                    continue
                charts_for_k.append(chart)
            if charts_for_k:
                kingdom_charts[kingdom.kingdom_id] = tuple(charts_for_k)
    except (HubError, sqlite3.Error, OSError, TypeError, ValueError) as exc:
        logger.warning("stats database unreadable (%s); skipping charts: %s", path, exc)
        note = f"Charts skipped: stats database could not be read ({exc})."
        warnings.append(note)
        return None, {}, note
    finally:
        reader.close()

    return world_chart, kingdom_charts, note


def _str_param(params: dict[str, Any], key: str) -> str | None:
    val = params.get(key)
    if isinstance(val, str):
        stripped = val.strip()
        if stripped:
            return stripped
    return None


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)
