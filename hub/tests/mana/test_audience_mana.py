"""Audience pricing and the optional balance.toml pool."""

import logging

import pytest
from mana_support import CollectingBus, hub_config, mana_lines

from aigod.contracts.config import ManaPool
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.container import ServiceContainer
from aigod.mana import service


def test_committed_balance_config_loads_the_audience_pool(balance) -> None:
    assert balance.audience == ManaPool(start=100, max=200, regen_per_year=15)


@pytest.mark.parametrize(("owner", "cost"), [(None, 56), (99, 56), (1, 112), (2, 112)])
def test_audience_pricing_uses_tier_radius_pulses_and_rival_multiplier(
    make_ledger, balance, owner, cost
) -> None:
    ledger = make_ledger(audience_pool=balance.audience, ownership=lambda _x, _y: owner)
    args = {"power_id": "dragon", "x": 10, "y": 20, "radius": 3, "pulses": 11}
    assert ledger.price("audience", "cast", args, price_key="power") == cost


async def test_audience_regen_and_refund_respect_maximum(make_ledger, balance, mana_log) -> None:
    bus = CollectingBus()
    ledger = make_ledger(audience_pool=balance.audience, bus=bus)
    assert await ledger.status("audience") == {
        "balance": 100,
        "max": 200,
        "regen_per_year": 15,
        "cooldowns": {"major": 0, "cataclysm": 0},
    }
    assert await ledger.observe_year(10) == 0
    assert await ledger.observe_year(12) == 2
    assert await ledger.balance("audience") == 130
    assert await ledger.observe_year(12) == 0
    held = await ledger.reserve("audience", 10, "cast")
    assert await ledger.observe_year(17) == 5
    assert await ledger.balance("audience") == 195
    await ledger.refund(held)
    assert await ledger.balance("audience") == 200
    assert ledger.open_reservations() == 0
    assert await ledger.observe_year(18) == 1
    rows = [
        (line["kind"], line["amount"], line["balance_after"])
        for line in mana_lines(mana_log)
        if line["god_id"] == "audience"
    ]
    assert rows == [
        ("regen", 30, 130),
        ("reserve", 10, 120),
        ("regen", 75, 195),
        ("refund", 5, 200),
    ]
    events = [event for event in bus.events if event.caused_by == "audience"]
    assert [(e.type, e.params["god_id"], e.params["balance_after"]) for e in events] == [
        ("mana_changed", "audience", after) for _, _, after in rows
    ]


async def test_audience_ledger_grant_caps_at_maximum(make_ledger, balance) -> None:
    ledger = make_ledger(audience_pool=balance.audience)
    await ledger.grant("audience", 500, "grant")
    assert await ledger.balance("audience") == 200


async def test_negative_audience_reservation_cannot_increase_balance(make_ledger, balance) -> None:
    ledger = make_ledger(audience_pool=balance.audience)
    with pytest.raises(HubError) as error:
        await ledger.reserve("audience", -500, "cast")
    assert error.value.code is HubErrorCode.BAD_ARGS
    assert await ledger.balance("audience") == 100
    assert ledger.open_reservations() == 0


@pytest.mark.parametrize("has_pool", [False, True])
async def test_mana_service_loads_audience_pool_or_warns_once(
    config_dir, tmp_path, registry, caplog, has_pool
) -> None:
    path = tmp_path / "balance.toml"
    contents = (config_dir / path.name).read_text(encoding="utf-8")
    path.write_text(contents if has_pool else contents.split("[audience]", 1)[0], encoding="utf-8")
    box = ServiceContainer()
    box.config_dir = tmp_path
    box.set("god_registry", registry)
    with caplog.at_level(logging.WARNING):
        service.provide(box, hub_config(tmp_path))
    ledger = box.get("mana_ledger")
    cost = ledger.price("audience", "cast", {"power_id": "dragon"}, price_key="power")
    assert cost == (50 if has_pool else 0)
    reserve = await ledger.reserve("audience", cost, "cast")
    await ledger.commit(reserve)
    assert await ledger.balance("audience") == (50 if has_pool else 0)
    assert ledger.cooldowns_left("audience")["major"] == (30 if has_pool else 0)
    assert sum("poll winners act for free" in record.message for record in caplog.records) == (
        0 if has_pool else 1
    )
