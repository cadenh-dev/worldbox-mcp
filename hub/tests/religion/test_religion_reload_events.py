"""Religion bonuses and change events across WorldBox reloads."""

import pytest
from test_patron_religion import God
from test_patron_religion import make_hub as make_hub


async def test_replayed_year_does_not_grant_a_second_religion_bonus(make_hub):
    hub = make_hub(God(setting=3))
    for year in (3, 4, 3, 4):
        await hub.tick(year)

    def bonus_years():
        return [row["year"] for row in hub.rows("mana") if row["kind"] == "religion"]

    assert bonus_years() == [4]
    await hub.tick(5)
    assert bonus_years() == [4, 5]


@pytest.mark.parametrize(("forget_year", "loaded_year"), [(True, 10), (False, 8)])
async def test_reload_only_publishes_changed_religion(make_hub, forget_year, loaded_year):
    hub = make_hub(God(), God("nix", "none"))
    hub.bridge.convert(1, 3)
    await hub.tick(10)
    initial = hub.changes()
    assert [(row["caused_by"], row["params"]["religion_id"]) for row in initial] == [
        ("ignis", 3),
        ("nix", None),
    ]

    if forget_year:
        hub.ledger.forget_year()
    assert await hub.tick(loaded_year) == 0
    assert hub.changes() == initial

    # Load another world whose patron kingdom follows a different religion.
    hub.ledger.forget_year()
    hub.bridge.convert(1, 9)
    assert await hub.tick(loaded_year) == 0
    changes = hub.changes()
    assert changes[:-1] == initial
    assert changes[-1]["params"] == {
        "god_id": "ignis",
        "religion_id": 9,
        "previous_religion_id": 3,
        "religion_name": "Moon Faith",
        "via": "auto",
    }
