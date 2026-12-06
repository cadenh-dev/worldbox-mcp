# Contracts

This is the single source of truth for shared shapes. f02 implements §3–§6 and §8 as pydantic models in `hub/src/aigod/contracts/`. C# commands follow §2. If you need a field that is not here, stop and ask.

## 1. Conventions

- JSON keys: `snake_case`. Enums: lowercase strings.
- Optional fields are omitted or `null`; never empty strings as "no value". Readers accept both. `aigod_*` commands always emit every result key, with an explicit `null` for no value.
- Integer arguments accept JSON integers and integral floats (`5.0`); strings and non-integral floats are `BAD_ARGS`. The hub sends integers.
- A missing object is `BAD_ARGS` with the message `"<kind> <id> not found"` (no field prefix).
- Lists that can be long take `limit` (default 50, max 500) and `offset` (default 0) and return `has_more`. `aigod.contracts.common` has the shared `PageParams` model (`limit` 1..500 default 50, `offset` >= 0 default 0). Command and tool argument bounds (for example `name` 1..40) are owned by the WP that defines the command or tool, not by f02.
- Time fields: see DECISIONS D-15. `year` is always present on anything that happens in the game.
- Ids from the game (actor, kingdom, city, war, alliance, plot, book, meta objects) are `long` in C# and `int` in JSON.
- Colors: `"#RRGGBB"`.

## 2. Bridge commands (AiGodBridge)

Transport is upstream's: `POST /cmd {"name": "...", "args": {...}}` on port 8723 with the same bearer. Success: `{"ok": true, "result": {...}, "tick": n}`. Errors use upstream codes (`BAD_ARGS`, `UNKNOWN_ASSET`, `OUT_OF_BOUNDS`, `GAME_REJECTED`, `GAME_CRASH`, `MAIN_THREAD_TIMEOUT`). Add `NOT_FOUND`-style cases as `BAD_ARGS` with message `"<kind> <id> not found"`.

Every command name starts with `aigod_`. Every command needs a loaded world unless marked *(no world)*; without one it returns `GAME_REJECTED` with message `"no world loaded"`.

### 2.1 Meta (f04)
| Command | Args | Result |
|---|---|---|
| `aigod_ping` *(no world)* | – | `{plugin_version, game_version, world_loaded, year?}` |
| `aigod_world_time` | – | `{year, game_time, age_id, paused, speed_id}` |

- `speed_id` is a string, or `null` when the game does not expose the current speed.
- `paused` is the explicit pause flag (`Config.paused`) that upstream `pause`/`resume` and the hub's time tools set. A pause caused only by an open window does not count. Time arbitration (h07) reads this field.
- `aigod_world_time` rejects with `GAME_REJECTED` ("no world loaded") whenever no world is playable, including the main menu and a world whose `era_manager` is not ready. It never fails with `GAME_CRASH` for a missing world.

### 2.2 Chronicle (g01)
| Command | Args | Result |
|---|---|---|
| `aigod_events_since` *(no world)* | `cursor:int=0`, `limit:int=200 (1..1000)`, `types?:[str]` | `{events:[RawEvent], next_cursor:int, dropped:int}` |

`RawEvent = {seq:int, asset_id:str, game_time:float, year:int, special1?, special2?, special3?, unit_id?, kingdom_id?, x?, y?}`.
`seq` starts at 1 and increases by 1 for every captured message, also across world loads. The buffer holds the last 5000 messages. `dropped` = messages older than the buffer that the caller missed. A new world load adds a synthetic event with `asset_id = "aigod_world_loaded"`.
- `seq` resets only when the game restarts. The hub persists its cursor in `episode.json` (`state.chronicle_cursor`, h08) so a hub restart does not replay events. After the bridge was unavailable (a possible game restart) the hub calls `aigod_events_since(cursor = 0, limit = 1000)`; if every seq it sees is below the persisted cursor, the game restarted: the hub adopts the new stream from 0 and publishes nothing twice. A cursor above the newest seq returns no events and `next_cursor = cursor`.
- `aigod_world_loaded` (one per generate and per load) can arrive a few frames before the world is playable. Consumers wait until `aigod_ping` says `world_loaded = true` (or retry `GAME_REJECTED`) before acting on it.
- `types: []` matches nothing. To get every type, omit `types`.

### 2.3 Actors (g02, g03, g04)
| Command | Args | Result |
|---|---|---|
| `aigod_actor_get` | `actor_id` | `ActorDetail` |
| `aigod_actor_set` | `actor_id`, `name?:str (1..40 characters after trimming; no control characters)`, `favorite?:bool` | `ActorDetail` |
| `aigod_actor_traits` | `actor_id`, `add:[str]=[]`, `remove:[str]=[]` | `{traits:[str], added:[str], removed:[str], rejected:[{id, reason}]}` |
| `aigod_traits_list` *(no world)* | `kind: actor\|culture\|religion\|kingdom\|clan\|language\|subspecies` | `{traits:[{id, group, name}]}` |
| `aigod_items_list` *(no world)* | – | `{items:[{id, slot, name}]}` |
| `aigod_actor_equip` (g03) | `actor_id`, `item_id`, `material?:str` | `{equipment:[{slot, item_id, name}]}` |
| `aigod_actor_unequip` (g03) | `actor_id`, `slot` | same |
| `aigod_actor_order` (g04) | `actor_id`, `action: go_to\|attack\|stop`, `x?`, `y?`, `target_actor_id?` | `{accepted:bool, reason?}` |

`ActorDetail = {id, name, species_id, alive, x, y, age, level, health, max_health, kills, kingdom_id?, city_id?, clan_id?, family_id?, culture_id?, religion_id?, language_id?, parent_ids:[int], is_king, is_city_leader, is_favorite, traits:[str], equipment:[{slot, item_id, name}]}`.

- `kingdom_id` is null for an actor in a wild kingdom (animals; `Kingdom.wild`).
- `aigod_actor_set` with `name` renames the way the game's unit window does: it sets `custom_name` and refreshes the cached copies of the name (rulers, founders, authors). The hub trims names before sending.
- `rejected` lists every refused add, in request order, including adds the game would refuse before trying (already present, mind traits on a strong-minded actor). Removing a trait the actor lacks is a silent no-op.
- A repeated id in `add` or `remove` counts once (its first occurrence); the repeat is not reported in `rejected`.
- After any accepted trait change the actor is stunned for about 5 s and its stats refresh, exactly as after an edit in the game's trait editor (`makeStunnedFromUI`). Callers chaining edits see the unit frozen briefly.
- A dead actor is "actor N not found" (`BAD_ARGS`) for every §2.3 command, even before the game disposes it.
- `aigod_traits_list` returns group ids (`mind`, `physique`, ...), not group names.
- `aigod_items_list` lists only items the game's equipment editor offers (`show_in_meta_editor`); g03 equip accepts the same set.
- `aigod_actor_order` (g04) is strict: `go_to` needs `x` and `y` and nothing else; `attack` needs `target_actor_id` and nothing else; `stop` takes no extra args; an actor cannot attack itself. Each is `BAD_ARGS`. `accepted` is true for `go_to` only when the pathfinder starts the walk; `reason` is then null, and on a refusal it says why. A refused `go_to` has already cancelled the unit's task, like the game's own move order. The game's AI may replace any order a few seconds later; callers re-issue (r06).

### 2.4 World laws and ages (g05)
| Command | Args | Result |
|---|---|---|
| `aigod_laws_list` | – | `{laws:[{id, enabled}]}` |
| `aigod_law_set` | `law_id`, `enabled:bool` | `{id, enabled}` |
| `aigod_age_get` | – | `{current_id, next_id, seconds_to_next, paused}` |
| `aigod_age_set` | `age_id`, `when: now\|next` | `{current_id, next_id}` |

- `world_law_cursed_world` is premium-only and permanent: `aigod_law_set` turns it on only with premium (`GAME_REJECTED` otherwise) and never turns it off (`GAME_REJECTED "... can never be turned off"`, where the game's window silently does nothing). `when` is required.

### 2.5 Diplomacy (g06)
| Command | Args | Result |
|---|---|---|
| `aigod_wars_list` | `limit`, `offset` | `{wars:[{id, name, type_id, attackers:[int], defenders:[int], started_year}], has_more}` |
| `aigod_war_start` | `attacker_kingdom_id`, `defender_kingdom_id`, `type_id="normal"` (`normal\|inspire\|rebellion\|whisper_of_war`) | `{war_id}` |
| `aigod_war_end` | `war_id`, `winner: attackers\|defenders\|nobody` | `{ended:true}` |
| `aigod_alliances_list` | – | `{alliances:[{id, name, kingdom_ids:[int]}]}` |
| `aigod_alliance_create` | `kingdom_ids:[int,int]` | `{alliance_id}` |
| `aigod_alliance_join` | `alliance_id`, `kingdom_id` | `{kingdom_ids}` |
| `aigod_alliance_dissolve` | `alliance_id` | `{dissolved:true}` |
| `aigod_city_rebel` | `city_id` | `{plot_id:int, new_kingdom_id?}` |

- Total-war types (`spite` in 0.51.2) take no defender, so `aigod_war_start` rejects them: `GAME_REJECTED` "war type '<id>' is a total war and takes no defender". Any other unknown id is `UNKNOWN_ASSET`.
- `aigod_alliance_join` respects the game's opinion check (no force). A refusal is `GAME_REJECTED` with the reason, for example "kingdom N does not like the alliance's members". Joining makes the kingdom leave its wars with members, as in the game.
- `aigod_city_rebel` starts the game's rebellion plot. It is `GAME_REJECTED` with a specific message when the plot cannot be forced (the leader is the king, the city is the capital, the kingdom has one city), when a world law forbids rebellions, or when the leader already has a plot. `plot_id` is the started plot (follow it with §2.6 and the chronicle). The new kingdom appears later, so `new_kingdom_id` is normally null.

### 2.6 Plots (g07)
| Command | Args | Result |
|---|---|---|
| `aigod_plot_types_list` *(no world)* | – | `{plot_types:[{id, group}]}` |
| `aigod_plots_list` | `limit`, `offset` | `{plots:[{id, type_id, author_actor_id?, state, progress}], has_more}` |
| `aigod_plot_start` | `author_actor_id`, `type_id` | `{plot_id}` |
| `aigod_plot_cancel` | `plot_id` | `{cancelled:true}` |

- `aigod_plots_list` lists what the game's plot manager holds (in practice the active plots; a finished plot can appear for a moment). `state` is `active|finished|cancelled|unknown`. `progress` is a 0..1 share (`getProgress()/getProgressMax()`). `author_actor_id` is the founder id the game keeps (also after the author dies), null when unknown.
- `aigod_plot_start` starts a plot only where the game's plots editor would: `GAME_REJECTED` when the author is dead, already has a plot ("actor N already has a plot"; it is not cancelled), the plot type is not for the author's role, the type's force check refuses, a world law forbids it, or the game finds no target (a per-type reason such as "no kingdom to declare war on"). An unknown or template type is `UNKNOWN_ASSET` with `did_you_mean`. `aigod_plot_cancel` on a plot that is not active is `GAME_REJECTED`.

### 2.7 Meta objects and families (g08)
`MetaType = religion | culture | language | clan | family | subspecies | alliance | army | kingdom | city`.

| Command | Args | Result |
|---|---|---|
| `aigod_meta_list` | `type`, `limit`, `offset` | `{items:[MetaSummary], has_more}` |
| `aigod_meta_get` | `type`, `id` | `MetaSummary & {traits:[str], extra:{...}}` |
| `aigod_family_tree` | `actor_id`, `up:int=3 (0..6)`, `down:int=2 (0..4)` | `{nodes:[{actor_id, name, alive, is_king, kingdom_id?}], edges:[{parent_id, child_id}]}` |

`MetaSummary = {type, id, name, population, created_year, color_hex?}`.

### 2.8 Books (g09)
| Command | Args | Result |
|---|---|---|
| `aigod_books_list` | `limit`, `offset` | `{books:[{id, name, type_id, author_name, language_name?, religion_name?, times_read}], has_more}` |
| `aigod_book_create` | `author_actor_id` | `{book_id, name}` |
| `aigod_book_set` | `book_id`, `name` | `{book_id, name}` |

Book **text** is not stored in the game. The hub stores it (l01).

- The game picks the book type and title on create; `aigod_book_create` returns them. `aigod_book_create` is `GAME_REJECTED` with a reason when the author is not civilized ("actor N is not civilized"), has no language or culture, the city has no free book slot ("city N has no free book slot"), or no book type is available for the author (most types need the kingdom's king to have a clan). A new book appears on the author's language and culture shelves at once; the city shelf refreshes later (game behavior). `aigod_book_set` names follow the §2.3 rule (1..40 characters after trimming, no control characters).

### 2.9 Camera (g10)
| Command | Args | Result |
|---|---|---|
| `aigod_camera_get` | – | `{x, y, zoom, follow_actor_id?, moving}` |
| `aigod_camera_move` | `x`, `y`, `zoom?`, `duration_s:float=2.0 (0..30)`, `ease: linear\|in_out\|out = in_out` | `{started:true, eta_s}` |
| `aigod_camera_follow` | `actor_id`, `zoom?` | `{following:true}` |
| `aigod_camera_stop` | – | `{stopped:true}` |
| `aigod_camera_shake` | `strength:float (0..1)`, `duration_s (0..5)` | `{started:true}` |
| `aigod_camera_fit_world` | `duration_s=1.0` | `{started:true}` |

A new `move` cancels a running move or follow.

- Coordinates are tile coordinates (integer = tile center; `aigod_camera_get` returns the same space, so its result can be passed back). A point outside the map (`x` or `y` outside -0.5 .. size-0.5) is `OUT_OF_BOUNDS`.

### 2.10 UI (g11)
| Command | Args | Result |
|---|---|---|
| `aigod_ui_get` | – | `{main_hidden, layers:{<layer_id>: bool}}` |
| `aigod_ui_set` | `main_hidden?:bool`, `layers?:{<layer_id>: bool}` | same as get |

`layer_id` values (from the g11 research on 0.51.2): `kingdoms`, `cities`, `clans`, `religions`, `cultures`, `subspecies`, `families`, `languages`, `alliances`, `armies`. The game allows at most one map layer at a time (turning one on turns the others off, as the in-game buttons do). `aigod_ui_set` with two or more layers set to `true` is rejected with `BAD_ARGS` before anything changes; `false` values are applied in any combination. Turning a layer on keeps that layer's display mode preference (borders, units, ...); `aigod_ui_get` reports every layer id. g11 records the game setting behind each id in GAME_API.md §11.

- `main_hidden = true` is the clean plate for video: the bottom power bar (`Config.ui_main_hidden`), the game's unhide button and the layer toast are hidden while it is set. Tooltips, nameplates, map names and open windows are not covered.
- Esc, the game's unhide button and camera follow (`MoveCamera.focusOnAndFollow`) clear the game flag. Commands that start a follow (g10, p12) re-apply `main_hidden` afterwards when it was set; `aigod_ui_get` reports the current game state.
- Layer state is a player preference: the game saves it in the player config, so it survives a game restart. Callers restore what they changed.

### 2.11 Markers (g12)
| Command | Args | Result |
|---|---|---|
| `aigod_marker_show` | `kind: sigil\|label\|bubble`, `x?`, `y?`, `actor_id?`, `text?:str (≤120)`, `color_hex`, `duration_s:float=4 (0.5..60)`, `god_id?` | `{marker_id}` |
| `aigod_marker_clear` | `marker_id?` (missing = clear all) | `{cleared:int}` |

- `x` and `y` are tile integers (off the map: `OUT_OF_BOUNDS`). Clearing a `marker_id` that expired or never existed returns `{cleared: 0}` (idempotent, not an error). `duration_s` includes the fade in and out. Markers are cleared when a world loads.

Rules: `label` and `bubble` need `text`. A marker needs either `actor_id` (follows the actor) or `x`+`y`. At most 64 markers at once; the oldest is removed first.

### 2.12 Map grid (g13)
| Command | Args | Result |
|---|---|---|
| `aigod_map_grid` | `cell:int=8 (2..32)`, `layer: terrain\|kingdom\|biome` | `{width, height, cell, rows:[str], legend:{<char>: <id>}}` |

Legend values are strings: asset ids for `terrain` and `biome`, decimal kingdom ids for `kingdom` (`{"a": "12"}`). One character per cell. Majority value wins inside a cell. At most 62 legend entries (`0-9a-zA-Z`); rarer values map to `?`.
- `width` and `height` are the map size in tiles. `rows` has `ceil(height/cell)` strings of `ceil(width/cell)` characters. Row 0 is the highest y band (row r starts at y = (R-1-r)·cell); column c covers x = c·cell … c·cell+cell-1. Edge cells may be smaller.
- `~` is water (ocean tiles) on every layer; `.` is "no value": unclaimed land on `kingdom`, no biome on `biome`. Neither appears in `legend`.
- On `kingdom`, only living civilized kingdoms count; tiles of wild or neutral kingdoms (ids 0 or below) are `.`.
- Maps up to a fixed tile count (a named constant, first value 512×512, tuned from the g13 live timing) are scanned in full; larger maps sample each cell (corners and center). The choice depends only on the map size, so output is deterministic.

### 2.13 Kingdom and city edits (g14)
| Command | Args | Result |
|---|---|---|
| `aigod_kingdom_set` | `kingdom_id`, `name?`, `color_index?:int` | `MetaSummary` |
| `aigod_city_set` | `city_id`, `name?` | `MetaSummary` |

### 2.14 Religion stats (g15)
| Command | Args | Result |
|---|---|---|
| `aigod_religion_stats` | `religion_id?:int`, `limit:int=50 (1..200)`, `offset:int=0 (≥0)` | `{items:[ReligionStats], has_more}` |

`ReligionStats = {religion_id:int, name:str, color_hex?:str, followers:int, cities:int, kingdoms:int, temples:int}`.

- Items represent living religions and are sorted by `religion_id`. All counts are non-negative. `followers` equals `aigod_meta_get`'s `population` for the same religion.
- `cities` and `kingdoms` count living cities and kingdoms with that religion. `temples` counts standing, finished temples in those cities.
- With `religion_id` set, return that one item with `has_more: false` regardless of `limit` and `offset`, or `BAD_ARGS` with `"religion <id> not found"` if the religion is missing or dead.

### 2.15 Faith labels in the game's own windows (x20)
| Command | Args | Result |
|---|---|---|
| `aigod_faith_labels_set` | `kingdoms:{<id>: str} = {}`, `religions:{<id>: str} = {}` | `{kingdoms:int, religions:int}` (entries now stored) |

- A full snapshot: the call replaces everything stored before. `{}` for both maps clears all labels. There is no merge mode and no separate clear command.
- Keys are decimal ids of kingdoms and religions as strings (`"12"`; an int64 `getID()`, > 0). Values are display text only, for example `"Ignis"` or `"Ignis, Mira"`: 1..96 UTF-16 code units after trimming, no control characters, no `<` or `>` (Unity rich text). At most 256 entries per map. The whole call is validated before anything changes: any bad key or value is `BAD_ARGS` and the old labels stay.
- The plugin shows a stored kingdom label as a native stats row with the fixed caption `Patron god` in the kingdom window, and a religion label with the caption `Worshipped by` in the religion window (Harmony postfixes on `KingdomWindow.showStatsRows` and `ReligionWindow.showStatsRows`, GAME_API §11). Captions are not localized. Ids that name no living object are kept and simply never shown. If the matching window is open on its stats tab, it is rebuilt at once (`StatsWindow.updateStatsRows`).
- The plugin clears the store when the world is cleared (`MapBox.clearWorld`: new world, save load, main menu), because ids are reused across worlds; the clear always runs before `aigod_world_loaded` and before any later write. With no world, or while a world loads, the command returns `GAME_REJECTED` (the hub retries on its next check). After a load the hub's own patron and religion state catches up within a few checks, so a label can briefly point at an old-world id or be missing (accepted, like D-19).
- Hub side (x20): one service builds the snapshot from hub state only (no bridge reads): kingdom id → the display names of the enabled `role = "god"` gods whose resolved patron kingdom it is (the value `whoami` reports); religion id → the display names of the gods whose current patron religion (r08, as `religion_status` reports it) it is. Names are joined with `", "` in `god_id` order and cut to 96 code units (ending in `…`). Display name = the `name` in the god's character sheet (c01, `data/gods/<id>/character.json`), else its `god_id` (the same rule as the overlay's god card). It sends the snapshot at start, whenever it changes (checked every 5 s), once more one check (5 s) after every `world_loaded` event (not at once, so patrons and religions have caught up), again after a failed call (next check), and unconditionally every 60 s as a resync (a same-label replace changes nothing in the game). While the religion manager re-resolves (first year, new world, replayed years) a snapshot may briefly lack religions; accepted. `UNKNOWN_COMMAND` (an older plugin) stops the service for the session with one INFO line; other errors log a rate-limited warning and never raise.

## 3. Events

### 3.1 Event (normalized, hub)
```json
{
  "seq": 1532,
  "type": "king_killed",
  "source": "game",
  "year": 142, "game_time": 51234.5,
  "wall_time": "2026-12-03T19:40:00Z", "rec_time": 812.4,
  "x": 120, "y": 80,
  "kingdom_ids": [12], "actor_ids": [5531, 6120],
  "text": "King Bob of Aletalda was killed by Grug",
  "params": {"special1": "Aletalda", "special2": "Bob", "special3": "Grug"},
  "caused_by": "ignis", "attribution": "heuristic",
  "importance": 70
}
```
| Field | Type | Notes |
|---|---|---|
| `seq` | int | Hub sequence, starts at 1 per episode |
| `type` | str | WorldLog `asset_id` for game events, or a hub type from §3.2 |
| `source` | `game\|hub\|rules\|audience\|stats` | |
| `caused_by` | god_id \| `"nature"` \| null | god ids include the synthetic `human` and `audience` (§8.1) |
| `attribution` | `direct\|heuristic\|none` | D-16 |
| `importance` | int 0..100 | From `config/importance.toml`; default 30 |

### 3.2 Hub event types
`episode_started`, `episode_ended`, `world_loaded`, `god_action` (params: tool, args, cost, category?; the event also carries `year`, `game_time` and the target tile `x`, `y` (null for tools without a tile) so h08 can attribute effects; the pipeline (h03) fills them; `year` and `game_time` are 0 when the world time could not be read, and consumers treat 0 as unknown), `god_spoke` (params: text, emotion, cue_id), `mana_changed`, `time_changed`, `age_changed` (params: age_id, previous_age_id?; h08 normalizes the game's age log lines to it), `snapshot_taken`, `prophecy_declared`, `prophecy_resolved`, `trigger_fired` (params: rule_id, god_id, tool, ok, fires, max_fires, state, error_code?, event_seq?; source `rules`, caused_by the owner; r01), `prayer` (params: prayer_id, kingdom_id, need, severity, patron_god_id?; source `rules`; r03), `prayer_answered` (params: prayer_id, god_id, tool, rebate, renown; source `rules`; r03), `bet_placed`, `bet_settled`, `objective_progress` (params: objective_id, god_id, points, achieved, year?, final; source `rules`; r05), `audience_message` (params: platform: `twitch|youtube`, user, user_id?, text, command?, args?; source `audience`, caused_by null, attribution `none`; a01, a02; see "Audience events" below), `audience_vote_result` (params: poll_id, question, winner_index, winner_label, tool, args, counts, total_votes, executed, error_code?; source `audience`; a03; see below), `champion_named` (params: god_id, actor_id, name, title, traits; source `rules`; r06), `champion_fell` (params: god_id, actor_id, name, year, event_seq?; source `rules`; r06), `human_action`, `character_needed` (params: god_ids:[str]; c01 publishes it once per episode start for gods without a character sheet)), `runner_stopped` (params: god_id, reason: `god_budget|episode_budget|auth|config|accounting|error|call_cap|harness`, detail?; source `hub`, caused_by the god; h14 publishes it when a god's runner loop stops for good; transient provider errors do not stop a loop; `error` (x09): 5 unexpected exceptions in a row, `detail` = the exception type name).

- `religion_adopted` (r08): params `god_id, religion_id?, previous_religion_id?, religion_name?, via: auto|tool|config`. Source `hub`, caused_by the god, importance 30. A null religion id means no current religion. Publish on the first resolution in the episode and when the resolved id changes. The last published id per god is kept across world loads and hub restarts of the same episode (`religion.json`, §10), so a reload that resolves the same id publishes nothing (x15).

Audience events (a01-a03; user decisions 2026-12-05):
- `audience_message`: `params.text` is the cleaned chat text, in this order: Unicode control, format and surrogate characters (categories Cc, Cf, Cs) removed first (so a zero-width character cannot hide a URL), then URLs (`http://…`, `https://…`, `www.…`) removed, whitespace collapsed, stripped, then cut to 200 characters. A message that is empty after cleaning is dropped. `params.user` is the platform display name (Twitch: the chatter's display name, else the login), cleaned the same way and cut to 40 characters; `user_id` is the platform's stable id when known. `Event.text` is `"[<platform>] <user>: <text>"`. `command` and `args` are present only when the cleaned text starts with `[audience].command_prefix` and the first token after it matches `^[A-Za-z0-9_]{1,32}$`: `command` is that token lowercased, `args` the remaining whitespace-separated tokens (at most 8; more are dropped). Otherwise the message is plain chat (no `command`, no `args`). Known commands: `vote <n>` (a03); `pray <god>` and `favor <god>` have no built-in effect: they are events that gods, overlays and rules may read, and no mana moves (`!favor` grants nothing). Importance 10.
- `audience_vote_result`: `poll_id` (`poll-<n>`, n from 1 per hub run), `question`, `winner_index` (1-based, null when nobody voted), `winner_label`, `tool` and `args` (the winning option's; all three null without a winner), `counts` (one int per option, in option order), `total_votes`, `executed` (true when the winner ran through the pipeline and was committed), `error_code` (the `HubErrorCode` when the pipeline refused the winner; absent otherwise). No votes: no winner, nothing runs. A tie: the lowest index wins. `caused_by` is `audience` when executed, else null; attribution `direct`. Importance 45.

Attribution category: `params.category` when the tool sets it; otherwise h08 derives it for `cast*` tools from `power_id` with the `[power_categories]` glob table in `config/importance.toml` (power id glob → §3.3 category).

`world_loaded`: the normalizer (h08) turns the bridge's synthetic raw event `aigod_world_loaded` (§2.2) into a hub event with `type = "world_loaded"` (source game). No hub event has type `aigod_world_loaded`. Like the raw event, it can precede a playable world: consumers that read the world afterwards retry until `list_kingdoms` (or `aigod_ping.world_loaded`) shows it.

### 3.3 Attribution table (default; in `config/importance.toml` under `[attribution]`)
| Power category (CONTRACTS §9.3 tiers) | Event types it can cause |
|---|---|
| `disaster` | `worldlog_disaster_*`, `city_destroyed`, `king_dead`, `kingdom_destroyed` |
| `spawn_monster` | `king_killed`, `favorite_killed`, `city_destroyed`, `kingdom_destroyed` |
| `diplomacy` (aigod war/alliance/rebel) | `diplomacy_war_started`, `diplomacy_war_ended`, `alliance_new`, `alliance_dissolved`, `log_city_revolted`, `kingdom_new` |
| `blessing` / `curse` | `king_new`, `king_dead`, `favorite_dead` |

### 3.4 Default importance (excerpt; full list in `config/importance.toml`)
`kingdom_destroyed 90`, `king_killed 70`, `diplomacy_war_started 65`, `total_war_started 80`, `city_destroyed 70`, `log_city_revolted 60`, `kingdom_new 55`, `alliance_new 45`, `king_new 40`, `city_new 25`, `worldlog_disaster_* 60`, `god_spoke 35` (45 when `caused_by` is `human`, above the runner's minimum of 40, so runner gods hear the human; x14), `prophecy_resolved 75`, `audience_message 10`, `audience_vote_result 45`.

## 4. Logs

### 4.1 ActionRecord (`decisions.jsonl`)
`{seq, god_id, role, tool, args, intent?, ok, error_code?, cost, mana_after, year?, wall_time, rec_time?, latency_ms, via: mcp|runner|dashboard, model?, tokens_in?, tokens_out?, usd?}`.
`intent` is a free-text reason (≤300 chars) the god may pass with any acting tool.

### 4.2 ManaEntry (`mana.jsonl`)
`{god_id, kind: reserve|commit|refund|regen|grant|bet_stake|bet_payout|answer_prayer|religion, amount, balance_after, ref_seq?, year?, wall_time}`. `amount` is a magnitude (>= 0); `kind` gives the direction, and `balance_after` is the authority. `regen` and `religion` pay each in-game year at most once per baseline (x15): when the year goes back (a load or a branch without a no-world poll), years up to the highest year already paid pay nothing again. A no-world poll (`aigod_world_time` returns `GAME_REJECTED`) starts a new baseline, as before.

## 5. Studio shapes

### 5.1 CharacterSheet (`data/gods/<god_id>/character.json`)
```json
{
  "god_id": "ignis", "name": "Ignis", "title": "Architect of Ash",
  "domain": "fire and renewal", "personality": "proud, impatient, secretly kind",
  "appearance_prompt": "bust portrait of a deity made of embers ...",
  "color_hex": "#E8572A",
  "voice": {"engine": "kokoro", "voice_id": "am_adam", "speed": 1.0, "pitch": 0.0},
  "catchphrases": ["From ash, order."],
  "portraits": {"neutral": "portraits/neutral.png", "angry": "portraits/angry.png", "pleased": "portraits/pleased.png", "shocked": "portraits/shocked.png"},
  "created_with": {"image_backend": "openai_images", "model": "…", "seed": 1234},
  "version": 1
}
```
`voice.speed` is 0.5..2.0 and `voice.pitch` is -12..+12 semitones; engines reject other values with `BAD_ARGS`. `portraits` may hold any subset of the four emotions (c01 writes the sheet before c02 makes images); consumers fall back to `neutral`, then to `color_hex`.
`Emotion = neutral | angry | pleased | shocked`.

### 5.2 SpeechRequest (input of the `speak` tool)
`{text: str (1..280), emotion: Emotion = neutral, focus?: {x, y}, target_actor_id?: int, audience: all|gods = all}`.

### 5.3 Cue (`cues.jsonl`)
`{cue_id, kind: speech|camera|sfx|music|title|chapter|overlay|marker, start_rec, end_rec?, god_id?, text?, emotion?, audio_path?, x?, y?, params:{}}`.
`start_rec`/`end_rec` are `rec_time` values. Paths are relative to the episode folder.

### 5.4 Snapshot (`snapshots.json` is a list)
`{snapshot_id, save_name, year, wall_time, rec_time?, reason: periodic|pre_destructive|manual|branch_point, trigger_seq?}`. `save_name` = `aigod_<episode_id>_<nnnn>` (resolved by upstream under `saves/`).

### 5.5 Highlight (`exports/highlights.json`)
`{highlight_id, score: float, title, start_year, end_year, start_rec?, end_rec?, x?, y?, event_seqs:[int], gods:[god_id]}`.

### 5.6 JournalEntry (`data/gods/<god_id>/journal.jsonl`, one per line)
`{wall_time, episode_id, year: int, text: str (1..500), tags: [str]}`. `tags`: at most 5, each `^[a-z0-9_-]{1,24}$`. `year` 0 = unknown (§3.2). Private to its god: only that god (and c05's summaries) read it. The model lives in `aigod.memory.journal` (c05), not in `aigod.contracts`. `summary.md` next to it is Markdown: `## Episode <episode_id> (<date>)` sections, newest last, at most 5, plus an optional `## Long ago` section first.

## 6. Rules shapes

### 6.1 Predicate (used by triggers, prophecies, objectives)
A small JSON form; no code strings.
```json
{"all": [
  {"event": {"type": "city_destroyed", "kingdom_id": 12}},
  {"stat":  {"meta": "kingdom", "id": 12, "field": "population", "op": "<", "value": 50}},
  {"year":  {"op": ">=", "value": 200}}
]}
```
Leaves: `event` (matches a new Event; keys are Event fields or `params.*`; the singular keys `kingdom_id` and `actor_id` match when the value is in the Event's `kingdom_ids` or `actor_ids`; every other key is an exact match; values must have the Event field's type with no coercion, so `"120"` for `x` or `true` for `seq` is invalid; `params.<key>` names one flat key of `params` (`params.a.b` is the key `"a.b"`, there is no nested lookup) and its value may be any finite JSON value, including an empty string), `stat` (latest stats row; `op` in `< <= == >= > !=`), `year`, `exists` (`{"meta": "kingdom", "id": 12}`). Combinators: `all`, `any`, `not`.

### 6.2 TriggerRule
`{rule_id, god_id, when: Predicate | {"at_year": int} | {"in_years": int}, then: {tool, args}, repeat: once|every, max_fires=1, expires_year?, state: armed|fired|expired|cancelled, mana_on_fire: true}`. Mana is charged when it fires. If mana is short, it fails and logs `trigger_fired` with `ok=false`. `max_fires` defaults to 1 for `repeat=once` and 10 for `repeat=every`. A fire refused with `NOT_YOUR_TURN` or `COOLDOWN` does not count: the trigger stays armed and tries again on its next match (still logged with `ok=false`). A trigger never fires on an event at or below the bus seq at its creation. `in_years` is turned into `at_year` at creation. Persisted and returned predicates keep `null` match values.

### 6.3 Prophecy
`{prophecy_id, god_id, text, condition: Predicate, deadline_year, stake: int, state: open|fulfilled|failed, resolved_year?}`. Fulfilled pays `stake*2` mana and +renown; failed loses the stake. The stake (5..100) is paid at declaration; at most 3 open prophecies per god; the condition may not be true already, and it may not come true by time alone: with every `event`, `stat` and `exists` leaf taken as false, it must be false for every year from the current year to `deadline_year` (else `BAD_ARGS`; this also refuses conditions of only `year` leaves and forms like `any[year>=N, event]` or `all[not event, year>=N]`). A god without a mana pool stakes nothing and gets `payout` 0 and no renown. An event caused by the prophet itself never fulfils its prophecy; other gods may help or sabotage. `prophecy_declared` params: `prophecy_id, god_id, text, deadline_year, stake`; `prophecy_resolved` params: `prophecy_id, god_id, outcome: fulfilled|failed, payout, event_seq?`. Renown is a per-god count of fulfilled prophecies (r02 keeps it in rules state; the `prophecies` tool shows it).

### 6.4 Prayer
`{prayer_id, kingdom_id, city_id?, need: famine|plague|war|monsters|disaster, severity: 1..5, text, patron_god_id?, created_year, expires_year, state: open|answered|ignored|expired, answered_by?}`.

The explicit patron god of the kingdom is used first. Otherwise, use the god whose current religion matches the kingdom's religion. If several gods match, use the lowest `god_id` in sort order.

### 6.5 Bet
`{bet_id, proposer, acceptor?, claim_text, condition: Predicate, deadline_year, stake, state: proposed|active|won|lost|void}`. `state` is from the proposer's side (`won` = the claim came true by the deadline). Both stakes are escrowed (proposer at proposal, acceptor at acceptance); the winner gets `2*stake` (ManaEntry `bet_payout`); an unaccepted bet voids at its deadline and returns the proposer's stake. An event caused by the proposer never settles its own bet. At most 3 open bets per god. `bet_placed` (on acceptance) params: `bet_id, proposer, acceptor, stake, deadline_year, claim_text`; `bet_settled` params: `bet_id, proposer, acceptor?, winner?, outcome: won|lost|void, payout`.

### 6.6 Scenario (`config/scenarios/<id>.toml`)
```toml
id = "last_pantheon"
title = "Last Pantheon Standing"
world = { mode = "generate", template = "default", size = "medium", seed = 42 }   # or { mode = "load", save = "save3" }
speed = "x5"
max_years = 300
gods = ["ignis", "mira"]          # ids from gods.toml
director = "director"             # optional
[[objectives]]
id = "survive"
god = "*"                         # each god
predicate = { exists = { meta = "kingdom", id = "$patron" } }
check = "at_end"                  # or "always"
points = 100
```

## 7. Hub internal interfaces

Python `typing.Protocol`s in `aigod.contracts.ports`. Implementations live in their packages. Fakes for tests live in `hub/tests/fakes/`.

| Protocol | Methods (async unless noted) | Real impl | Fake |
|---|---|---|---|
| `BridgePort` | `call(name, args) -> dict`, `health() -> dict` | `aigod.bridge.client` | `fake_bridge` |
| `Clock` | `now_wall()`, `rec_time() -> float|None` (sync) | `aigod.studio.cues.clock` | `FixedClock` |
| `EventBus` | `publish(Event)`, `subscribe(filter) -> AsyncIterator[Event]` | `aigod.events.bus` | in-memory |
| `ManaLedger` | `price(god, tool, args, *, price_key: str\|None = None, units: int = 1) -> int` (sync; patron checks use a cached ownership grid; the pipeline passes the tool's `price_key` and `units = spec.cost_units(validated_params)` or 1; the ledger multiplies by `units`). The human (`god = "human"`) is handled before any registry lookup: price 0 and a no-op reservation unless `human_uses_mana`. The audience (`god = "audience"`, a05) is also handled before any registry lookup: it pays from the `[audience]` pool of balance.toml (§9.3), priced like a god with no patron kingdom (tier, radius and pulses; no patron discount; the rival multiplier inside any god's patron kingdom), with its own tier cooldowns and yearly regen; without an `[audience]` pool it pays 0. `reserve(god, amount, tool, ref_seq=None) -> str` (returns a reservation id; checks balance and the tool's tier cooldown), `commit(reservation_id) -> None`, `refund(reservation_id) -> None`, `balance(god) -> int`, `grant(god, amount, kind, ref_seq=None) -> None` | `aigod.mana` | – |
| `ServiceContainer` | `get(port_name)`, `set(port_name, impl)` (sync) | `aigod.core.container` | plain dict |
| `TurnGate` | `check(identity, spec) -> None` (raises `NOT_YOUR_TURN`); optional sync `settled(identity, spec, ok: bool) -> None`, called once after the call settles, only for calls that passed `check` (`ok` is true when the action was committed) | `aigod.time` (h07) | – |
| `DecisionLog` | `next_seq() -> int` (sync), `record(ActionRecord) -> None` | `aigod.decisions` (h10) | – |
| `PromptPacks` | `list_for(identity) -> list[{id, title, description}]` (sync), `render(pack_id, identity, balance: int\|None) -> str` (sync; the caller fetches the balance first) | `aigod.prompts` (h15) | – |
| `TtsEngine` | `synthesize(text, voice) -> Path` (wav), `voices() -> list`. `voice` is the `voice_id` string; implementations may add keyword-only `speed: float = 1.0, pitch: float = 0.0` (from `CharacterSheet.voice`). Callers get the duration from the WAV with `aigod.studio.tts.wav_duration(path)`. Engines also have `async warmup()` (import, resolve the device, load the model); the hub calls it at startup and `aigod serve` exits with a clear message if it fails. The returned path may be a cache file: the caller copies it into the episode `audio/` folder at once. Synthesis runs in a worker thread, never on the event loop | `aigod.studio.tts.*` | `NullTts` (writes silence) |
| `ImageBackend` | `generate(prompt, width: int, height: int, seed: int\|None = None) -> bytes` (png) | `aigod.studio.images.*` | `SolidColorImages` |
| `LlmClient` | `chat(messages, tools, model, max_tokens) -> LlmResponse`. `LlmResponse = {content: str\|null, tool_calls: [{id, name, args: dict}], model, tokens_in: int, tokens_out: int, usd: float\|null}` (`usd` from the price table; null when the model has no price) | `aigod.runner.llm` | `ScriptedLlm` |
| `ObsPort` | `start_record()`, `stop_record() -> Path`, `set_scene(name)`, `record_status()` | `aigod.studio.obs` | `FakeObs` |
| `OverlaySink` | `send(OverlayMessage)` | `aigod.overlay` | list recorder |

## 8. Hub MCP tools and errors

### 8.1 Roles
`god` (acts, spends mana), `director` (time control, camera, cannot act on the world), `narrator` (observe + speak), `observer` (observe only), `human` (everything; no mana unless `human_uses_mana = true`), `audience` (a05: the synthetic viewer identity, `god_id = "audience"`).

The `audience` identity has no token: it never authenticates on `/mcp` or `/api`, and `gods.toml` may not use the id `audience` (like `human`). Only the poll manager (a03) calls the tool pipeline with it, in process, with `via = runner`, to run a closed poll's winner. It may use only tools of group `act` whose `roles` is unset (the group table); a tool with its own `roles` set never admits it, even when that set holds every role. It pays mana from the `[audience]` pool (§9.3) with its own tier cooldowns; the turn gate does not apply (it is not role `god`). Its actions are logged and published like any other (`decisions.jsonl` with `god_id = "audience"`, `god_action` with `caused_by = "audience"`).

### 8.2 Tool list (names gods see)
| Group (WP) | Tools | Roles |
|---|---|---|
| observe (h04) | `world_overview`, `map_summary`, `list_kingdoms`, `list_cities`, `kingdom_detail`, `find_actors`, `actor_detail`, `list_wars`, `list_alliances`, `list_meta`, `family_tree`, `look` (screenshot), `catalog` (powers/actors/traits/items/laws/ages/plots), `list_plots` (h16b: limit 1..50 = 20, offset; the active plots from `aigod_plots_list`; free) | all |
| act (h05) | `cast` (any power; x, y, radius?, pulses?, to?), `cast_path` (power along points), `cast_area` (rect/circle fill), `spawn`, `paint`, `edit_actor` (name/favorite/traits), `equip`, `order_actor`, `set_law`, `set_age`, `start_war`, `end_war`, `make_alliance`, `dissolve_alliance`, `incite_rebellion`, `start_plot`, `cancel_plot`, `rename`, `unequip` (h16b: actor_id, slot `weapon|helmet|armor|boots|ring|amulet`), `recolor_kingdom` (h16b: kingdom_id, color_index ≥ 0; the bridge checks the upper bound) | god, human (and `audience` through a poll, §8.1) |
| time (h07) | `pause`, `resume`, `set_speed` (director, human); `request_time_change` (others) | see D-11 |
| mana (h06) | `mana_status` | all |
| events (h09) | `subscribe`, `unsubscribe`, `wait_events` (long poll ≤ 60 s), `recent_events` | all |
| history (h12, h13) | `stats_series`, `history_summary`, `highlights` | all |
| speech (c04, c01) | `speak`; `create_character` (c01: god, narrator, director; explicit roles; refused with `GAME_REJECTED` once the caller has a sheet; listed for every allowed role, per-identity hiding is a later registry feature) | god, narrator, director, human |
| memory (c05, c06) | `journal_write`, `journal_read`, `bible_read`, `bible_propose`, `bible_proposals`; `bible_accept`, `bible_reject` (narrator, human only) | all |
| rules (r01–r06) | `trigger_create`, `trigger_list`, `trigger_cancel`, `prophesy`, `prophecies`, `prayers`, `answer_prayer`, `bet_propose`, `bet_accept`, `bets`, `objectives`, `name_champion`, `command_champion`, `champions` | god, human (list tools: all) |
| camera (p12) | `camera_move`, `camera_follow`, `camera_fit`, `ui_clean`, `set_scene` (OBS scene preset or raw name; NOT_FOUND when OBS is not enabled) | director, human |
| history, charts (o04) | `show_chart` (meta, ids 1..5, field, from_year?, to_year?, title?, duration_s 3..20 = 8); tool group `history` with explicit roles | director, narrator, human |
| snapshots (h11) | `snapshots`, `branch_from` | director, human |
| speech (p11) | `interview_unit` (event_seq?; free, read-only for the world; registered in group `speech` with explicit roles) | director, narrator, human |
| audience (a03) | `poll_open` (question 1..120 chars, options 2..4 of `{label 1..40 chars, tool, args = {}}`, duration_s 20..120 = 60), `poll_close`, `poll_status`; free, not acting. The winner runs later as the `audience` identity (§8.1) | director, human (`poll_status`: all) |
| lore (l01, l02) | `write_book` (author_actor_id, title, text, kind; acting, tier minor; god, narrator, human), `read_book` (all, free); `suggest_names` (l02; god, narrator, director, human; free, read-only) | see tools |
| act (r08) | `adopt_religion` (`religion_id` is an integer or null. An id fixes the religion. Null restores the gods.toml setting.) | god, human |
| observe (r08) | `religion_status` (free) | all |

`adopt_religion` uses the free pipeline tier. The religion manager charges `adopt_price` under the normal role mana rules. Calls within `adopt_cooldown_years` return `RATE_LIMITED`. An unknown id returns `BAD_ARGS`. These rejections spend no mana.

`religion_status` returns `{god_id, religion?: {id, name, color_hex?, followers, cities, kingdoms, temples}, mode: auto|fixed|none, last_bonus, last_bonus_year?, next_adopt_year?}`. `last_bonus` is the share computed before the max clamp. `mana.jsonl` has the credited amount.

Every acting tool accepts an optional `intent` string (§4.1). The `human` role (§8.1) appears in every row: it may use every tool group.

### 8.3 Hub error codes (`HubError.code`)
`UNAUTHORIZED`, `FORBIDDEN_ROLE`, `NOT_YOUR_TURN`, `INSUFFICIENT_MANA`, `COOLDOWN`, `BAD_ARGS`, `NOT_FOUND`, `BRIDGE_UNAVAILABLE`, `GAME_REJECTED`, `BUDGET_EXCEEDED`, `RATE_LIMITED`, `INTERNAL`. Bridge error codes pass through in `detail.bridge_code`.

## 9. Config files

### 9.1 `config/hub.toml`
```toml
[hub]      host = "127.0.0.1"   port = 8730   episodes_dir = "episodes"   data_dir = "data"
[bridge]   url = "http://127.0.0.1:8723"   token_env = "WORLDBOX_MCP_TOKEN"   # empty env → read WorldBoxBridge.cfg
[game]     dir = "auto"   stats_db = "auto"            # or explicit paths; see the notes below
[events]   poll_interval_s = 1.0
[snapshots] every_years = 25   keep = 12   pre_destructive = true
[obs]      enabled = false   url = "ws://127.0.0.1:4455"   password_env = "OBS_PASSWORD"
[obs.scenes]   main = "Main"   map = "Map"   credits = "Credits"   # preset name -> OBS scene name (p02); optional, default {}
[tts]      engine = "kokoro"   device = "auto"   live_playback = false     # device: auto | cpu | cuda
[images]   backend = "local_file"   model = ""      # model: openai_images only; empty = the backend default
[timectl]  turns = false   turn_timeout_s = 60   auto_apply_every_s = 30   # h07; D-11
[thoughts] overlay = true   bubbles = true   bubble_duration_s = 6.0   min_interval_s = 8.0   # x19; optional section (defaults when absent as shown). overlay: god_state carries each god's latest `thought` (§11). bubbles: an in-game g12 bubble shows a god's intent at the action's tile. bubble_duration_s finite 0.5..60; min_interval_s finite >= 0 (per god; a bubble inside the interval is skipped, not queued)
[director] zoom_scale = 1.25   # x17; optional section (default when absent: 1.25). Multiplies every auto-director event and speech shot zoom (p12 shots.py); the whole-map shot stays WIDE_ZOOM and a scaled zoom is capped at WIDE_ZOOM. Finite, 0.5..3.0; bigger = more map
[runner]   episode_budget_usd = 0.0   models_file = "models.toml"   # h14; optional section (default: absent). The runner refuses to start any god loop unless episode_budget_usd > 0 and every enabled runner god has budget_usd > 0 and no CHOOSE_MODEL placeholder (h17: episode_budget_usd > 0 and budget_usd > 0 apply only to `mode = "api"` gods; with only `cli_mcp` or `mcp_external` gods episode_budget_usd may be 0); models_file is relative to the config folder
[audience] enabled = false   platforms = []   command_prefix = "!"   user_cooldown_s = 5.0   banned_users = []   twitch_channel = ""   youtube_video_id = ""   youtube_mode = "auto"   youtube_poll_interval_s = 5.0   # a01, a02; optional section (absent = these defaults, so chat is off)
```
`[audience]` (`AudienceConfig`, a01): `platforms` is a list of `twitch|youtube` without repeats; `command_prefix` is 1..4 characters with no whitespace; `user_cooldown_s` is finite and >= 0 (one accepted message per user per window); `banned_users` are user names or ids, matched case-insensitively; `twitch_channel` is the broadcaster login (`""` normalizes to null); `youtube_video_id` is an 11-character video id or a `youtube.com/watch?v=`, `youtube.com/live/` or `youtu.be/` URL (`""` normalizes to null; `${ENV}` expands); `youtube_mode` is `auto|official|pytchat` (`auto`: the official YouTube Data API v3 when `YOUTUBE_API_KEY` is set, else pytchat); `youtube_poll_interval_s` is finite and >= 5.0. A chat adapter runs only when `enabled` is true, its platform is listed, its channel or video is set, and its secrets are present; otherwise it logs one INFO line and stays off.
The hub runs on Windows and Linux (DECISIONS D-17). `"auto"` paths resolve per OS; an explicit path always wins, and `~` and `${ENV}` expand:
- `game.dir = "auto"`: the first folder that contains `worldbox_Data` among the Steam libraries listed in `libraryfolders.vdf` (Steam root on Windows from `HKCU\Software\Valve\Steam\SteamPath`, default `C:/Program Files (x86)/Steam`; on Linux `~/.local/share/Steam`, then `~/.steam/steam`), each plus `steamapps/common/worldbox`. Not found: the hub still starts; commands that need the game folder fail with a clear message.
- `game.stats_db = "auto"`: Windows `~/AppData/LocalLow/mkarpenko/WorldBox/stats.s3db`; Linux `~/.config/unity3d/mkarpenko/WorldBox/stats.s3db`.
- `tts.device = "auto"`: CUDA when a CUDA GPU and a CUDA-enabled runtime are present, otherwise CPU. `cpu` and `cuda` force it; `cuda` without a GPU is a startup error. Any later local model (STT, images) follows the same rule.

### 9.2 `config/gods.toml` (example committed as `gods.example.toml`)
```toml
[[god]]
id = "ignis"
role = "god"
token_env = "AIGOD_TOKEN_IGNIS"
patron_kingdom = "auto"            # "auto" = largest unclaimed kingdom at start, or a kingdom id
patron_religion = "auto"           # Follow the patron kingdom, use "none", or fix a religion id.
persona = "chaotic_trickster"      # prompt pack id (h15)
mana = { start = 100, max = 300, regen_per_year = 10 }
runner = { enabled = true, routine_model = "deepseek:deepseek-chat", major_model = "openai:CHOOSE_MODEL", budget_usd = 2.0, think_every_s = 20 }
```
- `patron_kingdom` and `mana` apply only to `role = "god"`. Other roles (`director`, `narrator`, `observer`) omit both. `GodConfig` makes them optional with default `None` (not `"auto"`), and patron resolution (h02) skips entries without `patron_kingdom`. `runner` is optional for every role.
- h17: `runner.mode = "api" | "cli_mcp" | "mcp_external"` (default `"api"`, the behavior below). `cli_mcp`: `routine_model` and `major_model` name `adapter = "cli"` tables (§9.5), `think_every_s` and `max_calls_per_episode` (int > 0, harness wakes per episode) are required, `budget_usd` is optional and ignored; the model is chosen once per wake (major when a buffered event has importance >= 70 or is a major event). `mcp_external`: no model fields; the runner starts no loop; the god is driven by an external MCP client with its `token_env` bearer. For both, every tool call goes through `/mcp` and is logged with `via: mcp`.
- `routine_model`, `major_model`, `budget_usd`, and `think_every_s` are required only when `runner.enabled` is `true`.
- `patron_religion` applies only to `role = "god"` and defaults to `"auto"`. Auto follows the patron kingdom's religion on each yearly regen tick. A religion id stays fixed until adoption. `"none"` gives no religion bonus.
- `major_model = "openai:CHOOSE_MODEL"` is a placeholder, not a model id. The user picks real models under DECISIONS O-03; the runner (h14) refuses to start while a placeholder remains.

### 9.3 `config/balance.toml` defaults
```toml
[tiers]       # mana cost per call
free = 0
minor = 5        # bless, small spawns, single paint
moderate = 20    # creatures, radius ≤ 5 brushes, set_law
major = 50       # dragons, monsters, disasters (minor), start_war, plots
cataclysm = 120  # meteorite, tsar bomba, grey goo, plague, age change

[power_tiers]    # glob → tier; first match wins; unmatched powers → "moderate"
"tsar_bomba" = "cataclysm"
"grey_goo" = "cataclysm"
"meteorite*" = "cataclysm"
"dragon*" = "major"
"bless*" = "minor"

[tool_tiers]     # hub tools that are not powers
observe = "free"   speak = "free"   edit_actor = "minor"   equip = "minor"
set_law = "moderate"   set_age = "cataclysm"   start_war = "major"   incite_rebellion = "major"
spawn = "minor"   paint = "minor"   order_actor = "minor"   rename = "minor"   cancel_plot = "minor"
end_war = "moderate"   make_alliance = "moderate"   dissolve_alliance = "moderate"   start_plot = "major"
name_champion = "major"   command_champion = "minor"   # r06
write_book = "minor"   # l01
unequip = "minor"   recolor_kingdom = "minor"   # h16b
# A tool with no row and no power price_key is free in the pipeline.

[audience]      # a05: mana pool of the audience identity (§8.1); optional (absent: the audience pays 0, with a startup warning)
start = 100   max = 200   regen_per_year = 15

[religion]      # Optional. If absent, religion is disabled and the hub warns at startup.
enabled = true
followers_per_mana = 50    # One mana per 50 followers.
mana_per_city = 1
mana_per_temple = 2
max_bonus_per_year = 15    # Cap per religion before sharing.
adopt_cooldown_years = 10  # In-game years between adoptions.
adopt_price = 20           # Mana charged by the religion manager.

[modifiers]
radius_cost_per_unit = 2       # extra mana per radius above 1
pulses_cost_per_10 = 1
patron_discount = 0.5           # acting inside your patron kingdom
rival_patron_multiplier = 2.0   # acting inside another god's patron kingdom

[cooldowns_s]   # real seconds per god per tier
cataclysm = 120   major = 30

[destructive]    # these trigger a pre-action snapshot (h11)
powers = ["tsar_bomba", "grey_goo", "meteorite*", "plague*", "zombie*", "acid*"]
```

### 9.4 Environment variables
`WORLDBOX_MCP_TOKEN` (optional override), `AIGOD_TOKEN_<GODID>` (per god bearer), `AIGOD_DASHBOARD_TOKEN` (the human, dashboard and overlay pages), `AIGOD_OVERLAY_TOKEN` (overlay pages only, optional), `OBS_PASSWORD`, `OPENAI_API_KEY`, `DEEPSEEK_API_KEY`, `GEMINI_API_KEY`, `ANTHROPIC_API_KEY`, `TWITCH_TOKEN`, `TWITCH_CLIENT_ID`, `TWITCH_CLIENT_SECRET`, `TWITCH_REFRESH_TOKEN`, `YOUTUBE_API_KEY`. Code reads them; it never logs them.

Twitch (a01, twitchio 3.3.2 EventSub; user decision 2026-12-05): `TWITCH_TOKEN` is the bot account's user access token with the `user:read:chat` scope; `TWITCH_CLIENT_ID` and `TWITCH_CLIENT_SECRET` belong to the Twitch app that issued it; `TWITCH_REFRESH_TOKEN` is optional (without it the adapter stops cleanly when the token expires). The first three are required for the Twitch adapter to start.

### 9.5 `config/models.toml` (example: `hub/src/aigod/runner/models.example.toml`; h14)
h17 harness tables: `adapter = "cli"` with `command: [str]` (argv; placeholders `{model}`, `{mcp_config}`, `{mcp_url}`, `{token_env}`, `{system_prompt_file}`; the prompt goes on stdin), optional `planner_command: [str]` (a04; placeholders `{model}`, `{json_schema}`, `{system_prompt_file}`), `subscription: bool = true`, `env_set: {str: str}` (non-secret values only, for example `CLAUDE_CONFIG_DIR`), `env_strip: [str] = []`, `timeout_s: float = 300` (> 0), `max_parallel: int = 1` (>= 1, per table across gods), `max_actions_per_wake: int = 6` (>= 1). A `cli` table has no `api_key_env` and no `base_url`; its price fields default to 0 and must be 0; `max_input_tokens` is not used. The hub strips provider credentials (`*_API_KEY`, `*_AUTH_TOKEN`, `*_BASE_URL`, `CLAUDE_CODE_USE_BEDROCK`, `CLAUDE_CODE_USE_VERTEX`), `WORLDBOX_MCP_TOKEN`, `OBS_PASSWORD`, `TWITCH_*`, `YOUTUBE_*` and every `AIGOD_*` except the god's own `token_env` from the subprocess environment, then applies `env_strip` and `env_set` (DECISIONS D-18).
One table per model id used in gods.toml `runner` blocks: `[models."<provider>:<model>"]` with `adapter = "openai"|"anthropic"` (default `openai`, the OpenAI-compatible API), `api_key_env` (one of the §9.4 key names), `base_url?`, `output_token_parameter?`, `disable_thinking?`, `max_input_tokens` (int > 0), `input_usd_per_million`, `output_usd_per_million` (finite, >= 0). The runner refuses to start a god whose model has no table.

### 9.6 `bench.toml` (v01; example `config/bench.example.toml`)
```toml
bench_id = "pantheon-2"          # slug: [a-z0-9-], 1..40
scenario = "last_pantheon"        # scenario id, as for `aigod scenario run`
repeats = 2                       # 1..50
rotate = true                     # rotate models across seats each round
max_wall_s = 3600                 # per run, 60..86400
seeds = []                        # recorded only; the game cannot apply a seed
[seats]                           # god_id -> model id, or {routine = "...", major = "..."}
ignis = "openai:CHOOSE_MODEL"
mira = { routine = "deepseek:CHOOSE_MODEL", major = "openai:CHOOSE_MODEL" }
```
Every seat names a `role = "god"` entry in `gods.toml`; every model exists in `models.toml` and is not a placeholder (else `BAD_ARGS` before any run).

## 10. Episode folder
```
episodes/<episode_id>/
  episode.json        {episode_id, scenario_id?, started_wall, ended_wall?, gods:[...], world:{...}, recording:{file?, started_wall?}, state:{chronicle_cursor?, ...}}   (state: hub bookkeeping, open keys, default {})
  events.jsonl        Event per line
  decisions.jsonl     ActionRecord per line
  mana.jsonl          ManaEntry per line
  cues.jsonl          Cue per line
  audio/<cue_id>.wav  speech audio (c04); a speech cue's audio is found by this path, Cue.audio_path may be null
  snapshots.json      [Snapshot]
  rules.json          triggers, prophecies, bets, prayers (current state)
  religion.json       r08/x15 patron religion state: {version: 1, gods: {<god_id>: {override?: int, adopted_year?: int, published?: {religion_id: int|null}, last_bonus: int, last_bonus_year?: int}}}
  world_final.json    l03: {taken_wall, year, metas: {<MetaType>: [MetaSummary]}} (at most 500 per type), taken at hub shutdown or by `aigod wiki snapshot`
  harness_usage.jsonl x18: one line per `cli_mcp` wake whose harness process ran, written after it exits: {god_id, model, wall_time, outcome: ok|stopped|timeout|error, reported: bool, tokens_in, tokens_out, tokens_cache_read, tokens_cache_write, num_turns?, notional_usd?, models?} (`model` = the hub model id; token fields are ints >= 0 and 0 when not reported; `reported` is true only when the harness printed a usage result the hub could parse (today: `claude -p --output-format json`); `num_turns` int >= 0; `notional_usd` a decimal string, the harness's own price estimate (`total_cost_usd`), not billed on a subscription; `models` = {<provider model name>: {tokens_in, tokens_out, tokens_cache_read, tokens_cache_write, notional_usd?}}). Not money: Budget never reads it, no budget or cap counts it, and wakes for `max_calls_per_episode` stay counted from runner_usage.jsonl. Readers split on "\n", skip an invalid line with one warning and ignore a torn final line
  runner_usage.jsonl  h14 spend log (h17: a `cli_mcp` wake writes one line with usd_delta "0"; the count of those lines per god restores max_calls_per_episode at start): {god_id, model, usd_delta} per line (usd_delta a decimal string; a reservation is positive, a settlement correction may be negative); replayed at start to restore budgets
  audio/<cue_id>.wav
  images/             timelapse frames, thumbnails
  exports/            highlights.json, subtitles.srt, timeline.otio, timeline.fcpxml, shorts/*.mp4, wiki/
                      scoreboard.json (r05): {scenario_id, title, start_year, end_year, finished, gods:[{god_id, points, rank, objectives:[{objective_id, points, achieved, year?, unscorable?}]}]}
data/
  gods/<god_id>/character.json, portraits/*.png, journal.jsonl, summary.md
  world_bible/<section>.md   (factions, gods, history, places, rules; c06)
  world_bible/proposals.json   c06 proposals: [{proposal_id, section, text, author, role, episode_id, year, wall_time, state: open|accepted|rejected, decided_by?, decided_wall?}]
  books/<book_id>.md
  bench/<bench_id>-<UTC stamp>/   v01: bench.json, summary.json, report.html, <n>/{run.json, scoreboard.json, decisions.jsonl, mana.jsonl, runner_usage.jsonl, events.jsonl, hub.log}
```

## 11. Overlay websocket messages (`/ws`, JSON, hub → page)
| `type` | Fields |
|---|---|
| `god_state` | `gods:[{god_id, role: god\|narrator\|director, name, title?, color_hex, mana, mana_max, patron_kingdom_id?, patron_kingdom_name?, patron_religion?:{id, name, color_hex?}, portrait_urls:{emotion: url}, cooldowns?:{tier: seconds_left}, recent_actions?:[{tool, ok, year?, cost}], thought?:{seq, tool, text, year?}}]` (any subset of the four emotions; pages fall back to `neutral`, then to a `color_hex` disc; `title` is the character sheet title, null without a sheet; `patron_religion` is null when the god has no religion; `cooldowns` holds only tiers still cooling down with ints ≥ 1 and `{}` when none; `recent_actions` is newest first, at most 3, the god's own actions only; `thought` (x19) is the god's newest successful acting call with a non-empty `intent` among its last 20 decision records (`seq` = ActionRecord.seq, `text` = the intent, at most 300 chars), null when there is none or `[thoughts] overlay = false`; pages show a thought whose `seq` is new for 30 s, and treat the thoughts in the first `god_state` after a (re)connect as already seen, so a reload shows no stale thought; `patron_kingdom_name?`, `patron_religion?`, `cooldowns`, and `recent_actions` are optional) |
| `speak_start` | `cue_id, god_id, text, emotion, audio_url?, duration_s` |
| `speak_end` | `cue_id, god_id` |
| `subtitle` | `text, speaker?, duration_s` |
| `title_card` | `title, subtitle?, duration_s, style: era\|chapter\|ending` |
| `ticker` | `items:[{text, importance, year?, god_id?}]` (newest first, at most 8; `year` 0 or absent = unknown; `god_id` is the event's `caused_by` when it is a god, else absent; pages color the dot from the latest `god_state`) |
| `chart` | `chart_id, title, series:[{name, color_hex, points:[[year, value]]}], duration_s` |
| `event` | `event: Event` |
| `poll` | a03. `poll_id, question, state: open\|closed, options:[{index (1..4), label, votes}], total_votes, seconds_left (>= 0; 0 when closed), winner_index? (closed only; null when nobody voted), executed? (closed only)`. Sent when a poll opens, at most once per second while votes arrive, and once when it closes |
| `clear` | `what: all\|subtitle\|chart\|title_card\|poll` |

Pages subscribe with `{"type": "hello", "page": "overlay|dashboard|tree", "token": "<dashboard token>"}` as the first message.

## 12. Dashboard REST (`/api`, bearer = dashboard token from `AIGOD_DASHBOARD_TOKEN`)

Errors are JSON `{error: {code, message}}` (400 BAD_ARGS, 401 UNAUTHORIZED, 404 NOT_FOUND, 409 GAME_REJECTED, 503 BRIDGE_UNAVAILABLE or no dashboard token configured). Control actions run as `by = "human"`.
| Route | Body |
|---|---|
| `GET /api/state` | `{gods:[ApiGod], time: ApiTime, episode: EpisodeRecord?}`. `ApiGod = {god_id, name, role, color_hex, mana, mana_max, patron_kingdom_id?, enabled: bool = true}` (o06) (mana fields are 0 for roles without mana). `ApiTime = {year, game_time, wall_time, rec_time?, paused, speed_id?, age_id?}`. `EpisodeRecord` is `episode.json` (§10). |
| `GET /api/events?after=seq&limit=` | `{events:[Event], has_more}`. `after` >= 0 (default 0), `limit` 1..500 (default 50). |
| `GET /api/decisions?after=seq&limit=` | `{decisions:[ActionRecord], has_more}`, same query rules. |
| `GET /api/costs` | `{costs:[ApiCost]}`. `ApiCost = {god_id, usd, tokens_in, tokens_out, budget_usd?, billing: api\|subscription\|external\|none = "api", tokens_cache_read: int = 0, tokens_cache_write: int = 0, wakes?: int, wakes_unreported: int = 0, notional_usd?: float}` (x18; every added field is optional with a default, so an old body still validates). `usd` is billed API spend from `decisions.jsonl` only. `billing` comes from the god's config: `api` for an enabled `mode = "api"` runner, `subscription` for `cli_mcp`, `external` for `mcp_external`, `none` for no runner, a disabled runner, a god the registry reports as not enabled (killed from the dashboard, or its token is unset) and the `human` identity; an id that is no longer in the registry is `api` when `usd > 0`, else `none`. For every god with rows in `harness_usage.jsonl` (§10; normally a `cli_mcp` god, also after it was disabled or killed, so its history stays visible), `tokens_in`, `tokens_out` and the cache fields add the harness sums to the decision-log sums; `wakes` is its row count, `wakes_unreported` the rows with `reported: false`, and `notional_usd` the sum of its `notional_usd` values (null when no row has one). `notional_usd` is the harness's own price estimate for a subscription: it is never added to `usd`, never counted toward any budget or cap. `wakes` and `notional_usd` are null for a god without harness rows. `budget_usd` is null for `subscription` and `external` billings (their runner budget is ignored, h17), so the dashboard shows no USD cap for them. Rows: the decision-log gods in their current order, then every registry god with `mode = "cli_mcp"` or `"mcp_external"` not yet listed (registry order), then any other god id found in `harness_usage.jsonl` (sorted) |
| `POST /api/control` | a union on `action`: `{action: "pause"}`, `{action: "resume"}`, `{action: "speed", speed_id}`, `{action: "kill_god", god_id}`, `{action: "revive_god", god_id}`, `{action: "approve", request_id}`, `{action: "reject", request_id}`. `request_id` is a string naming a queued `request_time_change` (h07). |
| `GET /api/time_requests` | o06. `{requests:[{request_id, god_id, action: pause\|resume\|speed, speed_id?, reason?, wall_time}]}`, oldest first (open `request_time_change` requests). |
| `GET /api/human/tools?group=` | r07. `{tools:[{name, group, description, acting, price_key, input_schema}]}`: the tools the `human` identity may use, sorted by group then name. |
| `POST /api/human/act` | r07. Body `{tool, args: object = {}}`, run through the tool pipeline as the `human` identity with `via = dashboard`. 200 `{ok: true, tool, result, image_count}` (`result` = the tool's data; image bytes are never returned). Errors as above plus 403 FORBIDDEN_ROLE, 409 NOT_YOUR_TURN / INSUFFICIENT_MANA / COOLDOWN / BUDGET_EXCEEDED, 429 RATE_LIMITED, 500 INTERNAL. |
| `GET /api/family_tree?actor_id=\|kingdom_id=&up=3&down=2` | o07. Bearer = dashboard **or overlay** token (also `?token=`). Exactly one id; `kingdom_id` resolves to its king. `{root_id, kingdom_id?, nodes, edges}` as `aigod_family_tree`. Errors `{error: {code, message}}` with 400/401/404/502/503. |
