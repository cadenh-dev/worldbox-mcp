"""Deterministic fixture world used by the fake bridge tests.

`make_world(seed=1)` always returns an equal `FakeWorld`: same ids, names,
colors, coordinates and chronicle lines. Tests may change the returned world
freely; each call builds a fresh one.
"""

from __future__ import annotations

import random
from typing import Any

from fakes.fake_world import (
    AGES,
    WORLD_LAWS,
    Actor,
    Alliance,
    City,
    FakeWorld,
    Kingdom,
    Law,
    War,
)

# Four kingdoms: id, name, race, color. Names and colors are distinct on purpose.
KINGDOMS: list[dict[str, Any]] = [
    {"id": 1, "name": "Aletalda", "race": "human", "color_hex": "#3d7ec9"},
    {"id": 2, "name": "Eldergrove", "race": "elf", "color_hex": "#4f9d4f"},
    {"id": 3, "name": "Irondeep", "race": "dwarf", "color_hex": "#a86a2c"},
    {"id": 4, "name": "Grumhold", "race": "orc", "color_hex": "#a63c3c"},
]

CITY_NAMES: list[str] = [
    "Aleta",
    "Brimford",
    "Elderhold",
    "Sylvanwatch",
    "Ironhall",
    "Stonegate",
    "Grumfast",
    "Redspear",
]

ACTOR_NAMES: list[str] = [
    "Aden",
    "Bera",
    "Cael",
    "Dain",
    "Eira",
    "Fenn",
    "Gala",
    "Holt",
    "Iris",
    "Jory",
    "Kael",
    "Lior",
    "Mira",
    "Nero",
    "Orla",
    "Piet",
    "Quin",
    "Rhea",
    "Sena",
    "Tor",
    "Ulric",
    "Veda",
    "Wren",
    "Xara",
    "Ysol",
    "Zane",
    "Bram",
    "Cora",
    "Dell",
    "Ewan",
    "Fira",
    "Gorm",
    "Hale",
    "Ivo",
    "Joss",
    "Kira",
    "Lark",
    "Mott",
    "Nira",
    "Oren",
]

TRAITS: list[str] = ["strong", "quick", "smart", "wise", "tough", "nimble"]

MAP_SIZE = 96
# Actors and cities stay away from the water border that `FakeWorld._base_tile` paints.
LAND_MIN = 12
LAND_MAX = MAP_SIZE - 12
ACTORS_PER_KINGDOM = 10
# Actor slots 0 is the king, 1 and 5 lead the kingdom's two cities. Each leader
# lives in the city it leads, so slot 5 belongs to the second city's group.
LEADER_SLOTS = (1, 5)


def make_world(seed: int = 1) -> FakeWorld:
    """Build the 96x96 fixture world: 4 kingdoms, 8 cities, 40 actors, 1 war.

    The world starts as if it had been generated and the game had captured four
    Chronicle lines (seqs 1..4). It does not seed an `aigod_world_loaded` event:
    the fixture is a world that already exists, and a test that loads or
    generates gets exactly one from `world_replaced`. Keeping it out of the
    fixture leaves `event_ring` seqs stable for every test that reads them.
    """
    rng = random.Random(seed)
    world = FakeWorld(width=MAP_SIZE, height=MAP_SIZE, seed=seed)

    world.laws = [Law(id=law_id, enabled=True) for law_id in WORLD_LAWS]
    world.ages = list(AGES)
    world.age_id = "age_hope"
    world.next_age_id = AGES[1]
    world.speed_id = "x1"

    world.kingdoms = [
        Kingdom(
            id=int(entry["id"]),
            name=str(entry["name"]),
            race=str(entry["race"]),
            color_hex=str(entry["color_hex"]),
            created_year=1,
        )
        for entry in KINGDOMS
    ]
    world.kingdoms_ever_created = len(world.kingdoms)

    for index, city_name in enumerate(CITY_NAMES):
        kingdom = world.kingdoms[index // 2]
        city = City(
            id=index + 1,
            name=city_name,
            kingdom_id=kingdom.id,
            x=rng.randint(LAND_MIN, LAND_MAX),
            y=rng.randint(LAND_MIN, LAND_MAX),
            buildings=3 + index,
            created_year=1,
        )
        world.cities.append(city)
        if kingdom.capital_city_id is None:
            kingdom.capital_city_id = city.id
    world.cities_ever_created = len(world.cities)

    for kingdom in world.kingdoms:
        cities = world.kingdom_cities(kingdom.id)
        for slot in range(ACTORS_PER_KINGDOM):
            actor_id = len(world.actors) + 1
            city = cities[0 if slot < 5 else 1]
            actor = Actor(
                id=actor_id,
                name=ACTOR_NAMES[(actor_id - 1) % len(ACTOR_NAMES)],
                race=kingdom.race,
                x=min(max(city.x + rng.randint(-3, 3), LAND_MIN), LAND_MAX),
                y=min(max(city.y + rng.randint(-3, 3), LAND_MIN), LAND_MAX),
                kingdom_id=kingdom.id,
                city_id=city.id,
                age=rng.randint(16, 60),
                level=rng.randint(1, 10),
                max_health=100,
                health=rng.randint(70, 100),
                kills=rng.randint(0, 4),
                is_king=slot == 0,
                traits=[TRAITS[(actor_id + offset) % len(TRAITS)] for offset in range(2)],
            )
            if slot == 0:
                kingdom.king_actor_id = actor.id
            if slot in LEADER_SLOTS:
                # One leader for each of the kingdom's two cities.
                cities[LEADER_SLOTS.index(slot)].leader_actor_id = actor.id
            world.actors.append(actor)
    world.next_actor_id = len(world.actors) + 1
    world.population_lifetime = len(world.actors)

    world.wars = [
        War(
            id=1,
            name="Aletalda-Eldergrove War",
            type_id="normal",
            attacker_ids=[1],
            defender_ids=[2],
            started_year=1,
        )
    ]
    world.alliances = [Alliance(id=1, name="Northern Pact", kingdom_ids=[3, 4], created_year=1)]

    capital = world.kingdom_cities(1)[0]
    world.add_event("kingdom_new", special1="Aletalda", kingdom_id=1, x=capital.x, y=capital.y)
    world.add_event("kingdom_new", special1="Eldergrove", kingdom_id=2)
    world.add_event("diplomacy_war_started", special1="Eldergrove", kingdom_id=1)
    world.add_event("alliance_new", special1="Northern Pact", kingdom_id=3)
    return world
