"""The `suggest_names` tool (l02 acceptance).

Markov vs syllables switch at 10 corpus names, count bounds are BAD_ARGS,
roles refuse the observer, and the result is deterministic per seed.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fakes.fake_world import FakeWorld
from l02_support import RecordingBridge, make_context, set_languages
from pydantic import ValidationError

from aigod.contracts.common import Role
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.gods.permissions import can_use
from aigod.lore.naming import markov as markov_module
from aigod.mcp_server import pipeline as pipeline_module
from aigod.tools import lore_naming
from aigod.tools._registry import ToolRegistry

LANG = 10
OTHER = 20


def register_tool() -> Any:
    registry = ToolRegistry()
    lore_naming.register(registry)
    return registry.get("suggest_names")


async def run(bridge: Any, tmp_path: Path, **overrides: Any) -> dict[str, Any]:
    """Call the tool like the pipeline does, with the given overrides."""
    ctx = make_context(bridge, tmp_path)
    args = lore_naming.SuggestNamesArgs.model_validate(
        {"kind": "kingdom", "kingdom_id": 1, **overrides}
    )
    return (await lore_naming.suggest_names(ctx, args)).data


def test_registration_metadata() -> None:
    spec = register_tool()
    assert spec.name == "suggest_names"
    assert spec.group == "lore"
    assert spec.acting is False
    assert spec.price_key is None
    assert set(spec.roles) == {Role.god, Role.narrator, Role.director, Role.human}


def test_roles_observer_refused_others_allowed() -> None:
    spec = register_tool()
    assert not can_use(Role.observer, spec), "the observer may not ask for names"
    for role in (Role.god, Role.narrator, Role.director, Role.human):
        assert can_use(role, spec), f"{role} may use suggest_names (CONTRACTS.md 8.2)"


def test_count_bounds_are_bad_args() -> None:
    spec = register_tool()
    for bad_count in (0, 6):
        raw = {"kind": "kingdom", "kingdom_id": 1, "count": bad_count}
        with pytest.raises(ValidationError):
            spec.params.model_validate(raw)
        with pytest.raises(HubError) as info:
            pipeline_module._parse_args(spec, raw)
        assert info.value.code == HubErrorCode.BAD_ARGS
    defaults = spec.params.model_validate({"kind": "city", "kingdom_id": 2})
    assert (defaults.count, defaults.seed) == (3, 0)


async def test_uses_markov_when_the_corpus_is_large_enough(
    bridge: Any, fake_world: FakeWorld, tmp_path: Path
) -> None:
    set_languages(fake_world, {1: LANG, 2: LANG})
    data = await run(bridge, tmp_path, count=5)

    assert data["source"] == "markov"
    assert data["language_id"] == LANG
    assert data["corpus_size"] == 12
    assert len(data["names"]) == 5
    for name in data["names"]:
        assert markov_module.LENGTH_RANGES["kingdom"][0] <= len(name)
        assert len(name) <= markov_module.LENGTH_RANGES["kingdom"][1]


async def test_markov_switches_at_ten_names(
    bridge: Any, fake_world: FakeWorld, tmp_path: Path
) -> None:
    set_languages(fake_world, {1: LANG, 2: LANG})
    # City 4 and its leader leave the world: 12 - 2 = 10 names.
    fake_world.cities[3].alive = False
    data = await run(bridge, tmp_path)
    assert data["corpus_size"] == 10
    assert data["source"] == "markov"

    # Kingdom 2's king dies: his name leaves the corpus, 9 names remain.
    fake_world.actors[10].alive = False
    data = await run(bridge, tmp_path, seed=1)
    assert data["corpus_size"] == 9
    assert data["source"] == "syllables"


async def test_uses_syllables_for_a_small_corpus(
    bridge: Any, fake_world: FakeWorld, tmp_path: Path
) -> None:
    # Only kingdom 1 speaks LANG; its corpus is 6 names.
    set_languages(fake_world, {1: LANG, 3: OTHER})
    data = await run(bridge, tmp_path)

    assert data["source"] == "syllables"
    assert data["language_id"] == LANG
    assert data["corpus_size"] == 6
    assert len(data["names"]) == 3
    for name in data["names"]:
        assert 4 <= len(name) <= 10
        assert name.isalpha()


async def test_kinds_set_the_length_range(
    bridge: Any, fake_world: FakeWorld, tmp_path: Path
) -> None:
    set_languages(fake_world, {1: LANG, 2: LANG})
    for kind, (min_len, max_len) in markov_module.LENGTH_RANGES.items():
        data = await run(bridge, tmp_path, kind=kind, count=5, seed=3)
        assert data["names"], f"{kind}: the tool should suggest names"
        for name in data["names"]:
            assert min_len <= len(name) <= max_len


async def test_same_seed_is_deterministic(
    bridge: Any, fake_world: FakeWorld, tmp_path: Path
) -> None:
    set_languages(fake_world, {1: LANG, 2: LANG})
    first = await run(bridge, tmp_path, seed=7)
    second = await run(bridge, tmp_path, seed=7)
    assert first["names"] == second["names"]

    other_seed = await run(bridge, tmp_path, seed=8)
    assert other_seed["names"] != first["names"], "a new seed gives new names"


async def test_second_call_is_served_from_the_cache(
    bridge: Any, fake_world: FakeWorld, tmp_path: Path
) -> None:
    set_languages(fake_world, {1: LANG, 2: LANG})
    recording = RecordingBridge(bridge)
    ctx = make_context(recording, tmp_path)
    args = lore_naming.SuggestNamesArgs.model_validate({"kind": "person", "kingdom_id": 1})

    await lore_naming.suggest_names(ctx, args)
    calls_after_first = len(recording.calls)
    await lore_naming.suggest_names(ctx, args)
    assert len(recording.calls) == calls_after_first, "the corpus cache serves the repeat call"


async def test_unknown_kingdom_is_not_found(
    bridge: Any, fake_world: FakeWorld, tmp_path: Path
) -> None:
    set_languages(fake_world, {1: LANG})
    with pytest.raises(HubError) as info:
        await run(bridge, tmp_path, kingdom_id=99)
    assert info.value.code == HubErrorCode.NOT_FOUND
