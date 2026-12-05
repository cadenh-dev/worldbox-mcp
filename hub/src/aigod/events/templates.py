"""One sentence per WorldLog id. Missing specials are left out, not the word None."""

from __future__ import annotations

# Asset ids from GAME_API.md section 3. `auto_tester` is ignored.
WORLD_LOG_IDS: tuple[str, ...] = (
    "king_new",
    "king_left",
    "king_fled_capital",
    "king_fled_city",
    "king_dead",
    "king_killed",
    "favorite_dead",
    "favorite_killed",
    "city_new",
    "log_city_revolted",
    "diplomacy_war_ended",
    "diplomacy_war_started",
    "total_war_started",
    "alliance_new",
    "alliance_dissolved",
    "kingdom_new",
    "kingdom_destroyed",
    "kingdom_shattered",
    "kingdom_fractured",
    "kingdom_royal_clan_new",
    "kingdom_royal_clan_changed",
    "kingdom_royal_clan_dead",
    "city_destroyed",
    "worldlog_disaster_tornado",
    "worldlog_disaster_meteorite",
    "worldlog_disaster_hellspawn",
    "worldlog_disaster_earthquake",
    "worldlog_disaster_greg_abominations",
    "worldlog_disaster_ice_ones",
    "worldlog_disaster_sudden_snowman",
    "worldlog_disaster_garden_surprise",
    "worldlog_disaster_dragon_from_farlands",
    "worldlog_disaster_bandits",
    "worldlog_disaster_alien_invasion",
    "worldlog_disaster_biomass",
    "worldlog_disaster_tumor",
    "worldlog_disaster_heatwave",
    "worldlog_disaster_evil_mage",
    "worldlog_disaster_underground_necromancer",
    "worldlog_disaster_mad_thoughts",
)

# `{special1}` `{special2}` `{special3}` are the WorldLog name slots.
# king_killed matches the example in CONTRACTS.md section 3.1:
# special1 kingdom, special2 king, special3 killer.
_TEMPLATES: dict[str, str] = {
    "king_new": "{special2} became king of {special1}",
    "king_left": "King {special2} left {special1}",
    "king_fled_capital": "King {special2} fled the capital of {special1}",
    "king_fled_city": "King {special2} fled the city of {special1}",
    "king_dead": "King {special2} of {special1} died",
    "king_killed": "King {special2} of {special1} was killed by {special3}",
    "favorite_dead": "{special2} of {special1} died",
    "favorite_killed": "{special2} of {special1} was killed by {special3}",
    "city_new": "The city of {special1} was founded",
    "log_city_revolted": "{special1} revolted",
    "diplomacy_war_ended": "The war between {special1} and {special2} ended",
    "diplomacy_war_started": "{special1} declared war on {special2}",
    "total_war_started": "{special1} began a total war against {special2}",
    "alliance_new": "{special1} formed an alliance",
    "alliance_dissolved": "The alliance {special1} was dissolved",
    "kingdom_new": "The kingdom of {special1} was founded",
    "kingdom_destroyed": "The kingdom of {special1} was destroyed",
    "kingdom_shattered": "The kingdom of {special1} shattered",
    "kingdom_fractured": "The kingdom of {special1} fractured",
    "kingdom_royal_clan_new": "A new royal clan, {special1}, rose in {special2}",
    "kingdom_royal_clan_changed": "The royal clan of {special2} changed to {special1}",
    "kingdom_royal_clan_dead": "The royal clan {special1} died out",
    "city_destroyed": "The city of {special1} was destroyed",
    "worldlog_disaster_tornado": "A tornado struck {special1}",
    "worldlog_disaster_meteorite": "A meteorite struck {special1}",
    "worldlog_disaster_hellspawn": "Hellspawn appeared near {special1}",
    "worldlog_disaster_earthquake": "An earthquake struck {special1}",
    "worldlog_disaster_greg_abominations": "Greg's abominations appeared near {special1}",
    "worldlog_disaster_ice_ones": "The ice ones appeared near {special1}",
    "worldlog_disaster_sudden_snowman": "A sudden snowman appeared near {special1}",
    "worldlog_disaster_garden_surprise": "A garden surprise appeared near {special1}",
    "worldlog_disaster_dragon_from_farlands": "A dragon from the farlands appeared near {special1}",
    "worldlog_disaster_bandits": "Bandits appeared near {special1}",
    "worldlog_disaster_alien_invasion": "Aliens invaded near {special1}",
    "worldlog_disaster_biomass": "Biomass spread near {special1}",
    "worldlog_disaster_tumor": "A tumor spread near {special1}",
    "worldlog_disaster_heatwave": "A heatwave struck {special1}",
    "worldlog_disaster_evil_mage": "An evil mage appeared near {special1}",
    "worldlog_disaster_underground_necromancer": (
        "An underground necromancer appeared near {special1}"
    ),
    "worldlog_disaster_mad_thoughts": "Mad thoughts spread near {special1}",
    "world_loaded": "A world was loaded",
    "age_changed": "World age changed to {special1}",
}


def render_text(
    asset_id: str,
    special1: str | None,
    special2: str | None,
    special3: str | None,
) -> str:
    """Fill the template for `asset_id`. Unknown ids get a generic sentence."""
    template = _TEMPLATES.get(asset_id)
    if template is None:
        return _generic(asset_id, special1, special2, special3)
    text = template.format(
        special1=special1 or "",
        special2=special2 or "",
        special3=special3 or "",
    )
    collapsed = " ".join(text.split())
    return collapsed or asset_id


def _generic(
    asset_id: str,
    special1: str | None,
    special2: str | None,
    special3: str | None,
) -> str:
    names = [name for name in (special1, special2, special3) if name]
    label = asset_id.replace("_", " ")
    if not names:
        return label
    return f"{label}: {', '.join(names)}"
