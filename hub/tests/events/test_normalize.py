"""Normalization: text, importance globs, the hub type, and the clock's rec_time."""

from __future__ import annotations

from datetime import UTC, datetime

from aigod.contracts.bridge import RawEvent
from aigod.contracts.config import DEFAULT_IMPORTANCE, ImportanceConfig
from aigod.contracts.events import Attribution, EventSource
from aigod.core.config import load_importance
from aigod.core.testing import FixedClock
from aigod.events.normalize import importance_score, normalize
from aigod.events.templates import WORLD_LOG_IDS, render_text

WALL = datetime(2026, 12, 4, 12, 0, 0, tzinfo=UTC)


def _raw(asset_id: str, **fields: object) -> RawEvent:
    base: dict[str, object] = {
        "seq": 1,
        "asset_id": asset_id,
        "game_time": 51234.5,
        "year": 142,
    }
    base.update(fields)
    return RawEvent.model_validate(base)


def test_five_world_log_ids_get_text_and_scores(config_dir) -> None:
    importance = load_importance(config_dir / "importance.toml")
    clock = FixedClock(WALL, rec=812.4)
    cases = [
        (
            _raw(
                "king_killed",
                special1="Aletalda",
                special2="Bob",
                special3="Grug",
                unit_id=5531,
                kingdom_id=12,
                x=120,
                y=80,
            ),
            "King Bob of Aletalda was killed by Grug",
            70,
            {"special1": "Aletalda", "special2": "Bob", "special3": "Grug"},
            [12],
            [5531],
        ),
        (
            _raw("kingdom_destroyed", special1="Aletalda", kingdom_id=12),
            "The kingdom of Aletalda was destroyed",
            90,
            {"special1": "Aletalda"},
            [12],
            [],
        ),
        (
            _raw("city_new", special1="Harbor"),
            "The city of Harbor was founded",
            25,
            {"special1": "Harbor"},
            [],
            [],
        ),
        (
            _raw("diplomacy_war_started", special1="Eldergrove", special2="Aletalda"),
            "Eldergrove declared war on Aletalda",
            65,
            {"special1": "Eldergrove", "special2": "Aletalda"},
            [],
            [],
        ),
        (
            _raw("worldlog_disaster_meteorite", special1="Aletalda", x=4, y=5),
            "A meteorite struck Aletalda",
            60,
            {"special1": "Aletalda"},
            [],
            [],
        ),
    ]
    for raw, text, score, params, kingdoms, actors in cases:
        event = normalize(raw, clock, importance)
        assert event.text == text
        assert event.importance == score
        assert event.params == params
        assert event.kingdom_ids == kingdoms
        assert event.actor_ids == actors
        assert event.source == EventSource.game
        assert event.attribution == Attribution.none
        assert event.caused_by is None
        assert event.rec_time == 812.4
        assert event.wall_time == WALL
        assert event.year == 142
        assert event.game_time == 51234.5


def test_every_world_log_id_has_a_template() -> None:
    for asset_id in WORLD_LOG_IDS:
        text = render_text(asset_id, "A", "B", "C")
        assert text
        assert "None" not in text
    assert render_text("world_loaded", None, None, None) == "A world was loaded"
    assert render_text("king_killed", "Aletalda", "Bob", None) == (
        "King Bob of Aletalda was killed by"
    )


def test_world_loaded_uses_the_hub_type() -> None:
    """The bridge's synthetic event becomes `world_loaded`, scored by that key."""
    importance = ImportanceConfig(
        importance={"world_loaded": 44, "aigod_world_loaded": 99},
        attribution={},
    )
    event = normalize(_raw("aigod_world_loaded"), FixedClock(WALL, rec=1.5), importance)
    assert event.type == "world_loaded"
    assert event.source == EventSource.game
    assert event.text == "A world was loaded"
    assert event.importance == 44
    assert event.params["raw_asset_id"] == "aigod_world_loaded"
    assert event.rec_time == 1.5


def test_age_change_can_omit_the_previous_age() -> None:
    event = normalize(
        _raw("aigod_age_changed", special1="age_dark"),
        FixedClock(WALL, rec=None),
        ImportanceConfig(
            importance={"age_changed": 45, "aigod_age_changed": 99},
            attribution={},
        ),
    )
    assert event.type == "age_changed"
    assert event.source == EventSource.game
    assert event.text == "World age changed to age_dark"
    assert event.params == {"age_id": "age_dark"}
    assert event.importance == 45


def test_unknown_id_uses_the_generic_sentence_and_default_score() -> None:
    importance = ImportanceConfig(importance={"king_killed": 70}, attribution={})
    event = normalize(
        _raw("village_fair", special1="Oz"),
        FixedClock(WALL, rec=None),
        importance,
    )
    assert event.text == "village fair: Oz"
    assert event.importance == DEFAULT_IMPORTANCE
    assert event.rec_time is None


def test_exact_importance_wins_over_a_glob() -> None:
    importance = ImportanceConfig(
        importance={
            "king_*": 10,
            "king_killed": 70,
            "worldlog_disaster_*": 60,
            "worldlog_disaster_meteorite": 61,
        },
        attribution={"disaster": ["worldlog_disaster_*"]},
    )
    assert importance_score("king_killed", importance) == 70
    assert importance_score("king_dead", importance) == 10
    assert importance_score("worldlog_disaster_meteorite", importance) == 61
    assert importance_score("worldlog_disaster_tornado", importance) == 60
    assert importance_score("city_new", importance) == DEFAULT_IMPORTANCE
