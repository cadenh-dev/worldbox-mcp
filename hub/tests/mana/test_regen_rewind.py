"""Rewinding the game does not repay years from the current baseline."""

import pytest
from mana_support import mana_lines


@pytest.mark.parametrize(
    ("observations", "expected", "regen"),
    [
        ([3, 4, 3, 4], [0, 1, 0, 0], [(4, 10)]),
        ([3, 4, 3, 4, 5], [0, 1, 0, 0, 1], [(4, 10), (5, 10)]),
        ([3, 4, 2, 6], [0, 1, 0, 2], [(4, 10), (6, 20)]),
        ([4, 7], [0, 3], [(7, 30)]),
        ([3, 4, None, 3, 4], [0, 1, 0, 1], [(4, 10), (4, 10)]),
    ],
)
async def test_regen_high_water_mark(ledger, mana_log, observations, expected, regen):
    ticks = []

    async def hook(year, years_paid):
        ticks.append((year, years_paid))

    ledger.set_regen_hook(hook)
    observed = []
    for year in observations:
        if year is None:
            ledger.forget_year()
        else:
            observed.append(await ledger.observe_year(year))
        assert ledger.year() == year

    assert observed == expected
    assert ticks == list(
        zip((year for year in observations if year is not None), expected, strict=True)
    )
    assert [
        (row["year"], row["amount"])
        for row in mana_lines(mana_log)
        if row["god_id"] == "ignis" and row["kind"] == "regen"
    ] == regen
