"""Predicate evaluation: every leaf and combinator (CONTRACTS.md section 6.1)."""

from __future__ import annotations

import threading

import pytest
from rules_support import Clock, StubBridge, StubStats, make_event, predicate

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.rules.predicate import PredicateEvaluator, iter_leaves, placeholder_ids


def evaluator(**kwargs) -> PredicateEvaluator:
    return PredicateEvaluator(**kwargs)


async def check(data, *, event=None, year=None, **kwargs) -> bool:
    return await evaluator(**kwargs).evaluate(predicate(data), event=event, year=year)


# --- event leaf -----------------------------------------------------------------------------


async def test_event_leaf_matches_type_and_exact_fields() -> None:
    event = make_event(type="city_destroyed", year=9, importance=70)
    assert await check({"event": {"type": "city_destroyed"}}, event=event)
    assert not await check({"event": {"type": "king_killed"}}, event=event)
    assert await check({"event": {"type": "city_destroyed", "year": 9}}, event=event)
    assert not await check({"event": {"type": "city_destroyed", "year": 10}}, event=event)


async def test_event_leaf_singular_ids_match_membership() -> None:
    event = make_event(kingdom_ids=[12, 14], actor_ids=[5531])
    assert await check({"event": {"kingdom_id": 14}}, event=event)
    assert not await check({"event": {"kingdom_id": 13}}, event=event)
    assert await check({"event": {"actor_id": 5531}}, event=event)
    assert not await check({"event": {"actor_id": 1}}, event=event)


async def test_event_leaf_params_keys_are_flat_exact_matches() -> None:
    event = make_event(params={"special1": "Aletalda", "a.b": 3, "empty": ""})
    assert await check({"event": {"params.special1": "Aletalda"}}, event=event)
    assert not await check({"event": {"params.special1": "Other"}}, event=event)
    assert not await check({"event": {"params.missing": "x"}}, event=event)
    assert await check({"event": {"params.a.b": 3}}, event=event)
    assert await check({"event": {"params.empty": ""}}, event=event)


async def test_event_leaf_needs_every_key_to_match() -> None:
    event = make_event(type="king_killed", kingdom_ids=[12], params={"special3": "Grug"})
    data = {"event": {"type": "king_killed", "kingdom_id": 12, "params.special3": "Grug"}}
    assert await check(data, event=event)
    data["event"]["params.special3"] = "Bob"
    assert not await check(data, event=event)


async def test_event_leaf_is_false_without_an_event() -> None:
    assert not await check({"event": {"type": "city_destroyed"}}, event=None)


# --- year leaf ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("op", "year", "expected"),
    [
        ("<", 99, True),
        ("<", 100, False),
        ("<=", 100, True),
        ("<=", 101, False),
        ("==", 100, True),
        ("==", 99, False),
        (">=", 100, True),
        (">=", 99, False),
        (">", 101, True),
        (">", 100, False),
        ("!=", 99, True),
        ("!=", 100, False),
    ],
)
async def test_year_leaf_operators(op: str, year: int, expected: bool) -> None:
    # The leaf compares the current year with the value: year <op> 100.
    assert await check({"year": {"op": op, "value": 100}}, year=year) is expected


async def test_year_leaf_is_false_when_the_year_is_unknown() -> None:
    assert not await check({"year": {"op": ">=", "value": 0}}, year=None)


# --- stat leaf ------------------------------------------------------------------------------


def population_rows(value) -> StubStats:
    return StubStats({("kingdom", 12): {"population": value, "year": 4}})


@pytest.mark.parametrize(
    ("op", "value", "expected"),
    [
        ("<", 50, True),
        ("<", 49, False),
        ("<=", 49, True),
        ("<=", 48, False),
        ("==", 49, True),
        ("==", 50, False),
        (">=", 49, True),
        (">=", 50, False),
        (">", 48, True),
        (">", 49, False),
        ("!=", 50, True),
        ("!=", 49, False),
    ],
)
async def test_stat_leaf_operators(op: str, value: int, expected: bool) -> None:
    data = {"stat": {"meta": "kingdom", "id": 12, "field": "population", "op": op, "value": value}}
    assert await check(data, stats=population_rows(49)) is expected


async def test_stat_leaf_reads_the_latest_row_of_that_object() -> None:
    stats = population_rows(49)
    data = {"stat": {"meta": "kingdom", "id": 12, "field": "population", "op": "<", "value": 50}}
    assert await check(data, stats=stats)
    assert stats.calls == [("kingdom", 12)]


async def test_stat_leaf_runs_the_blocking_reader_off_the_event_loop() -> None:
    stats = population_rows(49)
    data = {"stat": {"meta": "kingdom", "id": 12, "field": "population", "op": "<", "value": 50}}
    await check(data, stats=stats)
    assert stats.threads
    assert threading.get_ident() not in stats.threads


@pytest.mark.parametrize("row", [{}, {"year": 3}, {"population": None}, {"population": "many"}])
async def test_stat_leaf_with_no_row_field_or_number_is_false(row) -> None:
    stats = StubStats({("kingdom", 12): row})
    data = {"stat": {"meta": "kingdom", "id": 12, "field": "population", "op": "!=", "value": 1}}
    assert not await check(data, stats=stats)


async def test_stat_leaf_accepts_float_values() -> None:
    stats = population_rows(0.5)
    data = {"stat": {"meta": "kingdom", "id": 12, "field": "population", "op": "<", "value": 0.75}}
    assert await check(data, stats=stats)


async def test_stat_leaf_without_a_reader_raises() -> None:
    data = {"stat": {"meta": "kingdom", "id": 12, "field": "population", "op": "<", "value": 50}}
    with pytest.raises(HubError) as raised:
        await check(data)
    assert raised.value.code == HubErrorCode.INTERNAL


# --- exists leaf ----------------------------------------------------------------------------

KINGDOM = {"exists": {"meta": "kingdom", "id": 12}}


async def test_exists_asks_the_bridge_with_type_and_id() -> None:
    bridge = StubBridge(aigod_meta_get={"type": "kingdom", "id": 12, "name": "Aletalda"})
    assert await check(KINGDOM, bridge=bridge)
    assert bridge.calls == [("aigod_meta_get", {"type": "kingdom", "id": 12})]


async def test_exists_is_false_for_a_missing_object() -> None:
    gone = HubError(HubErrorCode.BAD_ARGS, "kingdom 12 not found")
    assert not await check(KINGDOM, bridge=StubBridge(aigod_meta_get=gone))


async def test_exists_caches_answers_for_ten_seconds() -> None:
    clock = Clock()
    bridge = StubBridge(aigod_meta_get={"id": 12})
    checker = evaluator(bridge=bridge, now=clock)
    node = predicate(KINGDOM)
    assert await checker.evaluate(node)
    clock.now = 9.9
    assert await checker.evaluate(node)
    assert len(bridge.calls) == 1
    clock.now = 10.0
    assert await checker.evaluate(node)
    assert len(bridge.calls) == 2


async def test_exists_cache_keeps_false_answers_and_separates_objects() -> None:
    clock = Clock()
    gone = HubError(HubErrorCode.BAD_ARGS, "kingdom 12 not found")
    bridge = StubBridge(aigod_meta_get=gone)
    checker = evaluator(bridge=bridge, now=clock)
    assert not await checker.evaluate(predicate(KINGDOM))
    assert not await checker.evaluate(predicate(KINGDOM))
    assert len(bridge.calls) == 1
    assert not await checker.evaluate(predicate({"exists": {"meta": "city", "id": 12}}))
    assert len(bridge.calls) == 2


async def test_exists_does_not_cache_or_hide_a_bridge_failure() -> None:
    down = HubError(HubErrorCode.BRIDGE_UNAVAILABLE, "the bridge is unavailable")
    bridge = StubBridge(aigod_meta_get=down)
    checker = evaluator(bridge=bridge, now=Clock())
    for _ in range(2):
        with pytest.raises(HubError) as raised:
            await checker.evaluate(predicate(KINGDOM))
        assert raised.value.code == HubErrorCode.BRIDGE_UNAVAILABLE
    assert len(bridge.calls) == 2


async def test_exists_without_a_bridge_raises() -> None:
    with pytest.raises(HubError) as raised:
        await check(KINGDOM)
    assert raised.value.code == HubErrorCode.INTERNAL


# --- combinators ----------------------------------------------------------------------------

YEAR_LATE = {"year": {"op": ">=", "value": 200}}
CITY = {"event": {"type": "city_destroyed"}}


async def test_all_needs_every_child() -> None:
    event = make_event()
    assert await check({"all": [CITY, YEAR_LATE]}, event=event, year=200)
    assert not await check({"all": [CITY, YEAR_LATE]}, event=event, year=199)
    assert not await check({"all": [CITY, YEAR_LATE]}, event=None, year=200)


async def test_any_needs_one_child() -> None:
    event = make_event()
    assert await check({"any": [CITY, YEAR_LATE]}, event=event, year=1)
    assert await check({"any": [CITY, YEAR_LATE]}, event=None, year=200)
    assert not await check({"any": [CITY, YEAR_LATE]}, event=None, year=1)


async def test_not_flips_its_child() -> None:
    assert await check({"not": CITY}, event=make_event(type="king_killed"))
    assert not await check({"not": CITY}, event=make_event())


async def test_combinators_nest() -> None:
    data = {"all": [{"any": [CITY, {"not": YEAR_LATE}]}, {"not": {"not": CITY}}]}
    assert await check(data, event=make_event(), year=300)
    assert not await check(data, event=make_event(type="king_killed"), year=300)


async def test_all_and_any_stop_at_the_deciding_child() -> None:
    stats = population_rows(49)
    stat = {"stat": {"meta": "kingdom", "id": 12, "field": "population", "op": "<", "value": 50}}
    assert not await check({"all": [YEAR_LATE, stat]}, year=1, stats=stats)
    assert await check({"any": [YEAR_LATE, stat]}, year=300, stats=stats)
    assert stats.calls == []


async def test_the_contract_example_predicate() -> None:
    data = {
        "all": [
            {"event": {"type": "city_destroyed", "kingdom_id": 12}},
            {"stat": {"meta": "kingdom", "id": 12, "field": "population", "op": "<", "value": 50}},
            {"year": {"op": ">=", "value": 200}},
        ]
    }
    event = make_event(kingdom_ids=[12])
    assert await check(data, event=event, year=210, stats=population_rows(30))
    assert not await check(data, event=event, year=210, stats=population_rows(80))
    assert not await check(data, event=event, year=100, stats=population_rows(30))


# --- placeholders and helpers ---------------------------------------------------------------


async def test_a_placeholder_id_cannot_be_evaluated() -> None:
    stat = {
        "stat": {"meta": "kingdom", "id": "$home", "field": "population", "op": "<", "value": 1}
    }
    with pytest.raises(HubError) as raised:
        await check(stat, stats=StubStats())
    assert raised.value.code == HubErrorCode.BAD_ARGS
    with pytest.raises(HubError) as raised:
        await check({"exists": {"meta": "kingdom", "id": "$home"}}, bridge=StubBridge())
    assert raised.value.code == HubErrorCode.BAD_ARGS


def test_placeholder_ids_finds_string_ids_in_stat_and_exists_leaves() -> None:
    data = {
        "all": [
            CITY,
            {"stat": {"meta": "kingdom", "id": "$a", "field": "population", "op": "<", "value": 1}},
            {"not": {"exists": {"meta": "city", "id": "$b"}}},
            {"exists": {"meta": "city", "id": 7}},
        ]
    }
    assert placeholder_ids(predicate(data)) == ["$a", "$b"]
    assert placeholder_ids(predicate(CITY)) == []


def test_iter_leaves_walks_combinators_depth_first() -> None:
    data = {"all": [CITY, {"any": [YEAR_LATE, {"not": KINGDOM}]}]}
    kinds = [type(leaf).__name__ for leaf in iter_leaves(predicate(data))]
    assert kinds == ["EventLeaf", "YearLeaf", "ExistsLeaf"]
