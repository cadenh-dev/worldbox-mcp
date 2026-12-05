"""Mana pricing. Pure: no I/O, no state. CONTRACTS.md section 7 and `balance.toml`.

Rules (h06-mana in `docs/plan/tasks/E2-hub-core.md`):

- A power (`price_key = "power"`) takes the tier of the first `power_tiers`
  glob that matches its `power_id`; with no match it is `moderate`.
- Every other call takes `tool_tiers[price_key or tool_name]`, or `free` when
  neither key is in the table.
- A radius above 1 adds `radius_cost_per_unit` per extra step. `pulses` adds
  `pulses_cost_per_10` per started group of 10.
- A macro multiplies the sum by `units`.
- Acting inside the god's patron kingdom applies `patron_discount`; inside
  another god's patron kingdom, `rival_patron_multiplier`.
- The answer is rounded up. A role that does not spend mana pays 0.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from fnmatch import fnmatchcase
from math import ceil
from typing import Any, Protocol

from aigod.contracts.common import Role
from aigod.contracts.config import BalanceConfig, TierName

POWER_PRICE_KEY = "power"
POWER_ARG = "power_id"
RADIUS_ARG = "radius"
PULSES_ARG = "pulses"
X_ARG = "x"
Y_ARG = "y"

# Digits kept after applying a float modifier, before rounding the price up.
DECIMALS = 9

# Owner of a tile, from the cached kingdom grid. None means unclaimed water or
# land, or a wild kingdom, so no patron modifier applies.
OwnerAt = Callable[[int, int], int | None]


class CostedGod(Protocol):
    """The two identity fields pricing reads."""

    role: Role
    patron_kingdom_id: int | None


def price(
    tool_name: str,
    price_key: str | None,
    args: Mapping[str, Any],
    balance: BalanceConfig,
    owner_at: OwnerAt,
    god: CostedGod,
    *,
    units: int = 1,
    human_uses_mana: bool = False,
    rival_kingdoms: Collection[int] = (),
) -> int:
    """Mana cost of one call, in whole points.

    `args` are the validated tool arguments. `rival_kingdoms` holds the patron
    kingdom ids of the other gods: a tile owned by one of them is worth
    `rival_patron_multiplier`.
    """
    if not pays_mana(god, human_uses_mana=human_uses_mana):
        return 0
    cost = tier_cost(tool_name, price_key, args, balance)
    cost += radius_cost(args, balance)
    cost += pulses_cost(args, balance)
    cost *= max(units, 1)
    # A float factor leaves 55.00000000000001 for 50 * 1.1; round away the noise
    # so a whole result stays whole.
    return ceil(round(cost * zone_factor(args, balance, owner_at, god, rival_kingdoms), DECIMALS))


def pays_mana(god: CostedGod, *, human_uses_mana: bool = False) -> bool:
    """True for gods, the audience, and humans with `human_uses_mana` on."""
    if god.role in (Role.god, Role.audience):
        return True
    return god.role == Role.human and human_uses_mana


def tier_of(
    tool_name: str, price_key: str | None, args: Mapping[str, Any], balance: BalanceConfig
) -> TierName:
    """The tier a call falls in, before any modifier."""
    if price_key == POWER_PRICE_KEY:
        return power_tier(args.get(POWER_ARG), balance)
    key = price_key or tool_name
    return balance.tool_tiers.get(key, TierName.free)


def power_tier(power_id: Any, balance: BalanceConfig) -> TierName:
    """First `power_tiers` glob that matches, else `moderate`."""
    if isinstance(power_id, str) and power_id != "":
        for pattern, tier in balance.power_tiers.items():
            if fnmatchcase(power_id, pattern):
                return tier
    return TierName.moderate


def tier_cost(
    tool_name: str, price_key: str | None, args: Mapping[str, Any], balance: BalanceConfig
) -> int:
    """`tiers` value of the call's tier."""
    tier = tier_of(tool_name, price_key, args, balance)
    return getattr(balance.tiers, tier.value)


def radius_cost(args: Mapping[str, Any], balance: BalanceConfig) -> int:
    """Extra mana for a brush radius above 1."""
    radius = _whole(args.get(RADIUS_ARG))
    if radius is None or radius <= 1:
        return 0
    return balance.modifiers.radius_cost_per_unit * (radius - 1)


def pulses_cost(args: Mapping[str, Any], balance: BalanceConfig) -> int:
    """Extra mana for repeated pulses, one charge per started group of 10."""
    pulses = _whole(args.get(PULSES_ARG))
    if pulses is None or pulses <= 0:
        return 0
    return balance.modifiers.pulses_cost_per_10 * ceil(pulses / 10)


def zone_factor(
    args: Mapping[str, Any],
    balance: BalanceConfig,
    owner_at: OwnerAt,
    god: CostedGod,
    rival_kingdoms: Collection[int] = (),
) -> float:
    """Patron discount or rival multiplier for the call's tile. 1.0 otherwise."""
    x, y = _whole(args.get(X_ARG)), _whole(args.get(Y_ARG))
    if x is None or y is None:
        return 1.0
    owner = owner_at(x, y)
    if owner is None:
        return 1.0
    patron = god.patron_kingdom_id
    if patron is not None and owner == patron:
        return balance.modifiers.patron_discount
    if owner in rival_kingdoms:
        return balance.modifiers.rival_patron_multiplier
    return 1.0


def _whole(value: Any) -> int | None:
    """`value` as an int, or None when it is missing, a bool, or not a number.

    A float that is a whole number counts; the tool arguments are JSON.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None
