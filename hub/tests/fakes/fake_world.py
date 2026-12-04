"""In-memory stand-in for the game world that the fake bridge serves.

Handlers receive one `FakeWorld` and change it. Handler-private state lives in
`world.ext` under a key named after the handler module, for example
`world.ext["markers"]`. A handler whose state models saved world data adds its
key to `world.saved_ext_keys`; saves then include that entry and a load puts it
back. Entries outside that set are bridge-side and survive a load, the same way
`tick` and `power_log` do.

The asset catalogs are per-world copies of the module-level defaults at the
bottom of this file: `world.god_powers`, `world.actor_assets`, `world.tile_types`
and `world.time_scales`. A test that needs another asset changes the world, for
example `world.god_powers.append({"id": "plague", ...})`. The module-level lists
are defaults only, so one test cannot leak a patched catalog into the next.

The fake is deliberately stricter than the live game in two places, so a hub
test cannot pass here and fail live: handlers reject argument names the command
does not declare (`reject_unknown`), and they enforce the ranges the upstream
JSON schemas state. Where upstream itself clamps a value instead of rejecting it
(`query_actors.limit`, `screenshot.quality`), the fake clamps too.

`tick` advances only on mutations: every accepted action, every control change
and every load or generate bumps it, and reads never do. The fake has no clock
of its own, so a hub polling `tick` sees progress exactly when the world
changed. The asynchronous load is modelled by `load_latency_calls` plus
`settle_pending_load` / `settle_after_command` (see those docstrings).
"""

from __future__ import annotations

import copy
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from aigod.contracts.bridge import RawEvent

SECONDS_PER_YEAR = 60.0

# CONTRACTS.md 2.2: the bridge keeps the last 5000 captured messages.
EVENT_RING_CAPACITY = 5000

# CONTRACTS.md 2.2: every world load and every generate adds this event.
WORLD_LOADED_ASSET_ID = "aigod_world_loaded"

TILE_TYPES: list[dict[str, Any]] = [
    {"id": "deep_ocean", "color_hex": "#1d3b63", "has_biome_tags": False},
    {"id": "shallow_ocean", "color_hex": "#2f6ea8", "has_biome_tags": False},
    {"id": "sand", "color_hex": "#e3d9a4", "has_biome_tags": True},
    {"id": "soil_low", "color_hex": "#6f8f4a", "has_biome_tags": True},
    {"id": "soil_high", "color_hex": "#4f7a38", "has_biome_tags": True},
    {"id": "mountains", "color_hex": "#8b8b8b", "has_biome_tags": True},
    {"id": "lava0", "color_hex": "#c1440e", "has_biome_tags": False},
    {"id": "ice", "color_hex": "#cfe8f5", "has_biome_tags": False},
]
# An immutable tuple, unlike the per-world catalogs above: a top tile is only a
# paintable id string, so no test ever needs to patch it, and a tuple cannot leak
# a mutation into the next world.
TOP_TILE_IDS: tuple[str, ...] = ("top_forest", "top_rock", "top_flowers")
WATER_TILES = frozenset({"deep_ocean", "shallow_ocean", "water"})

ACTOR_ASSETS: list[dict[str, Any]] = [
    {"id": "human", "race": "human", "asset_type": "actor"},
    {"id": "elf", "race": "elf", "asset_type": "actor"},
    {"id": "dwarf", "race": "dwarf", "asset_type": "actor"},
    {"id": "orc", "race": "orc", "asset_type": "actor"},
    {"id": "dragon", "race": "dragon", "asset_type": "actor"},
    {"id": "wolf", "race": "wolf", "asset_type": "actor"},
    {"id": "bear", "race": "bear", "asset_type": "actor"},
    {"id": "chicken", "race": "chicken", "asset_type": "actor"},
    {"id": "kraken", "race": "kraken", "asset_type": "actor"},
    {"id": "cthulhu", "race": "cthulhu", "asset_type": "actor"},
]
WATER_ACTORS = frozenset({"kraken", "cthulhu"})

# `supports_radius` stands in for "the power has a brush delegate". Every such
# power also has a plain click delegate, which is the normal case in the game.
GOD_POWERS: list[dict[str, Any]] = [
    {"id": "bless", "tab_id": "nature", "target_type": "tile", "supports_radius": True},
    {"id": "curse", "tab_id": "nature", "target_type": "tile", "supports_radius": True},
    {"id": "rain", "tab_id": "weather", "target_type": "tile", "supports_radius": True},
    {"id": "fire", "tab_id": "disasters", "target_type": "tile", "supports_radius": True},
    {"id": "bomb", "tab_id": "disasters", "target_type": "tile"},
    {"id": "meteorite", "tab_id": "disasters", "target_type": "tile"},
    {"id": "tsar_bomba", "tab_id": "disasters", "target_type": "tile"},
    {"id": "grey_goo", "tab_id": "disasters", "target_type": "tile"},
    {"id": "madness", "tab_id": "nature", "target_type": "global", "is_toggle": True},
    {"id": "finger", "tab_id": "nature", "target_type": "mouse"},
]

TIME_SCALES: list[dict[str, Any]] = [
    {"id": "slow_mo", "multiplier": 0.25},
    {"id": "x1", "multiplier": 1.0},
    {"id": "x2", "multiplier": 2.0},
    {"id": "x3", "multiplier": 3.0},
    {"id": "x4", "multiplier": 4.0},
    {"id": "x5", "multiplier": 5.0},
    {"id": "x10", "multiplier": 10.0},
    {"id": "x15", "multiplier": 15.0},
    {"id": "x20", "multiplier": 20.0},
    {"id": "x40", "multiplier": 40.0},
]

# World law ids named in GAME_API.md section 6.
WORLD_LAWS: list[str] = [
    "world_law_diplomacy",
    "world_law_rebellions",
    "world_law_old_age",
    "world_law_hunger",
    "world_law_kingdom_expansion",
    "world_law_disasters_nature",
    "world_law_civ_army",
]

# Age ids from GAME_API.md section 6.
AGES: list[str] = [
    "age_hope",
    "age_sun",
    "age_dark",
    "age_tears",
    "age_moon",
    "age_chaos",
    "age_wonders",
    "age_ice",
    "age_ash",
    "age_despair",
    "age_unknown",
]

# What a save captures: the world itself. `tick` and `power_log` stay out because
# they are bridge-side observation state, not world state: `tick` must keep
# rising across polls and `power_log` is an append-only history that tests read.
# `event_ring` and `next_seq` stay out for the same reason: CONTRACTS.md 2.2 says
# `seq` keeps rising across world loads. `ext` stays out whole; `snapshot` adds
# back only the keys listed in `saved_ext_keys`.
SNAPSHOT_FIELDS: tuple[str, ...] = (
    "width",
    "height",
    "seed",
    "year",
    "game_time",
    "paused",
    "speed_id",
    "kingdoms",
    "cities",
    "actors",
    "wars",
    "alliances",
    "laws",
    "ages",
    "age_id",
    "next_age_id",
    "age_seconds_to_next",
    "age_paused",
    "terrain",
    "scripted_events",
    "population_lifetime",
    "kingdoms_ever_created",
    "cities_ever_created",
    "window_active",
    "current_window",
    "world_loaded",
    "next_actor_id",
)


def year_for_game_time(game_time: float) -> int:
    """Year formula from GAME_API.md section 4: 60 game seconds per year, year 1 first."""
    return int(game_time / SECONDS_PER_YEAR) + 1


@dataclass
class Kingdom:
    """One kingdom on the map."""

    id: int
    name: str
    race: str = "human"
    color_hex: str = "#ffffff"
    king_actor_id: int | None = None
    capital_city_id: int | None = None
    wild: bool = False
    created_year: int = 1
    alive: bool = True


@dataclass
class City:
    """One city on the map."""

    id: int
    name: str
    kingdom_id: int
    x: int
    y: int
    leader_actor_id: int | None = None
    buildings: int = 1
    created_year: int = 1
    alive: bool = True


@dataclass
class Actor:
    """One unit on the map."""

    id: int
    name: str
    race: str
    x: int
    y: int
    kingdom_id: int | None = None
    city_id: int | None = None
    age: int = 1
    level: int = 1
    health: int = 100
    max_health: int = 100
    kills: int = 0
    alive: bool = True
    is_king: bool = False
    is_favorite: bool = False
    traits: list[str] = field(default_factory=list)


@dataclass
class War:
    """One war. `attacker_ids` and `defender_ids` hold kingdom ids."""

    id: int
    name: str
    type_id: str = "normal"
    attacker_ids: list[int] = field(default_factory=list)
    defender_ids: list[int] = field(default_factory=list)
    started_year: int = 1
    alive: bool = True


@dataclass
class Alliance:
    """One alliance between kingdoms."""

    id: int
    name: str
    kingdom_ids: list[int] = field(default_factory=list)
    created_year: int = 1
    alive: bool = True


@dataclass
class Law:
    """One world law and its switch."""

    id: str
    enabled: bool = True


def _default_catalog(catalog: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A deep copy of a module-level catalog, so patching one world cannot leak."""
    return copy.deepcopy(catalog)


@dataclass
class FakeWorld:
    """Everything the fake bridge commands read and write.

    `saves` maps a save name to a deep copy of the world state (see `save`), and
    `save_bytes` holds the size of each save file. `power_log` records one entry
    per accepted `invoke_power`, `spawn` and `paint_tile` call. `ext` is free
    space for handler modules.

    `event_ring` is the Chronicle buffer: `add_event` appends with `next_seq`,
    which keeps rising across loads, and the ring keeps the newest
    `EVENT_RING_CAPACITY` lines. `world_replaced` appends the synthetic
    `aigod_world_loaded` event: once per load and generate, at apply time when
    the load is instant and at schedule time, before the world is playable,
    when `load_latency_calls` holds it back.

    A handler that keeps state modelling *saved world data* (a marker placed in
    the world, a law a player switched) adds its `ext` key to `saved_ext_keys`.
    Saves then carry that entry and a load puts it back; when a snapshot lacks
    the key (an older save), the load drops the live value instead of keeping
    newer state as ghosts, and so does a generate. A handler whose state is
    bridge-side (a cursor, a cache, an append-only log) leaves the key out,
    and it survives a load untouched, the same way `tick` and `power_log` do.
    """

    width: int = 96
    height: int = 96
    seed: int = 1
    year: int = 1
    game_time: float = 0.0
    paused: bool = False
    speed_id: str | None = "x1"

    kingdoms: list[Kingdom] = field(default_factory=list)
    cities: list[City] = field(default_factory=list)
    actors: list[Actor] = field(default_factory=list)
    wars: list[War] = field(default_factory=list)
    alliances: list[Alliance] = field(default_factory=list)
    laws: list[Law] = field(default_factory=list)
    ages: list[str] = field(default_factory=list)
    age_id: str = "age_hope"
    next_age_id: str = "age_sun"
    age_seconds_to_next: float = 30.0
    age_paused: bool = False

    event_ring: list[RawEvent] = field(default_factory=list)
    power_log: list[dict[str, Any]] = field(default_factory=list)
    saves: dict[str, Any] = field(default_factory=dict)
    # Byte size of each fake save file, as `save_world` would have written it.
    save_bytes: dict[str, int] = field(default_factory=dict)
    ext: dict[str, Any] = field(default_factory=dict)
    # `ext` keys whose value models saved world data. Saves carry them, loads
    # put them back; every other key is bridge-side and survives a load.
    saved_ext_keys: set[str] = field(default_factory=set)

    # Per-world asset catalogs. Deep copies of the module defaults above, so a
    # test can add an asset to one world without touching another.
    god_powers: list[dict[str, Any]] = field(default_factory=lambda: _default_catalog(GOD_POWERS))
    actor_assets: list[dict[str, Any]] = field(
        default_factory=lambda: _default_catalog(ACTOR_ASSETS)
    )
    tile_types: list[dict[str, Any]] = field(default_factory=lambda: _default_catalog(TILE_TYPES))
    time_scales: list[dict[str, Any]] = field(default_factory=lambda: _default_catalog(TIME_SCALES))

    tick: int = 0
    population_lifetime: int = 0
    kingdoms_ever_created: int = 0
    cities_ever_created: int = 0
    window_active: bool = False
    current_window: str | None = None
    loading: bool = False
    # False stands for the main menu: no playable world at all.
    world_loaded: bool = True

    # Sequence number for the next chronicle line. Bridge-side state: it keeps
    # rising across saves and loads (CONTRACTS.md 2.2).
    next_seq: int = 1

    # The latency knob: how many bridge commands the next scheduled load or
    # generate takes to finish. 0 keeps loads instantaneous. The value stays
    # put; the countdown of the load in flight is `_pending_reads`, which every
    # new load resets to this number. See `settle_pending_load`.
    load_latency_calls: int = 0
    _pending_apply: Callable[[], None] | None = field(
        default=None, init=False, repr=False, compare=False
    )
    # Commands left before the pending load applies, and how many loads have
    # been scheduled with latency so far (the settle hook's marker).
    _pending_reads: int = field(default=0, init=False, repr=False, compare=False)
    _pending_serial: int = field(default=0, init=False, repr=False, compare=False)

    next_actor_id: int = 1
    terrain: dict[tuple[int, int], dict[str, str]] = field(default_factory=dict)
    scripted_events: list[tuple[int, str, dict[str, Any]]] = field(default_factory=list)

    # State the upstream commands read.

    @property
    def is_playable(self) -> bool:
        """False on the main menu and while a world load or generation runs."""
        return self.world_loaded and not self.loading

    @property
    def map_width(self) -> int:
        """Width the commands report. 0 while no world is playable, as upstream does."""
        return self.width if self.is_playable else 0

    @property
    def map_height(self) -> int:
        """Height the commands report. 0 while no world is playable, as upstream does."""
        return self.height if self.is_playable else 0

    @property
    def first_retained_seq(self) -> int | None:
        """Seq of the oldest event still in the ring, or None when it is empty."""
        return self.event_ring[0].seq if self.event_ring else None

    @property
    def population_alive(self) -> int:
        """Living actors."""
        return sum(1 for actor in self.actors if actor.alive)

    @property
    def kingdoms_alive(self) -> int:
        """Living kingdoms."""
        return sum(1 for kingdom in self.kingdoms if kingdom.alive)

    @property
    def cities_alive(self) -> int:
        """Living cities."""
        return sum(1 for city in self.cities if city.alive)

    # Lookups.

    def kingdom(self, kingdom_id: int) -> Kingdom | None:
        """Kingdom by id, or None."""
        return next((kingdom for kingdom in self.kingdoms if kingdom.id == kingdom_id), None)

    def city(self, city_id: int) -> City | None:
        """City by id, or None."""
        return next((city for city in self.cities if city.id == city_id), None)

    def actor(self, actor_id: int) -> Actor | None:
        """Actor by id, or None."""
        return next((actor for actor in self.actors if actor.id == actor_id), None)

    def kingdom_cities(self, kingdom_id: int) -> list[City]:
        """Living cities of one kingdom, oldest id first."""
        return [city for city in self.cities if city.kingdom_id == kingdom_id and city.alive]

    def kingdom_actors(self, kingdom_id: int) -> list[Actor]:
        """Living actors of one kingdom."""
        return [actor for actor in self.actors if actor.kingdom_id == kingdom_id and actor.alive]

    def actors_at(self, x: int, y: int) -> list[Actor]:
        """Living actors standing on one tile."""
        return [actor for actor in self.actors if actor.alive and actor.x == x and actor.y == y]

    # Time, events and counters.

    def touch(self) -> None:
        """Mark that something changed, so callers polling `tick` see progress."""
        self.tick += 1

    def advance(self, years: int) -> None:
        """Move the clock forward and fire scripted events that fall due."""
        if years < 0:
            raise ValueError("years must be >= 0")
        for _ in range(years):
            self.game_time += SECONDS_PER_YEAR
            self.year = year_for_game_time(self.game_time)
            self.touch()
            self._fire_scripted_events()

    def add_event(self, asset_id: str, **fields: Any) -> RawEvent:
        """Append one chronicle line with the next sequence number.

        The ring keeps the newest `EVENT_RING_CAPACITY` lines; older ones fall off
        the front, and `first_retained_seq` says where the buffer now starts.
        """
        fields.setdefault("game_time", self.game_time)
        fields.setdefault("year", self.year)
        event = RawEvent(seq=self.next_seq, asset_id=asset_id, **fields)
        self.next_seq += 1
        self.event_ring.append(event)
        overflow = len(self.event_ring) - EVENT_RING_CAPACITY
        if overflow > 0:
            del self.event_ring[:overflow]
        return event

    def world_replaced(self) -> RawEvent:
        """Append the synthetic `aigod_world_loaded` event for a new world.

        One event per load and per generate. With `load_latency_calls > 0` it
        is emitted when the load is scheduled, before the world is playable,
        as the real game can too (CONTRACTS.md 2.2: the event can arrive a few
        frames early; consumers wait until `aigod_ping` says `world_loaded` or
        they retry `GAME_REJECTED`). With latency 0 it is emitted when the
        load applies, with the post-restore year and game time.
        """
        return self.add_event(WORLD_LOADED_ASSET_ID)

    def _fire_scripted_events(self) -> None:
        due = [entry for entry in self.scripted_events if entry[0] <= self.year]
        for entry in due:
            self.scripted_events.remove(entry)
            self.add_event(entry[1], **entry[2])

    # Tiles.

    def tile_at(self, x: int, y: int) -> dict[str, Any]:
        """Ground id, top id and height at one cell, with painted cells applied."""
        tile_id, top_id = self._base_tile(x, y)
        painted = self.terrain.get((x, y))
        if painted:
            tile_id = painted.get("tile_id", tile_id)
            top_id = painted.get("top_id", top_id)
        return {"tile_id": tile_id, "top_id": top_id, "height": self._height_at(x, y)}

    def paint_tile(
        self, x: int, y: int, *, tile_id: str | None = None, top_id: str | None = None
    ) -> None:
        """Replace the ground tile, the top tile, or both at one cell."""
        entry = self.terrain.setdefault((x, y), {})
        if tile_id is not None:
            entry["tile_id"] = tile_id
        if top_id is not None:
            entry["top_id"] = top_id

    def is_water(self, x: int, y: int) -> bool:
        """True when the ground at (x, y) is water."""
        return self.tile_at(x, y)["tile_id"] in WATER_TILES

    def _base_tile(self, x: int, y: int) -> tuple[str, str | None]:
        edge = 3
        beach = 6
        if x < edge or y < edge or x >= self.width - edge or y >= self.height - edge:
            return "deep_ocean", None
        if x < beach or y < beach or x >= self.width - beach or y >= self.height - beach:
            return "sand", None
        if (x * 7 + y * 11 + self.seed) % 23 == 0:
            return "soil_high", "top_forest"
        return "soil_high", None

    def _height_at(self, x: int, y: int) -> int:
        return 10 + (x * 7 + y * 13 + self.seed) % 5

    # Actors added by spawn.

    def add_actor(
        self,
        species_id: str,
        x: int,
        y: int,
        *,
        kingdom_id: int | None = None,
        city_id: int | None = None,
        name: str | None = None,
        adult: bool = False,
    ) -> Actor:
        """Create one actor with the next id and append it to the world."""
        actor = Actor(
            id=self.next_actor_id,
            name=name or f"{species_id} {self.next_actor_id}",
            race=species_id,
            x=x,
            y=y,
            kingdom_id=kingdom_id,
            city_id=city_id,
            age=18 if adult else 1,
        )
        self.next_actor_id += 1
        self.actors.append(actor)
        self.population_lifetime += 1
        return actor

    # Saves, loads and world generation.

    def snapshot(self) -> dict[str, Any]:
        """Deep copy of the saved world state (see `SNAPSHOT_FIELDS`)."""
        state = {name: copy.deepcopy(getattr(self, name)) for name in SNAPSHOT_FIELDS}
        state["ext"] = {
            key: copy.deepcopy(value)
            for key, value in self.ext.items()
            if key in self.saved_ext_keys
        }
        return state

    def restore(self, state: Mapping[str, Any]) -> None:
        """Replace this world's state with a snapshot taken earlier."""
        for name in SNAPSHOT_FIELDS:
            setattr(self, name, copy.deepcopy(state[name]))
        # `ext` keys the snapshot carries come back from it. Every other key is
        # bridge-side and stays as it is, EXCEPT keys in `saved_ext_keys` the
        # snapshot lacks: those model saved world data (a marker placed in the
        # world, a law a player switched), and loading an older save must not
        # keep that newer live state as ghosts in the restored world, so they
        # are popped.
        restored = {key: copy.deepcopy(value) for key, value in state.get("ext", {}).items()}
        for key in self.saved_ext_keys:
            if key not in restored:
                self.ext.pop(key, None)
        self.ext.update(restored)

    def save(self, name: str) -> None:
        """Store a snapshot under a save name, with the byte size of its file."""
        state = self.snapshot()
        self.saves[name] = state
        self.save_bytes[name] = len(render_save(state))

    def load(self, name: str) -> None:
        """Restore the snapshot stored under a save name and announce the new world."""
        state = self.saves[name]
        self._schedule(lambda: self._install(state))

    def generate(self, *, width: int | None = None, height: int | None = None) -> None:
        """Wipe the world and rebuild an empty map, deterministically from the seed."""
        self._schedule(lambda: self._rebuild(width, height))

    def settle_pending_load(self) -> None:
        """Count one bridge command against a load in flight; finish it at zero.

        The upstream-documented polling reads call this at the end of their
        handler, after they have read the state: `get_world_state` and
        `get_ui_state` ("Poll get_world_state until tick advances", "Poll
        get_ui_state until world_loading is false") and `aigod_ping`
        (CONTRACTS.md 2.2: consumers wait until it says `world_loaded = true`).
        A read therefore reports what it saw and only then moves the load
        forward: with `load_latency_calls = 1` the one read sees the loading
        world and the next one sees the new world.

        Every other command settles through `settle_after_command`, which the
        bridge calls after each handler. With nothing pending this is a no-op.
        """
        if self._pending_apply is None:
            return
        if self._pending_reads > 1:
            self._pending_reads -= 1
            return
        apply = self._pending_apply
        self._pending_apply = None
        self._pending_reads = 0
        apply()

    def is_pending_load(self) -> bool:
        """True when a scheduled load or generate has not finished yet."""
        return self._pending_apply is not None

    def pending_load_progress(self) -> tuple[int, int]:
        """Marker for the bridge's settle hook: (loads scheduled, commands left).

        `handle_cmd` records this before it calls a handler and hands it to
        `settle_after_command` after; comparing the two says whether the
        command scheduled the pending load or already settled it.
        """
        return self._pending_serial, self._pending_reads

    def settle_after_command(self, before: tuple[int, int]) -> None:
        """The bridge's settle hook: one answered command steps a pending load.

        The real load takes wall-clock time, so every command a hub sends while
        it waits moves the load forward, whatever the command is. This skips
        the step only when the very command scheduled the load (a `load_world`
        must not eat its own latency) or its handler already settled it
        (`get_world_state`, `get_ui_state`, `aigod_ping`). A rejected command
        still settles: retrying `GAME_REJECTED` in a loop is a documented wait
        pattern (CONTRACTS.md 2.2) and must make progress.
        """
        if self._pending_apply is None or before != (self._pending_serial, self._pending_reads):
            return
        self.settle_pending_load()

    def _schedule(self, apply: Callable[[], None]) -> None:
        """Run `apply` now, or hold it until the load latency has run out.

        With `load_latency_calls > 0` the load is pending: `loading` turns
        true, the countdown resets to the knob, and `aigod_world_loaded` is
        emitted right away, before the world is playable (CONTRACTS.md 2.2).
        Applying later adds no second event. With latency 0 the load applies
        now and the event is emitted with the post-apply clock.

        Overlapping loads: scheduling a new load or generate while one is
        pending replaces it. The old world never arrives, and the latency
        counter resets to `load_latency_calls`, so the new load takes the full
        configured latency, not whatever the replaced one had left.
        """
        if self.load_latency_calls <= 0:
            apply()
            self.world_replaced()
            return
        self._pending_apply = apply
        self._pending_reads = self.load_latency_calls
        self._pending_serial += 1
        self.loading = True
        self.touch()
        self.world_replaced()

    def _install(self, state: Mapping[str, Any]) -> None:
        self.restore(state)
        self.loading = False
        self.world_loaded = True
        self.touch()

    def _rebuild(self, width: int | None, height: int | None) -> None:
        """Empty map at the requested size. Deterministic: terrain derives from the seed."""
        if width is not None:
            self.width = width
        if height is not None:
            self.height = height
        self.year = 1
        self.game_time = 0.0
        self.paused = False
        self.speed_id = "x1"
        self.kingdoms = []
        self.cities = []
        self.actors = []
        self.wars = []
        self.alliances = []
        self.terrain = {}
        self.scripted_events = []
        self.population_lifetime = 0
        self.kingdoms_ever_created = 0
        self.cities_ever_created = 0
        self.next_actor_id = 1
        self.ages = list(AGES)
        self.age_id = "age_hope"
        self.next_age_id = AGES[1]
        self.age_seconds_to_next = 30.0
        self.age_paused = False
        self.window_active = False
        self.current_window = None
        self.loading = False
        self.world_loaded = True
        # A generated world is empty, so no handler's saved-world state may
        # survive it; bridge-side keys do (the same rule `restore` applies).
        for key in self.saved_ext_keys:
            self.ext.pop(key, None)
        self.touch()


def find_asset(catalog: list[dict[str, Any]], asset_id: str) -> dict[str, Any] | None:
    """Return the catalog entry with this id, or None."""
    return next((entry for entry in catalog if entry.get("id") == asset_id), None)


def render_save(state: Mapping[str, Any]) -> str:
    """Render a snapshot as the fake's save file text.

    A real save is a zipped map; the fake's is canonical JSON, so the same
    snapshot is always the same number of bytes and `load_world` can report a
    `bytes` value that matches the save that wrote it. Handler state is not
    always plain JSON (a set, bytes, a datetime), so anything `json.dumps`
    cannot encode goes through `_json_default` instead of crashing the save.
    """
    import json

    return json.dumps(
        _jsonable(state), sort_keys=True, separators=(",", ":"), default=_json_default
    )


def _json_default(value: Any) -> Any:
    """`json.dumps` fallback for handler state that is not plain JSON.

    Sets and frozensets become sorted lists, bytes become hex, a datetime
    becomes its isoformat, and anything else falls back to `repr` so a save
    never crashes on exotic handler state.
    """
    if isinstance(value, set | frozenset):
        return sorted(value)
    if isinstance(value, bytes | bytearray):
        return value.hex()
    if isinstance(value, datetime):
        return value.isoformat()
    return repr(value)


def _jsonable(value: Any) -> Any:
    """Snapshots hold dataclasses; the save file holds JSON."""
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_jsonable(item) for item in value]
    if hasattr(value, "__dict__"):
        return {key: _jsonable(item) for key, item in vars(value).items()}
    return value
