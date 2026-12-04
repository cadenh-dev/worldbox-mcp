"""Pricing table tests: tiers, globs, modifiers, units, rounding. h06-mana item 1."""

from __future__ import annotations

from collections.abc import Callable

import pytest
from mana_support import role_identity

from aigod.contracts.common import Role
from aigod.contracts.config import BalanceConfig, TierName
from aigod.gods.registry import GodIdentity, GodRegistry
from aigod.mana import pricing

OwnerAt = Callable[[int, int], int | None]


def no_owner(_x: int, _y: int) -> int | None:
    return None


@pytest.fixture
def ignis(registry: GodRegistry) -> GodIdentity:
    """A god with a mana pool and patron kingdom 1."""
    return registry.get("ignis")


def cost(
    balance: BalanceConfig,
    god: GodIdentity,
    tool: str = "cast",
    price_key: str | None = "power",
    owner: OwnerAt = no_owner,
    rival_kingdoms: frozenset[int] = frozenset(),
    units: int = 1,
    **args: object,
) -> int:
    """`pricing.price` with the arguments spelled out once."""
    return pricing.price(
        tool,
        price_key,
        dict(args),
        balance,
        owner,
        god,
        units=units,
        rival_kingdoms=rival_kingdoms,
    )


def with_power_tiers(balance: BalanceConfig, tiers: dict[str, str]) -> BalanceConfig:
    """The committed config with another `[power_tiers]` table, validated."""
    return BalanceConfig.model_validate({**balance.model_dump(mode="json"), "power_tiers": tiers})


def test_power_tier_is_the_first_matching_glob(balance: BalanceConfig) -> None:
    bless_first = with_power_tiers(balance, {"bless*": "minor", "*": "cataclysm"})
    assert pricing.power_tier("bless", bless_first) is TierName.minor
    assert pricing.power_tier("meteorite", bless_first) is TierName.cataclysm

    catch_all_first = with_power_tiers(balance, {"*": "cataclysm", "bless*": "minor"})
    assert pricing.power_tier("bless", catch_all_first) is TierName.cataclysm


@pytest.mark.parametrize(
    ("power_id", "expected"),
    [
        ("bless", 5),
        ("bless_trees", 5),
        ("dragon", 50),
        ("dragon_whelp", 50),
        ("meteorite", 120),
        ("tsar_bomba", 120),
        ("grey_goo", 120),
        ("fire", 20),
        ("", 20),
        (None, 20),
    ],
)
def test_power_price_follows_balance_toml(
    balance: BalanceConfig, ignis: GodIdentity, power_id: str | None, expected: int
) -> None:
    assert cost(balance, ignis, power_id=power_id) == expected


@pytest.mark.parametrize(
    ("tool", "price_key", "expected"),
    [
        ("edit_actor", None, 5),
        ("equip", None, 5),
        ("set_law", None, 20),
        ("set_age", None, 120),
        ("start_war", None, 50),
        ("incite_rebellion", None, 50),
        ("world_overview", None, 0),
        ("whoami", None, 0),
    ],
)
def test_a_tool_takes_its_own_row_of_the_table(
    balance: BalanceConfig, ignis: GodIdentity, tool: str, price_key: str | None, expected: int
) -> None:
    assert cost(balance, ignis, tool=tool, price_key=price_key) == expected


@pytest.mark.parametrize(
    ("price_key", "expected"), [("observe", 0), ("speak", 0), ("edit_actor", 5), ("set_law", 20)]
)
def test_price_key_wins_over_the_tool_name(
    balance: BalanceConfig, ignis: GodIdentity, price_key: str, expected: int
) -> None:
    assert cost(balance, ignis, tool="cast", price_key=price_key) == expected


@pytest.mark.parametrize(
    ("radius", "expected"), [(None, 20), (1, 20), (2, 22), (3, 24), (6, 30), (0, 20)]
)
def test_radius_adds_two_per_extra_step(
    balance: BalanceConfig, ignis: GodIdentity, radius: int | None, expected: int
) -> None:
    args = {} if radius is None else {"radius": radius}
    assert cost(balance, ignis, power_id="fire", **args) == expected


@pytest.mark.parametrize(
    ("pulses", "expected"), [(None, 20), (0, 20), (1, 21), (10, 21), (11, 22), (25, 23), (100, 30)]
)
def test_pulses_cost_one_per_started_ten(
    balance: BalanceConfig, ignis: GodIdentity, pulses: int | None, expected: int
) -> None:
    args = {} if pulses is None else {"pulses": pulses}
    assert cost(balance, ignis, power_id="fire", **args) == expected


def test_radius_and_pulses_add_up(balance: BalanceConfig, ignis: GodIdentity) -> None:
    assert cost(balance, ignis, power_id="fire", radius=3, pulses=12) == 20 + 4 + 2


def test_units_multiply_the_whole_price(balance: BalanceConfig, ignis: GodIdentity) -> None:
    assert cost(balance, ignis, power_id="bless", units=3) == 15
    assert cost(balance, ignis, power_id="fire", radius=2, units=2) == 44


def test_patron_kingdom_halves_and_rounds_up(balance: BalanceConfig, ignis: GodIdentity) -> None:
    def owner(_x: int, _y: int) -> int:
        return 1

    assert cost(balance, ignis, power_id="fire", owner=owner, x=5, y=5) == 10
    assert cost(balance, ignis, power_id="bless", owner=owner, x=5, y=5) == 3


def test_rival_patron_kingdom_doubles(balance: BalanceConfig, ignis: GodIdentity) -> None:
    def owner(_x: int, _y: int) -> int:
        return 2

    assert cost(balance, ignis, power_id="fire", owner=owner, x=5, y=5, rival_kingdoms={2}) == 40


def test_a_kingdom_that_is_nobodys_patron_is_neutral(
    balance: BalanceConfig, ignis: GodIdentity
) -> None:
    def owner(_x: int, _y: int) -> int:
        return 9

    assert cost(balance, ignis, power_id="fire", owner=owner, x=5, y=5, rival_kingdoms={2}) == 20


def test_water_and_unclaimed_land_are_neutral(balance: BalanceConfig, ignis: GodIdentity) -> None:
    assert cost(balance, ignis, power_id="fire", owner=no_owner, x=5, y=5) == 20


def test_a_tile_without_an_owner_lookup_is_neutral(
    balance: BalanceConfig, ignis: GodIdentity
) -> None:
    def owner(_x: int, _y: int) -> int:
        return 1

    assert cost(balance, ignis, power_id="fire", owner=owner) == 20
    assert cost(balance, ignis, power_id="fire", owner=owner, x=5) == 20


@pytest.mark.parametrize("role", [Role.director, Role.narrator, Role.observer, Role.human])
def test_roles_that_do_not_spend_mana_pay_nothing(balance: BalanceConfig, role: Role) -> None:
    assert cost(balance, role_identity(role), power_id="meteorite", radius=5) == 0


def test_the_human_pays_when_human_uses_mana_is_on(balance: BalanceConfig) -> None:
    human = role_identity(Role.human)
    args = {"power_id": "fire"}
    assert pricing.price("cast", "power", args, balance, no_owner, human) == 0
    assert (
        pricing.price("cast", "power", args, balance, no_owner, human, human_uses_mana=True) == 20
    )


def test_an_argument_of_the_wrong_type_is_ignored(
    balance: BalanceConfig, ignis: GodIdentity
) -> None:
    assert cost(balance, ignis, power_id="fire", radius="wide", pulses=None) == 20
    assert cost(balance, ignis, power_id="fire", radius=True, pulses=False) == 20


def test_pricing_never_mutates_the_config(balance: BalanceConfig, ignis: GodIdentity) -> None:
    before = balance.model_dump()
    cost(balance, ignis, power_id="fire", radius=4, pulses=30, units=2)
    assert balance.model_dump() == before


def test_float_coordinates_reach_the_owner_lookup_as_ints(
    balance: BalanceConfig, ignis: GodIdentity
) -> None:
    seen: list[tuple[int, int]] = []

    def owner(x: int, y: int) -> int:
        seen.append((x, y))
        return 1

    # The pipeline validates a model, so JSON numbers can arrive as floats.
    assert cost(balance, ignis, power_id="fire", owner=owner, x=5.0, y=7.0) == 10
    assert seen == [(5, 7)]
    # 5.0 == 5, so only the type says the grid got a whole tile index.
    assert [type(value) for pair in seen for value in pair] == [int, int]


def test_a_float_modifier_keeps_a_whole_price_whole(
    balance: BalanceConfig, ignis: GodIdentity
) -> None:
    """50 * 1.1 is 55.00000000000001 in floats; the price is 55, not 56."""
    modifiers = balance.model_dump(mode="json")["modifiers"]
    elevated = BalanceConfig.model_validate(
        {
            **balance.model_dump(mode="json"),
            "modifiers": {**modifiers, "rival_patron_multiplier": 1.1},
        }
    )

    def owner(_x: int, _y: int) -> int:
        return 2  # nix's patron kingdom, so the rival multiplier applies

    assert cost(elevated, ignis, power_id="dragon", owner=owner, x=5, y=5, rival_kingdoms={2}) == 55

    def patron(_x: int, _y: int) -> int:
        return 1

    # The committed 0.5 still rounds up where it should: 5 * 0.5 = 2.5 -> 3.
    assert cost(balance, ignis, power_id="bless", owner=patron, x=5, y=5) == 3
