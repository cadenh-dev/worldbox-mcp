"""`mana_status`: the answer for each role, and its registration. h06-mana item 5."""

from __future__ import annotations

import pytest
from mana_support import FakeMonotonic, make_context, role_identity

from aigod.contracts.common import Role
from aigod.core.container import ServiceContainer
from aigod.gods.permissions import can_use
from aigod.gods.registry import GodRegistry
from aigod.mana.ledger import ManaLedger
from aigod.tools._registry import ToolRegistry
from aigod.tools.mana import EXAMPLES, mana_status, register


@pytest.fixture
def box(ledger: ManaLedger, registry: GodRegistry) -> ServiceContainer:
    """A container with the two ports `mana_status` reads."""
    container = ServiceContainer()
    container.set("god_registry", registry)
    container.set("mana_ledger", ledger)
    return container


async def test_mana_status_reports_the_pool(box: ServiceContainer) -> None:
    result = await mana_status(make_context(box, "ignis"), None)
    assert result.data == {
        "balance": 100,
        "max": 300,
        "regen_per_year": 10,
        "cooldowns": {"major": 0, "cataclysm": 0},
        "price_examples": {
            "bless": 5,
            "dragon": 50,
            "edit_actor": 5,
            "meteorite": 120,
            "set_law": 20,
        },
    }
    assert result.images == []


async def test_the_examples_are_five_common_actions(box: ServiceContainer) -> None:
    assert len(EXAMPLES) == 5
    result = await mana_status(make_context(box, "ignis"), None)
    examples = result.data["price_examples"]
    assert set(examples) == {"bless", "dragon", "meteorite", "edit_actor", "set_law"}
    assert all(isinstance(value, int) and value >= 0 for value in examples.values())


async def test_mana_status_shows_a_cooldown(
    box: ServiceContainer, ledger: ManaLedger, monotonic: FakeMonotonic
) -> None:
    ledger.price("ignis", "cast", {"power_id": "dragon"}, price_key="power")
    await ledger.reserve("ignis", 50, "cast")
    result = await mana_status(make_context(box, "ignis"), None)
    assert result.data["cooldowns"] == {"major": 30, "cataclysm": 0}
    assert result.data["balance"] == 50
    monotonic.advance(30)
    again = await mana_status(make_context(box, "ignis"), None)
    assert again.data["cooldowns"] == {"major": 0, "cataclysm": 0}


async def test_an_observer_sees_zeros(box: ServiceContainer) -> None:
    result = await mana_status(make_context(box, "watcher"), None)
    assert result.data["balance"] == 0
    assert result.data["max"] == 0
    assert result.data["regen_per_year"] == 0
    assert set(result.data["price_examples"].values()) == {0}


async def test_the_human_sees_free_prices(box: ServiceContainer) -> None:
    result = await mana_status(make_context(box, role_identity(Role.human)), None)
    assert result.data["balance"] == 0
    assert set(result.data["price_examples"].values()) == {0}


async def test_without_a_ledger_the_tool_still_answers(box: ServiceContainer) -> None:
    empty = ServiceContainer()
    empty.set("god_registry", box.get("god_registry"))
    result = await mana_status(make_context(empty, "ignis"), None)
    assert result.data == {
        "balance": 0,
        "max": 0,
        "regen_per_year": 0,
        "cooldowns": {},
        "price_examples": {},
    }


def test_mana_status_is_registered_for_every_role() -> None:
    registry = ToolRegistry()
    register(registry)
    spec = registry.get("mana_status")
    assert (spec.group, spec.acting, spec.price_key) == ("mana", False, None)
    assert can_use(Role.god, spec)
    assert {role for role in Role if can_use(role, spec)} == set(Role) - {Role.audience}
    assert spec.params.model_fields == {}


def test_the_description_says_it_is_free() -> None:
    registry = ToolRegistry()
    register(registry)
    assert "Free" in registry.get("mana_status").description


async def test_mana_status_does_not_pollute_the_tier_memory(
    box: ServiceContainer, ledger: ManaLedger
) -> None:
    """The examples are quotes: a running call keeps the tier that was priced."""
    assert ledger.price("ignis", "cast", {"power_id": "dragon"}, price_key="power") == 50
    result = await mana_status(make_context(box, "ignis"), None)
    assert set(result.data["price_examples"].values()) == {5, 50, 120, 20}
    await ledger.reserve("ignis", 50, "cast")
    assert ledger.cooldowns_left("ignis") == {"major": 30, "cataclysm": 0}
