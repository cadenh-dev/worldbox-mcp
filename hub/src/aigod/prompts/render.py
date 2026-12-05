"""Render persona prompt packs with live balance and identity values."""

from __future__ import annotations

import re
from collections.abc import Mapping

from aigod.contracts.common import Role
from aigod.contracts.config import (
    BalanceConfig,
    BalanceModifiers,
    Cooldowns,
    DestructivePowers,
    TierCosts,
    TierName,
)
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.ports import PromptPack
from aigod.gods.registry import GodIdentity
from aigod.prompts.loader import PackTemplate, load_packs

_PLACEHOLDER_RE = re.compile(r"\{([a-zA-Z0-9_.]+)\}")


def default_balance_config() -> BalanceConfig:
    """Return the CONTRACTS.md §9.3 default balance configuration."""
    return BalanceConfig(
        tiers=TierCosts(free=0, minor=5, moderate=20, major=50, cataclysm=120),
        power_tiers={
            "tsar_bomba": TierName.cataclysm,
            "grey_goo": TierName.cataclysm,
            "meteorite*": TierName.cataclysm,
            "dragon*": TierName.major,
            "bless*": TierName.minor,
        },
        tool_tiers={
            "observe": TierName.free,
            "speak": TierName.free,
            "edit_actor": TierName.minor,
            "equip": TierName.minor,
            "set_law": TierName.moderate,
            "set_age": TierName.cataclysm,
            "start_war": TierName.major,
            "incite_rebellion": TierName.major,
            "spawn": TierName.minor,
            "paint": TierName.minor,
            "order_actor": TierName.minor,
            "rename": TierName.minor,
            "cancel_plot": TierName.minor,
            "end_war": TierName.moderate,
            "make_alliance": TierName.moderate,
            "dissolve_alliance": TierName.moderate,
            "start_plot": TierName.major,
        },
        modifiers=BalanceModifiers(
            radius_cost_per_unit=2,
            pulses_cost_per_10=1,
            patron_discount=0.5,
            rival_patron_multiplier=2.0,
        ),
        cooldowns_s=Cooldowns(major=30, cataclysm=120),
        destructive=DestructivePowers(
            powers=["tsar_bomba", "grey_goo", "meteorite*", "plague*", "zombie*", "acid*"]
        ),
    )


def _format_cooldowns(cooldowns: Cooldowns) -> str:
    parts: list[str] = []
    for tier in ("cataclysm", "major", "moderate", "minor", "free"):
        seconds = getattr(cooldowns, tier)
        if seconds > 0:
            parts.append(f"{tier} {seconds}s")
    return ", ".join(parts) if parts else "none"


def _format_tiers(tiers: TierCosts) -> str:
    return (
        f"free={tiers.free}, minor={tiers.minor}, moderate={tiers.moderate}, "
        f"major={tiers.major}, cataclysm={tiers.cataclysm}"
    )


def _build_context(
    identity: GodIdentity,
    balance: int | None,
    balance_config: BalanceConfig,
) -> dict[str, str]:
    pool = identity.config.mana
    if identity.role is not Role.god:
        mana_start = "N/A (no mana)"
        mana_max = "N/A (no mana)"
        mana_regen = "N/A (no mana)"
        mana_current = "N/A (no mana)"
    elif pool is None:
        mana_start = "unlimited"
        mana_max = "unlimited"
        mana_regen = "0"
        mana_current = str(balance) if balance is not None else "unlimited"
    else:
        mana_start = str(pool.start)
        mana_max = str(pool.max)
        mana_regen = str(pool.regen_per_year)
        mana_current = str(balance) if balance is not None else "unknown"

    mods = balance_config.modifiers
    tiers = balance_config.tiers
    discount_pct = round((1.0 - mods.patron_discount) * 100)
    if identity.patron_kingdom_id is not None:
        patron = f"kingdom #{identity.patron_kingdom_id}"
        patron_sentence = f"Your patron realm is `{patron}`."
        patron_target = f"`{patron}`"
        patron_territories_line = (
            f"\n- **Patron territories**: acting inside your patron kingdom gives a "
            f"`{discount_pct}%` discount (`{mods.patron_discount:g}x` cost); acting inside "
            f"another god's patron kingdom costs `{mods.rival_patron_multiplier:g}x` mana."
        )
        rival_patron_territories_line = (
            f"\n- **Patron territories**: acting inside `{patron}` gives you a "
            f"`{discount_pct}%` discount (`{mods.patron_discount:g}x` cost); acting inside "
            f"a rival god's patron kingdom costs `{mods.rival_patron_multiplier:g}x` mana."
        )
    else:
        patron = "none yet"
        patron_sentence = "You have no patron kingdom yet; use `list_kingdoms` to find one."
        patron_target = "your chosen kingdom"
        patron_territories_line = ""
        rival_patron_territories_line = ""

    return {
        "god.id": identity.god_id,
        "god.role": identity.role.value,
        "god.patron_kingdom": patron,
        "god.patron_sentence": patron_sentence,
        "god.patron_target": patron_target,
        "god.persona": identity.config.persona,
        "mana.current": mana_current,
        "mana.start": mana_start,
        "mana.max": mana_max,
        "mana.regen_per_year": mana_regen,
        "balance.tiers.free": str(tiers.free),
        "balance.tiers.minor": str(tiers.minor),
        "balance.tiers.moderate": str(tiers.moderate),
        "balance.tiers.major": str(tiers.major),
        "balance.tiers.cataclysm": str(tiers.cataclysm),
        "balance.tiers_summary": _format_tiers(tiers),
        "balance.cooldowns.free": str(balance_config.cooldowns_s.free),
        "balance.cooldowns.minor": str(balance_config.cooldowns_s.minor),
        "balance.cooldowns.moderate": str(balance_config.cooldowns_s.moderate),
        "balance.cooldowns.major": str(balance_config.cooldowns_s.major),
        "balance.cooldowns.cataclysm": str(balance_config.cooldowns_s.cataclysm),
        "balance.cooldowns_summary": _format_cooldowns(balance_config.cooldowns_s),
        "balance.modifiers.radius_cost_per_unit": str(mods.radius_cost_per_unit),
        "balance.modifiers.pulses_cost_per_10": str(mods.pulses_cost_per_10),
        "balance.modifiers.patron_discount": f"{mods.patron_discount:g}x",
        "balance.modifiers.patron_discount_pct": f"{discount_pct}%",
        "balance.modifiers.rival_patron_multiplier": f"{mods.rival_patron_multiplier:g}x",
        "balance.patron_territories_line": patron_territories_line,
        "balance.rival_patron_territories_line": rival_patron_territories_line,
    }


def render_pack(
    pack: PackTemplate,
    identity: GodIdentity,
    balance: int | None,
    balance_config: BalanceConfig,
) -> str:
    """Substitute all placeholders in `pack` and return the rendered Markdown."""
    context = _build_context(identity, balance, balance_config)

    def _replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in context:
            raise HubError(
                HubErrorCode.INTERNAL,
                f"prompt pack {pack.id} references unknown placeholder {{{key}}}",
                {"pack_id": pack.id, "placeholder": key},
            )
        return context[key]

    return _PLACEHOLDER_RE.sub(_replace, pack.body)


class PromptPackStore:
    """In-memory store of persona prompt packs implementing `PromptPacks`."""

    def __init__(
        self,
        balance_config: BalanceConfig | None = None,
        packs: Mapping[str, PackTemplate] | None = None,
    ) -> None:
        self._balance_config = balance_config or default_balance_config()
        self._packs: dict[str, PackTemplate] = dict(packs) if packs is not None else load_packs()

    def list_for(self, identity: GodIdentity) -> list[PromptPack]:
        """List prompt packs available to `identity`'s role."""
        return [
            PromptPack(id=pack.id, title=pack.title, description=pack.description)
            for pack in self._packs.values()
            if identity.role is Role.human or identity.role in pack.roles
        ]

    def render(self, pack_id: str, identity: GodIdentity, balance: int | None) -> str:
        """Render `pack_id` for `identity` with current mana `balance`."""
        pack = self._packs.get(pack_id)
        if pack is None:
            raise HubError(
                HubErrorCode.NOT_FOUND,
                f"unknown prompt pack: {pack_id}",
                {"pack_id": pack_id},
            )
        return render_pack(pack, identity, balance, self._balance_config)


def render(
    pack_id: str,
    identity: GodIdentity,
    balance: int | None,
    *,
    balance_config: BalanceConfig | None = None,
) -> str:
    """Render a prompt pack by id for `identity` and mana `balance`."""
    return PromptPackStore(balance_config=balance_config).render(pack_id, identity, balance)
