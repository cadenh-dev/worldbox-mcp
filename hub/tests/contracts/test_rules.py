"""Predicate and trigger shapes from CONTRACTS.md section 6."""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from aigod.contracts.rules import Predicate, TriggerRule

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
    with pytest.raises(ValidationError):
        Predicate.model_validate({"event": {"nope": 1}})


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
