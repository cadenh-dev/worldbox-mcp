"""D-16 windows, a disaster that matches the cast power, and power categories."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from aigod.contracts.config import ATTRIBUTION_CATEGORIES, ImportanceConfig
from aigod.contracts.events import Attribution, Event, EventSource
from aigod.core.config import load_importance
from aigod.events.attribution import MEMORY, Attributor

WALL = datetime(2026, 12, 4, 12, 0, 0, tzinfo=UTC)


def _action(**overrides: object) -> Event:
    data: dict[str, object] = {
        "seq": 1,
        "type": "god_action",
        "source": EventSource.hub,
        "year": 10,
        "game_time": 100.0,
        "wall_time": WALL,
        "x": 0,
        "y": 0,
        "text": "Ignis acted",
        "params": {"tool": "spawn", "args": {"actor_id": "orc"}, "category": "spawn_monster"},
        "caused_by": "ignis",
        "attribution": Attribution.direct,
        "importance": 30,
    }
    data.update(overrides)
    return Event.model_validate(data)


def _game(event_type: str, **overrides: object) -> Event:
    data: dict[str, object] = {
        "seq": 1,
        "type": event_type,
        "source": EventSource.game,
        "year": 10,
        "game_time": 100.0,
        "wall_time": WALL,
        "x": 0,
        "y": 0,
        "text": "Something happened",
        "params": {},
        "caused_by": None,
        "attribution": Attribution.none,
        "importance": 30,
    }
    data.update(overrides)
    return Event.model_validate(data)


def _attributor(config_dir) -> Attributor:
    loaded = load_importance(config_dir / "importance.toml")
    return Attributor(loaded.attribution, loaded.power_categories)


def test_in_range_is_heuristic_and_out_of_range_is_none(config_dir) -> None:
    attr = _attributor(config_dir)
    attr.remember(_action())
    close = attr.attribute(_game("king_killed", x=20, y=0))
    assert close == ("ignis", Attribution.heuristic)
    far = attr.attribute(_game("king_killed", x=21, y=0))
    assert far == (None, Attribution.none)


def test_two_years_is_in_range_and_three_is_not(config_dir) -> None:
    attr = _attributor(config_dir)
    attr.remember(_action())
    within = attr.attribute(_game("king_killed", year=12, game_time=200.0))
    assert within == ("ignis", Attribution.heuristic)
    beyond = attr.attribute(_game("king_killed", year=13, game_time=300.0))
    assert beyond == (None, Attribution.none)


def test_disaster_match_within_60_game_seconds_is_direct(config_dir) -> None:
    attr = _attributor(config_dir)
    attr.remember(
        _action(
            x=0,
            y=0,
            params={"tool": "cast", "args": {"power_id": "meteorite"}, "category": "disaster"},
        )
    )
    # Far from the cast, so the 20-tile window cannot explain a direct label.
    # game_time 160 is exactly 60 seconds after the cast at 100.
    on_time = _game("worldlog_disaster_meteorite", x=500, y=500, game_time=160.0, year=11)
    assert attr.attribute(on_time) == ("ignis", Attribution.direct)
    late = _game("worldlog_disaster_meteorite", x=500, y=500, game_time=161.0, year=11)
    assert attr.attribute(late) == (None, Attribution.none)


def test_bless_power_is_inferred_as_blessing(config_dir) -> None:
    attr = _attributor(config_dir)
    attr.remember(_action(params={"tool": "cast", "args": {"power_id": "bless"}}, caused_by="mira"))
    assert attr.attribute(_game("king_new")) == ("mira", Attribution.heuristic)


def test_cast_meteorite_attributes_city_destroyed(config_dir) -> None:
    """A cast with no category takes one from the [power_categories] table.

    The window is the god_action's year, game_time, x, and y.
    """
    attr = _attributor(config_dir)
    attr.remember(
        _action(
            x=10,
            y=20,
            year=10,
            game_time=1000.0,
            params={"tool": "cast", "args": {"power_id": "meteorite"}, "cost": 120},
        )
    )
    hit = attr.attribute(_game("city_destroyed", x=12, y=22, year=11, game_time=1100.0))
    assert hit == ("ignis", Attribution.heuristic)


def test_an_unlisted_power_has_no_category(config_dir) -> None:
    attr = _attributor(config_dir)
    attr.remember(
        _action(params={"tool": "cast", "args": {"power_id": "finger"}, "cost": 1}),
    )
    assert attr.attribute(_game("city_destroyed")) == (None, Attribution.none)


def test_first_power_category_match_wins() -> None:
    attr = Attributor(
        {"disaster": ["city_destroyed"], "blessing": ["king_new"]},
        {"meteorite*": "disaster", "meteorite_rain": "blessing"},
    )
    attr.remember(
        _action(params={"tool": "cast", "args": {"power_id": "meteorite_rain"}, "cost": 5})
    )
    assert attr.attribute(_game("city_destroyed")) == ("ignis", Attribution.heuristic)


def test_fireworks_is_not_a_disaster_but_fire_is(config_dir) -> None:
    """`fire` is exact in the table, so the fireworks power gets no category."""
    attr = _attributor(config_dir)
    attr.remember(_action(params={"tool": "cast", "args": {"power_id": "fireworks"}, "cost": 1}))
    assert attr.attribute(_game("city_destroyed")) == (None, Attribution.none)

    fire = _attributor(config_dir)
    fire.remember(_action(params={"tool": "cast", "args": {"power_id": "fire"}, "cost": 1}))
    assert fire.attribute(_game("city_destroyed")) == ("ignis", Attribution.heuristic)


def test_lightning_is_a_disaster(config_dir) -> None:
    attr = _attributor(config_dir)
    attr.remember(_action(params={"tool": "cast", "args": {"power_id": "lightning"}, "cost": 1}))
    assert attr.attribute(_game("city_destroyed")) == ("ignis", Attribution.heuristic)


def test_a_category_outside_the_contract_is_rejected() -> None:
    """CONTRACTS.md section 3.3 fixes the category names."""
    with pytest.raises(ValidationError):
        ImportanceConfig(
            importance={},
            attribution={},
            power_categories={"weather*": "weather"},
        )
    assert {"disaster", "spawn_monster", "diplomacy", "blessing", "curse"} == ATTRIBUTION_CATEGORIES


def test_only_the_last_200_actions_are_kept(config_dir) -> None:
    attr = _attributor(config_dir)
    attr.remember(_action())
    for _ in range(MEMORY):
        attr.remember(_action(x=1000, y=1000, caused_by="mira"))
    assert attr.attribute(_game("king_killed")) == (None, Attribution.none)


def test_the_most_recent_god_in_range_wins(config_dir) -> None:
    attr = _attributor(config_dir)
    attr.remember(_action())
    attr.remember(_action(caused_by="mira", game_time=110.0))
    assert attr.attribute(_game("king_killed", game_time=120.0)) == ("mira", Attribution.heuristic)
