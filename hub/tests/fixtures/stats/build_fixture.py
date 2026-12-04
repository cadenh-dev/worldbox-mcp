"""Builds a small `stats.s3db` fixture with the real game column names.

The column lists match the tables of the game's stats database
(GAME_API.md section 4), confirmed against a read-only copy of the real
`stats.s3db` on 2026-12-04. No user data is embedded: every row is
synthetic and deterministic.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

KINGDOM_YEARLY_COLUMNS = (
    "id",
    "timestamp",
    "population",
    "adults",
    "children",
    "boats",
    "army",
    "sick",
    "hungry",
    "starving",
    "happy",
    "kills",
    "deaths",
    "births",
    "joined",
    "left",
    "moved",
    "migrated",
    "territory",
    "buildings",
    "homeless",
    "housed",
    "food",
    "families",
    "males",
    "females",
    "cities",
    "renown",
    "money",
    "deaths_eaten",
    "deaths_hunger",
    "deaths_natural",
    "deaths_plague",
    "deaths_poison",
    "deaths_infection",
    "deaths_tumor",
    "deaths_acid",
    "deaths_fire",
    "deaths_divine",
    "deaths_weapon",
    "deaths_gravity",
    "deaths_drowning",
    "deaths_water",
    "deaths_explosion",
    "deaths_other",
    "metamorphosis",
    "evolutions",
    "auto",
)

WORLD_YEARLY_COLUMNS = (
    "id",
    "timestamp",
    "alliances",
    "alliances_dissolved",
    "alliances_made",
    "books",
    "books_burnt",
    "books_read",
    "books_written",
    "cities",
    "cities_rebelled",
    "cities_conquered",
    "cities_created",
    "cities_destroyed",
    "clans",
    "clans_created",
    "clans_destroyed",
    "creatures_born",
    "creatures_created",
    "cultures",
    "cultures_created",
    "cultures_forgotten",
    "deaths_eaten",
    "deaths_hunger",
    "deaths_natural",
    "deaths_poison",
    "deaths_infection",
    "deaths_tumor",
    "deaths_acid",
    "deaths_fire",
    "deaths_divine",
    "deaths_weapon",
    "deaths_gravity",
    "deaths_drowning",
    "deaths_water",
    "deaths_explosion",
    "metamorphosis",
    "evolutions",
    "deaths_other",
    "deaths_plague",
    "deaths_total",
    "families",
    "families_created",
    "families_destroyed",
    "houses",
    "houses_built",
    "houses_destroyed",
    "infected",
    "islands",
    "kingdoms",
    "kingdoms_created",
    "kingdoms_destroyed",
    "languages",
    "languages_created",
    "languages_forgotten",
    "peaces_made",
    "plots",
    "plots_forgotten",
    "plots_started",
    "plots_succeeded",
    "population_civ",
    "population_beasts",
    "religions",
    "religions_created",
    "religions_forgotten",
    "subspecies",
    "subspecies_created",
    "subspecies_extinct",
    "trees",
    "vegetation",
    "wars",
    "wars_started",
    "grass",
    "savanna",
    "jungle",
    "desert",
    "lemon",
    "permafrost",
    "swamp",
    "crystal",
    "enchanted",
    "corruption",
    "infernal",
    "candy",
    "mushroom",
    "wasteland",
    "birch",
    "maple",
    "rocklands",
    "garlic",
    "flower",
    "celestial",
    "clover",
    "singularity",
    "paradox",
    "sand",
    "biomass",
    "cybertile",
    "pumpkin",
    "tumor",
    "water",
    "soil",
    "summit",
    "mountains",
    "hills",
    "lava",
    "pit",
    "field",
    "fireworks",
    "frozen",
    "fuse",
    "ice",
    "landmine",
    "road",
    "snow",
    "tnt",
    "wall",
    "water_bomb",
    "grey_goo",
    "auto",
)

WAR_YEARLY_COLUMNS = (
    "id",
    "timestamp",
    "population",
    "army",
    "kingdoms",
    "cities",
    "population_attackers",
    "population_defenders",
    "army_attackers",
    "army_defenders",
    "deaths_attackers",
    "deaths_defenders",
    "money_attackers",
    "money_defenders",
    "deaths",
    "renown",
    "auto",
)

LOG_MESSAGE_COLUMNS = (
    "asset_id",
    "timestamp",
    "special1",
    "special2",
    "special3",
    "color_special_1",
    "color_special_2",
    "color_special_3",
    "unit_id",
    "kingdom_id",
    "x",
    "y",
)

SECONDS_PER_YEAR = 60

# (asset_id, year, offset_s, special1, special2, unit_id, kingdom_id, x, y);
# kingdom_id is None when the row names no kingdom (a nullable column).
LogRow = tuple[
    str,
    int,
    int,
    str | None,
    str | None,
    int,
    int | None,
    int | None,
    int | None,
]
LOG_MESSAGES: tuple[LogRow, ...] = (
    ("kingdom_new", 1, 2, "Alpha", None, -1, 1, 10, 20),
    ("kingdom_new", 1, 2, "Beta", None, -1, 2, 11, 21),
    ("city_new", 3, 5, "Alpha", "Oldtown", -1, 1, 30, 40),
    ("diplomacy_war_started", 5, 5, "Alpha", "Beta", -1, 1, None, None),
    ("kingdom_destroyed", 6, 5, "Beta", None, -1, 2, None, None),
    ("kingdom_killed", 11, 0, "Gamma", None, -1, 3, 12, 13),
)


def build_fixture_db(
    path: str | Path, *, years: int = 30, log_rows: tuple[LogRow, ...] | None = None
) -> Path:
    """Write a synthetic stats database with the real schema shape.

    Kingdom 1 lives for `years` years, kingdom 2 only for the first ten,
    war 100 for the first twenty. Yearly5 and Yearly10 carry the same
    kingdom values sampled every 5 and 10 years. `log_rows` replaces the
    default log messages (empty means an empty `WorldLogMessage` table).
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(target)
    try:
        _create_yearly_table(connection, "KingdomYearly1", KINGDOM_YEARLY_COLUMNS)
        _create_yearly_table(connection, "KingdomYearly5", KINGDOM_YEARLY_COLUMNS)
        _create_yearly_table(connection, "KingdomYearly10", KINGDOM_YEARLY_COLUMNS)
        _create_yearly_table(connection, "WorldYearly1", WORLD_YEARLY_COLUMNS)
        _create_yearly_table(connection, "WarYearly1", WAR_YEARLY_COLUMNS)
        _create_log_table(connection)
        _fill_yearly(connection, years)
        _fill_log(connection, LOG_MESSAGES if log_rows is None else log_rows)
        connection.commit()
    finally:
        connection.close()
    return target


def _create_yearly_table(
    connection: sqlite3.Connection, name: str, columns: tuple[str, ...]
) -> None:
    parts = [f'"{columns[0]}" INT NOT NULL', f'"{columns[1]}" INT NOT NULL']
    parts += [f'"{column}" INT' for column in columns[2:]]
    parts.append(f'PRIMARY KEY ("{columns[0]}", "{columns[1]}")')
    connection.execute(f'CREATE TABLE "{name}" ({", ".join(parts)})')


LOG_TABLE_NAME = "WorldLogMessage"


def _create_log_table(connection: sqlite3.Connection) -> None:
    parts = [
        '"asset_id" VARCHAR NOT NULL',
        '"timestamp" INT NOT NULL',
        '"special1" VARCHAR',
        '"special2" VARCHAR',
        '"special3" VARCHAR',
        '"color_special_1" VARCHAR',
        '"color_special_2" VARCHAR',
        '"color_special_3" VARCHAR',
        '"unit_id" INT',
        '"kingdom_id" INT',
        '"x" INT',
        '"y" INT',
    ]
    connection.execute(f'CREATE TABLE "{LOG_TABLE_NAME}" ({", ".join(parts)})')


def _fill_yearly(connection: sqlite3.Connection, years: int) -> None:
    kingdoms: list[tuple[int, int]] = [(1, years), (2, min(years, 10))]
    for table, step in (
        ("KingdomYearly1", 1),
        ("KingdomYearly5", 5),
        ("KingdomYearly10", 10),
    ):
        rows = []
        for kingdom_id, lifetime in kingdoms:
            for year in range(1, lifetime + 1, step):
                rows.append(_kingdom_row(kingdom_id, year))
        _insert(connection, table, KINGDOM_YEARLY_COLUMNS, rows)
    rows = [_world_row(year) for year in range(1, years + 1)]
    _insert(connection, "WorldYearly1", WORLD_YEARLY_COLUMNS, rows)
    rows = [_war_row(year) for year in range(1, min(years, 20) + 1)]
    _insert(connection, "WarYearly1", WAR_YEARLY_COLUMNS, rows)


def _fill_log(connection: sqlite3.Connection, rows_to_log: tuple[LogRow, ...]) -> None:
    rows = []
    for asset_id, year, offset, special1, special2, unit_id, kingdom_id, x, y in rows_to_log:
        timestamp = (year - 1) * SECONDS_PER_YEAR + offset
        rows.append(
            (
                asset_id,
                timestamp,
                special1,
                special2,
                None,
                None,
                None,
                None,
                unit_id,
                kingdom_id,
                x,
                y,
            )
        )
    _insert(connection, LOG_TABLE_NAME, LOG_MESSAGE_COLUMNS, rows)


def _insert(
    connection: sqlite3.Connection,
    table: str,
    columns: tuple[str, ...],
    rows: list[tuple[object, ...]],
) -> None:
    if not rows:
        return
    names = ", ".join(f'"{column}"' for column in columns)
    placeholders = ", ".join("?" for _ in columns)
    connection.executemany(f'INSERT INTO "{table}" ({names}) VALUES ({placeholders})', rows)


def _kingdom_row(kingdom_id: int, year: int) -> tuple[object, ...]:
    values = {"id": kingdom_id, "timestamp": (year - 1) * SECONDS_PER_YEAR}
    if kingdom_id == 1:
        values["population"] = 1000 + 10 * (year - 1)
        values["deaths"] = (year - 1) % 7
        values["renown"] = year
    else:
        values["population"] = 500 + 5 * (year - 1)
        values["deaths"] = year - 1
        values["renown"] = 0
    return tuple(values.get(column, 0) for column in KINGDOM_YEARLY_COLUMNS)


def _world_row(year: int) -> tuple[object, ...]:
    values = {
        "id": 0,
        "timestamp": (year - 1) * SECONDS_PER_YEAR,
        "population_civ": 100 * year,
        "wars_started": 1 if year % 5 == 0 else 0,
        "cities_created": year - 1,
        "cities_destroyed": max(0, year - 10),
        "kingdoms": 2,
    }
    return tuple(values.get(column, 0) for column in WORLD_YEARLY_COLUMNS)


def _war_row(year: int) -> tuple[object, ...]:
    values = {
        "id": 100,
        "timestamp": (year - 1) * SECONDS_PER_YEAR,
        "population": 1000 - 5 * (year - 1),
        "deaths_attackers": 10 * (year - 1),
        "deaths_defenders": 5 * (year - 1),
        "deaths": 15 * (year - 1),
    }
    return tuple(values.get(column, 0) for column in WAR_YEARLY_COLUMNS)
