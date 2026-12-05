"""Shared test fixtures for `tests/lore/wiki/`."""

from __future__ import annotations

import importlib.util
import json
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Any

from aigod.contracts.common import Emotion
from aigod.contracts.events import Attribution, Event, EventSource
from aigod.contracts.studio import CharacterSheet, CreatedWith, Voice
from aigod.core.episode import Episode
from aigod.lore.books.store import BookKind, BookStore
from aigod.memory.bible.store import BibleStore
from aigod.studio.characters.store import CharacterStore

STATS_BUILDER_PATH = Path(__file__).resolve().parents[2] / "fixtures" / "stats" / "build_fixture.py"


def load_stats_builder() -> ModuleType:
    spec = importlib.util.spec_from_file_location("wiki_stats_builder", STATS_BUILDER_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def make_episode(
    tmp_path: Path,
    *,
    slug: str = "wiki-test",
    gods: list[str] | None = None,
    events: list[Event] | None = None,
    world_final: dict[str, Any] | None = None,
    rules: dict[str, Any] | None = None,
) -> Episode:
    episodes_dir = tmp_path / "episodes"
    ep = Episode.create(
        episodes_dir,
        slug,
        scenario_id="last_pantheon",
        now=datetime(2026, 12, 4, 12, 0, 0, tzinfo=UTC),
    )
    ep.record.gods = list(gods) if gods is not None else ["ignis"]
    ep.record.ended_wall = datetime(2026, 12, 4, 12, 30, 0, tzinfo=UTC)
    ep.save()

    if events:
        lines = "\n".join(event.model_dump_json() for event in events) + "\n"
        (ep.path / "events.jsonl").write_text(lines, encoding="utf-8", newline="\n")

    if world_final is not None:
        (ep.path / "world_final.json").write_text(
            json.dumps(world_final, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )

    if rules is not None:
        (ep.path / "rules.json").write_text(
            json.dumps(rules, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )

    return ep


def make_event(
    seq: int,
    event_type: str,
    *,
    year: int = 10,
    importance: int = 50,
    text: str | None = None,
    source: EventSource = EventSource.game,
    caused_by: str | None = None,
    kingdom_ids: list[int] | None = None,
    actor_ids: list[int] | None = None,
    params: dict[str, Any] | None = None,
) -> Event:
    return Event(
        seq=seq,
        type=event_type,
        source=source,
        year=year,
        game_time=float(year * 60),
        wall_time=datetime(2026, 12, 4, 12, 0, 0, tzinfo=UTC),
        rec_time=float(seq),
        kingdom_ids=kingdom_ids or [],
        actor_ids=actor_ids or [],
        text=text or f"Event {event_type} #{seq}",
        params=params or {},
        caused_by=caused_by,
        attribution=Attribution.direct if caused_by else Attribution.none,
        importance=importance,
    )


async def seed_data_dir(
    data_dir: Path,
    *,
    with_sheet: bool = True,
    with_book: bool = True,
    with_bible: bool = True,
) -> None:
    if with_sheet:
        chars = CharacterStore(data_dir)
        chars.save(
            CharacterSheet(
                god_id="ignis",
                name="Ignis",
                title="Architect of Ash",
                domain="fire and renewal",
                personality="proud and kind",
                appearance_prompt="embers",
                color_hex="#E8572A",
                voice=Voice(engine="kokoro", voice_id="am_adam"),
                catchphrases=["From ash, order."],
                portraits={Emotion.neutral: "portraits/neutral.png"},
                created_with=CreatedWith(image_backend="local_file", model="test", seed=1),
                version=1,
            )
        )
    if with_book:
        books = BookStore(data_dir)
        await books.save(
            book_id=7,
            name="Chronicle of Fire",
            kind=BookKind.history,
            text="A" * 210,
            author_name="Scribe Mira",
            god_id="ignis",
            god_name="Ignis",
            year=12,
        )
    if with_bible:
        bible = BibleStore(data_dir)
        await bible.append_line("history", "- Y12: First chronicle written.")
