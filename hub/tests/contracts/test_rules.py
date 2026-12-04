"""Predicate and trigger shapes from CONTRACTS.md section 6."""

from __future__ import annotations

import json
import re

import pytest
from pydantic import ValidationError

from aigod.contracts.events import Event
from aigod.contracts.rules import EventMatch, Predicate, TriggerRule

EXAMPLE = {
    "all": [
        {"event": {"type": "city_destroyed", "kingdom_id": 12}},
        {"stat": {"meta": "kingdom", "id": 12, "field": "population", "op": "<", "value": 50}},
        {"year": {"op": ">=", "value": 200}},
    ]
}


def test_contract_predicate_example_round_trips() -> None:
    predicate = Predicate.model_validate(EXAMPLE)
    again = Predicate.model_validate_json(predicate.model_dump_json())
    assert again == predicate
    dumped = json.loads(predicate.model_dump_json())
    assert dumped["all"][0]["event"]["type"] == "city_destroyed"
    assert dumped["all"][1]["stat"]["op"] == "<"


def test_not_uses_the_contract_key() -> None:
    predicate = Predicate.model_validate({"not": {"exists": {"meta": "kingdom", "id": 12}}})
    dumped = json.loads(predicate.model_dump_json())
    assert set(dumped) == {"not"}


def test_unknown_leaf_and_unknown_event_field_fail() -> None:
    with pytest.raises(ValidationError):
        Predicate.model_validate({"leaf": {"type": "city_destroyed"}})
    with pytest.raises(ValidationError) as caught:
        Predicate.model_validate({"event": {"nope": 1}})
    assert any("misspelled" in err["msg"] for err in caught.value.errors())


def test_trigger_accepts_at_year_and_a_predicate() -> None:
    base = {
        "rule_id": "r1",
        "god_id": "ignis",
        "then": {"tool": "cast", "args": {"power": "bless"}},
        "repeat": "once",
        "state": "armed",
    }
    at_year = TriggerRule.model_validate({**base, "when": {"at_year": 200}})
    assert at_year.when.at_year == 200
    assert at_year.max_fires == 1
    assert at_year.mana_on_fire is True
    armed = TriggerRule.model_validate({**base, "when": {"year": {"op": "==", "value": 10}}})
    assert armed.when.root.year.value == 10


CONTRACT_EVENT = {
    "seq": 1532,
    "type": "king_killed",
    "source": "game",
    "year": 142,
    "game_time": 51234.5,
    "wall_time": "2026-12-03T19:40:00Z",
    "rec_time": 812.4,
    "x": 120,
    "y": 80,
    "kingdom_ids": [12],
    "actor_ids": [5531, 6120],
    "text": "King Bob of Aletalda was killed by Grug",
    "params": {"special1": "Aletalda", "special2": "Bob", "special3": "Grug"},
    "caused_by": "ignis",
    "attribution": "heuristic",
    "importance": 70,
}


def test_singular_id_keys_match_membership() -> None:
    event = Event.model_validate(CONTRACT_EVENT)
    assert EventMatch.model_validate({"kingdom_id": 12, "type": "king_killed"}).matches(event)
    assert EventMatch.model_validate({"actor_id": 5531}).matches(event)
    assert EventMatch.model_validate({"actor_id": 6120, "params.special2": "Bob"}).matches(event)
    assert not EventMatch.model_validate({"kingdom_id": 99}).matches(event)
    assert not EventMatch.model_validate({"actor_id": 1}).matches(event)
    assert EventMatch.model_validate({"kingdom_ids": [12]}).matches(event)
    assert not EventMatch.model_validate({"kingdom_ids": [12, 99]}).matches(event)
    assert not EventMatch.model_validate({"type": "city_destroyed"}).matches(event)
    assert not EventMatch.model_validate({"params.special1": "nope"}).matches(event)


def test_event_match_rejections() -> None:
    with pytest.raises(ValidationError):
        EventMatch.model_validate({"kingdom": 12})
    with pytest.raises(ValidationError):
        EventMatch.model_validate({"kingdom_id": "12"})
    with pytest.raises(ValidationError):
        EventMatch.model_validate({})
    with pytest.raises(ValidationError):
        EventMatch.model_validate({"params": {"special1": "Aletalda"}})
    with pytest.raises(ValidationError):
        EventMatch.model_validate({1: 12})
    blank = EventMatch.model_validate({"params.note": ""})
    assert blank.model_extra is not None
    assert blank.model_extra["params.note"] == ""


def test_event_match_schema_documents_keys() -> None:
    schema = EventMatch.model_json_schema()
    pattern = schema["propertyNames"]["pattern"]
    assert schema["additionalProperties"] is True
    assert "kingdom_id" in pattern
    assert "actor_id" in pattern
    assert "params\\." in pattern
    key = re.compile(pattern)
    assert key.fullmatch("params.special1")
    assert key.fullmatch("kingdom_ids")
    assert key.fullmatch("params") is None
    assert key.fullmatch("kingdom") is None


def test_event_match_rejects_coercion_and_non_finite_params() -> None:
    with pytest.raises(ValidationError) as caught:
        EventMatch.model_validate({"params.": 1})
    assert any("misspelled" in err["msg"] for err in caught.value.errors())
    for payload in ({"seq": True}, {"game_time": True}, {"kingdom_ids": [True]}):
        with pytest.raises(ValidationError) as caught:
            EventMatch.model_validate(payload)
        assert any("has the wrong type" in err["msg"] for err in caught.value.errors())
    for payload in ({"x": "120"}, {"game_time": "1.5"}, {"actor_ids": ["1"]}):
        with pytest.raises(ValidationError) as caught:
            EventMatch.model_validate(payload)
        assert any("has the wrong type" in err["msg"] for err in caught.value.errors())
    with pytest.raises(ValidationError) as caught:
        EventMatch.model_validate({"type": 1})
    assert any("does not match the event field" in err["msg"] for err in caught.value.errors())
    with pytest.raises(ValidationError) as caught:
        EventMatch.model_validate({"wall_time": "2026-12-03T19:40:00+01:00"})
    assert any("does not match the event field" in err["msg"] for err in caught.value.errors())
    with pytest.raises(ValidationError):
        EventMatch.model_validate({"params.n": float("nan")})
    with pytest.raises(ValidationError):
        EventMatch.model_validate({"params.n": float("inf")})
    with pytest.raises(ValidationError):
        EventMatch.model_validate({"params.nested": [float("-inf")]})
    ok = EventMatch.model_validate(
        {
            "wall_time": "2026-12-03T19:40:00Z",
            "source": "game",
            "attribution": "heuristic",
            "seq": 2,
            "x": 120,
            "game_time": 1,
            "params.note": "",
            "params.n": 1.5,
        }
    )
    assert ok.model_extra is not None
    assert ok.model_extra["seq"] == 2
    assert ok.model_extra["source"] == "game"
    assert ok.model_extra["params.n"] == 1.5
