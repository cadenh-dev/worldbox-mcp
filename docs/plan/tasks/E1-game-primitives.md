# E1 — Game primitives (AiGodBridge C# commands)

## Epic context

Each WP adds one area of `aigod_*` commands to the AiGodBridge plugin (built in f04). The command contracts are in CONTRACTS.md §2. The game APIs are in GAME_API.md.

**Standard write scope for an area `<Area>` (WP `<wp>`):**
- `mods/AiGodBridge/src/Commands/<Area>/**` — command classes (`[AiGodCommand]`, subclass `AiGodCommandBase`)
- `mods/AiGodBridge/src/Core/<Area>/**` — pure logic for the area (no Unity, no game types)
- `mods/AiGodBridge/src/Game/<Area>/**` — game-side helpers for the area (Harmony patches, MonoBehaviours)
- `mods/AiGodBridge/tests/AiGodBridge.Tests/<Area>/**` — xUnit tests for `src/Core/<Area>`
- `hub/tests/fakes/handlers/aigod_<area>.py` + `hub/tests/test_fake_<area>.py` — fake handlers with the same contract, and tests for them
- `hub/livecheck/checks/<wp>_<area>.py` — live check (E0 epic context)

**Standard acceptance (in addition to each WP's list):**
- `make check` passes.
- Every command in the WP's CONTRACTS section exists with the exact name, args (schema via `SchemaBuilder`), and result fields.
- Bad input returns `BAD_ARGS`; unknown asset ids return `UNKNOWN_ASSET` with `Suggest.Top` suggestions; missing objects return `BAD_ARGS` with `"<kind> <id> not found"`; no world returns `GAME_REJECTED "no world loaded"` (except commands marked *no world*).
- Pure logic is in `src/Core/<Area>` and has tests.
- The fake handlers behave like the real commands on `FakeWorld` (they are what hub tests rely on).
- The live check covers every command and asks the human to confirm anything visual.
- The report lists every game API used that is not in GAME_API.md.

**Rules:**
- Game objects are touched only inside `Execute` (main thread) or Harmony patches / MonoBehaviours (main thread). Never from another thread.
- Do not call `MainThreadDispatcher` yourself when `RequiresMainThread` is true; upstream already runs `ExecuteAsync` on the main thread.
- Returned objects are `Dictionary<string, object?>`, `JObject` or lists serializable by Newtonsoft. Never anonymous objects (upstream serializes with `NullValueHandling.Ignore`, which drops null members of anonymous objects) and never game objects. Emit every result key of the contract, with an explicit `null` for no value (CONTRACTS.md §1).
- Area names (`<Area>` folders and their namespaces) must not equal a game or Unity type or namespace (`World`, `Camera`, `Actor`, `Kingdom`, `City`, `MapBox`, `Config`, ...). Reach the world through `WorldGuard.RequireWorld()`; write `global::` before a game type whenever a name could be ambiguous.
- Every command class derives `AiGodCommandBase` (direct `ICommand` implementations get no `ArgError` to `BAD_ARGS` mapping). Every command declares its `Category` (`Read`, `Action`, `Control`, `Meta`, `Discovery`; upstream `CommandCategory`). Commands that change the world are `Action`; time and camera are `Control`.
- Harmony: patch only your own classes (`ctx.Harmony.PatchAll(typeof(MyPatches))` or `CreateClassProcessor`). Never call `PatchAll()` with no argument: it would apply every area's patches a second time.
- Build and test with `make check-cs`. Builds do not copy the DLL into the game; only the orchestrator deploys, with `make deploy` from the integration checkout.
- Keep results within CONTRACTS limits (pagination).

---

## g01-chronicle — Chronicle hook and event feed

| Field | Value |
|---|---|
| Phase | 1 |
| Role · depth | implementation · 3 |
| Target | Codex · gpt-6.2-astra (reasoningEffort=high) |
| Depends on | f04-bridge-core, f03-fake-bridge |
| Area | `Chronicle` |
| Contracts | CONTRACTS.md §2.2 |
| Game API | GAME_API.md §3 |

**Objective.** Capture every WorldLog message into a ring buffer and expose it with `aigod_events_since`.

**Spec**
1. `Core/Chronicle/EventRing.cs`: capacity 5000 (constructor arg). `Append(RawEventData)` assigns `seq` (starts at 1, never resets). `Since(long cursor, int limit, ISet<string>? types)` returns events with `seq > cursor`, oldest first, at most `limit`, filtered by `asset_id` if types given; `next_cursor` = seq of the last returned event, or `cursor` when none (with a filter, `next_cursor` = the highest seq scanned so filtered-out events are not rescanned); `dropped` = number of events with `seq > cursor` that already left the buffer. Thread-safe with a lock.
2. `Core/Chronicle/RawEventData.cs`: plain class with the RawEvent fields.
3. `Game/Chronicle/WorldLogPatch.cs`: Harmony postfix on `WorldLogMessageExtensions.add(WorldLogMessage)`. Copy fields; `year = Date.getYear(msg.timestamp)`; `x`/`y` from the message (null when missing); `unit_id`/`kingdom_id` null when -1. Skip `auto_tester`. Never throw (catch and log once per minute).
4. World-loaded event: find the method that runs when a world finishes generating or loading (search `finishMakingWorld`, `SaveManager.loadWorld`, `MapBox.setMapSize` in a decompile). Postfix it and append `asset_id = "aigod_world_loaded"`. Report which method you used.
5. The ring buffer is a static singleton (`ChronicleState.Ring`). `Game/Chronicle/ChronicleStartup.cs` implements `IAiGodStartup` (from f04) and applies the Harmony patches with `ctx.Harmony`. Do not edit `AiGodBridgePlugin.cs`.
6. `Commands/Chronicle/EventsSinceCommand.cs`: `aigod_events_since`, `RequiresMainThread = false` (reads only the ring buffer), works without a world.
7. Fake handler `aigod_chronicle.py` uses `world.event_ring` from f03.

**Acceptance (extra)**
- EventRing tests: seq order, limit, type filter with correct `next_cursor`, overflow `dropped` count, concurrent appends from 4 threads keep seqs unique.
- Live: start a war with the in-game power; the `diplomacy_war_started` event appears within 2 s.

---

## g02-actor-editor — Actor details, names, favorites, traits

| Field | Value |
|---|---|
| Phase | 1 |
| Role · depth | implementation · 3 |
| Target | Cursor · DeepSeek V4.1 Flash (reasoning_effort=max) |
| Depends on | f04-bridge-core, f03-fake-bridge |
| Area | `Actors` |
| Contracts | CONTRACTS.md §2.3 (`aigod_actor_get`, `aigod_actor_set`, `aigod_actor_traits`, `aigod_traits_list`, `aigod_items_list`) |
| Game API | GAME_API.md §5, §2 |

**Objective.** Let the hub read one actor in full and change its name, favorite flag and traits.

**Spec**
1. `Game/Actors/ActorMapper.cs`: builds `ActorDetail` from an `Actor`. Fields that you cannot find in the game return null and are listed in your report. `equipment`: one entry per non-empty slot.
2. `aigod_actor_traits`: validate all ids first against `AssetManager.traits` (unknown → `UNKNOWN_ASSET`, nothing changes). Then remove, then add (`pRemoveOpposites: true`). `rejected` lists ids the game refused (addTrait returned false) with reason `"game refused"`.
3. `aigod_actor_set`: name 1–40 chars, trimmed; favorite: call `switchFavorite()` only if the state differs.
4. `aigod_traits_list` *(no world)*: from the asset libraries in GAME_API.md §5; `group` from the trait's group field (check the asset class); `name` from localization if available, else the id.
5. `aigod_items_list` *(no world)*: from `AssetManager.items.list`; `slot` from the equipment type field.
6. `Core/Actors/TraitPlan.cs`: given current, add, remove → the list of operations and the final set; tested.

**Acceptance (extra)**: TraitPlan tests; fake handlers keep traits per actor in `FakeWorld`.

---

## g03-actor-equipment — Equip and unequip items

| Field | Value |
|---|---|
| Phase | 4 |
| Role · depth | implementation · 3 |
| Target | Cursor · DeepSeek V4.1 Flash (reasoning_effort=max) |
| Depends on | g02-actor-editor |
| Area | `Equipment` |
| Contracts | CONTRACTS.md §2.3 (`aigod_actor_equip`, `aigod_actor_unequip`) |
| Game API | GAME_API.md §5 (Equipment row) |

**Objective.** Give an actor a generated item in the right slot, or empty a slot.

**Spec**
1. Item creation: `World.world.items.generateItem(asset, actor.kingdom, actor.getName(), 1, actor)`. `material`: if the game's EquipmentAsset has material variants, map the arg; otherwise reject non-null `material` with `BAD_ARGS "material not supported"` and report.
2. Slot: from the asset's equipment type; replace the existing item (check how the game removes an item from a slot, e.g. `slot.emptySlot()`; report what you used).
3. `aigod_actor_unequip`: `slot` must be one of the slot names returned by `aigod_items_list`.
4. Result: the actor's equipment after the change (same shape as ActorDetail.equipment).

**Acceptance (extra)**: live check equips a sword on a king and the unit window shows it.

---

## g04-actor-orders — Move and attack orders (for champions)

| Field | Value |
|---|---|
| Phase | 4 |
| Role · depth | implementation · 3 |
| Target | Cursor · Grok 4.7 (reasoning_effort=high) |
| Depends on | g02-actor-editor |
| Area | `Orders` |
| Contracts | CONTRACTS.md §2.3 (`aigod_actor_order`) |
| Game API | GAME_API.md §5 (Move, Attack) |

**Objective.** Send one actor to a tile, at a target, or make it stop.

**Spec**
1. `go_to`: tile must exist (`OUT_OF_BOUNDS` otherwise); call `actor.goTo(tile)`. `accepted` = the returned `ExecuteEvent` is a success value (check the enum).
2. `attack`: target must be alive; `actor.setAttackTarget(target)`.
3. `stop`: find how the game cancels the current task (search `cancelAllBeh`, `stopMovement`, `clearTasks` in Actor); report what you used.
4. AI behavior may override orders a few seconds later. Document this in the command `Description`. The hub (r06) re-issues orders; the command does not loop.

**Acceptance (extra)**: live check moves a unit 20 tiles and the human confirms it walks there.

---

## g05-laws-ages — World laws and world ages

| Field | Value |
|---|---|
| Phase | 1 |
| Role · depth | implementation · 2 |
| Target | Cursor · DeepSeek V4.1 Flash (reasoning_effort=high) |
| Depends on | f04-bridge-core, f03-fake-bridge |
| Area | `Laws` (not `World`: an `AiGodBridge.Game.World` namespace would hide the game's `World` class and break the build) |
| Contracts | CONTRACTS.md §2.4 |
| Game API | GAME_API.md §6 |

**Objective.** Read and set world laws, and read and change the world age.

**Spec**
1. `aigod_law_set`: unknown id → `UNKNOWN_ASSET`. Change the value the same way the laws window does (find the click handler in `WorldLawElement` or `WorldLawsWindow`; call the same methods so side effects run). Report the method chain.
2. `aigod_age_set`: `when=next` puts the asset in the next slot; `when=now` puts it in the next slot and calls `startNextAge()`.
3. `aigod_age_get`: `seconds_to_next` from `getTimeTillNextAge()`.

**Acceptance (extra)**: live check toggles `world_law_rebellions` twice (window shows it) and sets `age_chaos` now (the age wheel changes).

---

## g06-diplomacy — Wars, alliances, rebellions

| Field | Value |
|---|---|
| Phase | 1 |
| Role · depth | implementation · 3 |
| Target | Cursor · Grok 4.7 (reasoning_effort=high) |
| Depends on | f04-bridge-core, f03-fake-bridge |
| Area | `Diplomacy` |
| Contracts | CONTRACTS.md §2.5 |
| Game API | GAME_API.md §7, §8 |

**Objective.** Start and end wars, create and dissolve alliances, and make a city rebel.

**Spec**
1. `aigod_war_start`: both kingdoms must exist, be different, be civilized (not in `kingdoms_wild`), and not already at war with each other (`GAME_REJECTED` with a clear message). `type_id` from `AssetManager.war_types_library` (unknown → `UNKNOWN_ASSET`).
2. `aigod_war_end`: map `winner` to `WarWinner` (check enum names).
3. `aigod_alliance_create`: exactly two different kingdoms, neither already in an alliance (else `GAME_REJECTED`).
4. `aigod_city_rebel`: city must have a leader. Start the `rebellion` plot with the leader as author (`tryStartPlot(leader, asset, forced: true)`). If that does not exist or fails, use `DiplomacyHelpersRebellion.startRebellion(leader, plot, false)` as in the game code. Return the new kingdom id when it can be found in the same frame; otherwise null.
5. `aigod_wars_list`: active wars only, paginated.

**Acceptance (extra)**: live check starts a war between two named kingdoms, then ends it; creates and dissolves an alliance; rebels one city.

---

## g07-plots — Plots

| Field | Value |
|---|---|
| Phase | 4 |
| Role · depth | implementation · 3 |
| Target | Cursor · DeepSeek V4.1 Flash (reasoning_effort=max) |
| Depends on | f04-bridge-core |
| Area | `Plots` |
| Contracts | CONTRACTS.md §2.6 |
| Game API | GAME_API.md §8 |

**Objective.** List plot types and active plots, start a plot with a chosen author, and cancel a plot.

**Spec**: `aigod_plot_start` uses `tryStartPlot(author, asset, forced: true)`; false → `GAME_REJECTED "plot could not start"` plus the reason if the game exposes one (check `PlotAsset` checks). `state` and `progress` from the `Plot` object (report the fields used).

**Acceptance (extra)**: live check starts `summon_meteor_rain` with a city leader as author; the plot shows in the plots window.

---

## g08-meta-reads — Religions, cultures, languages, clans, families, family trees

| Field | Value |
|---|---|
| Phase | 4 |
| Role · depth | implementation · 3 |
| Target | Cursor · Grok 4.7 (reasoning_effort=high) |
| Depends on | f04-bridge-core |
| Area | `Meta` (use folder name `MetaObjects` to avoid clashing with f04's `Meta`) |
| Contracts | CONTRACTS.md §2.7 |
| Game API | GAME_API.md §2, §9 |

**Objective.** Generic list/get for every meta object type and a bounded family tree.

**Spec**
1. One `MetaTypeAdapter` per MetaType in `Game/MetaObjects/` mapping to the manager in GAME_API §2 and producing `MetaSummary`. `population`: use the object's unit count method (report the one per type).
2. `aigod_meta_get.extra`: type-specific small facts (kingdom: king_id, capital_city_id, culture/religion/language ids; city: kingdom_id, leader_id; religion/culture/language: founder if available). Max 15 keys.
3. `aigod_family_tree`: walk up through `parent_id_1/2` to `up` generations; walk down by scanning living units whose parent ids are in the current generation, stop at `down` generations or 200 nodes total. `Core/MetaObjects/TreeWalker.cs` does the walk on an abstract `IFamilySource` so it is unit-testable.

**Acceptance (extra)**: TreeWalker tests (cycles impossible but guard anyway, node cap, missing parents).

---

## g09-books — Books

| Field | Value |
|---|---|
| Phase | 4 |
| Role · depth | implementation · 2 |
| Target | Cursor · DeepSeek V4.1 Flash (reasoning_effort=high) |
| Depends on | f04-bridge-core |
| Area | `Books` |
| Contracts | CONTRACTS.md §2.8 |
| Game API | GAME_API.md §9 |

**Objective.** List books, create a book written by a chosen actor, and rename a book.

**Spec**: `aigod_book_create` uses `World.world.books.generateNewBook(actor)`; the actor must be alive and civilized (has a city). Rename via `setName` on the book or its data.

---

## g10-camera-director — Smooth camera

| Field | Value |
|---|---|
| Phase | 2 |
| Role · depth | implementation · 4 |
| Target | Codex · gpt-6.2-sol (reasoningEffort=high) |
| Depends on | f04-bridge-core |
| Area | `CameraWork` (not `Camera`: it would hide `UnityEngine.Camera`) |
| Contracts | CONTRACTS.md §2.9 |
| Game API | GAME_API.md §10 |

**Objective.** Move, zoom, follow and shake the camera smoothly so recordings look directed.

**Spec**
1. `Core/CameraWork/Easing.cs`: `Linear`, `InOutCubic`, `OutCubic`; `Core/CameraWork/Tween.cs`: given start (x, y, zoom), end, duration and easing, returns the state at time t. Tested.
2. `Game/CameraWork/CameraDirector.cs`: a MonoBehaviour added to `ctx.RootObject` by `Game/CameraWork/CameraStartup.cs` (`IAiGodStartup`). Each `LateUpdate` it applies the active tween or follow. It must cooperate with `MoveCamera`: read `MoveCamera.update()` and decide whether to drive `MoveCamera`'s target fields (preferred) or the camera transform. While a tween runs, clear the game's own focus unit. Player input during a tween cancels the tween (check how `MoveCamera` detects input).
3. Tile → world position: use the same conversion the game uses when focusing a tile (find callers of `focusOn(`).
4. `follow`: use `MoveCamera.setFocusUnit(actor)` if it follows smoothly enough; otherwise follow in `LateUpdate` with exponential smoothing (factor in Core, tested).
5. `shake`: offset added after the tween each frame; decays linearly; deterministic noise from a seed (Core, tested).
6. `fit_world`: compute zoom that shows the whole map (from map size and camera aspect).
7. `aigod_camera_get.moving` is true while a tween runs.

**Acceptance (extra)**: Easing/Tween/shake tests; live check: glide across the map in 3 s with no stutter; follow a walking unit for 10 s; shake visible; fit_world shows the whole map.

---

**From g11 (2026-12-04)**: `MoveCamera.focusOnAndFollow` clears `Config.ui_main_hidden`. When a command starts a follow while the clean plate is on, re-apply it (CONTRACTS 2.10). Re-apply it through g11's `UiState.SetMainHidden(true)` (C#) or `aigod_ui_set {main_hidden: true}` (hub), never by writing `Config.ui_main_hidden` directly: g11's clean-plate flag would stay off and the unhide button would come back.

## g11-ui-layers — Clean plate and map layers

| Field | Value |
|---|---|
| Phase | 2 |
| Role · depth | implementation · 3 |
| Target | Codex · gpt-6.2-astra (reasoningEffort=high) |
| Depends on | f04-bridge-core |
| Area | `Ui` |
| Contracts | CONTRACTS.md §2.10 |
| Game API | GAME_API.md §11 |

**Objective.** Hide/show the main UI and toggle map overlay layers for clean footage.

**Spec**
1. `main_hidden` maps to `Config.ui_main_hidden`.
2. Research first: find the map layer toggles (kingdom borders, city zones, culture/religion/language zones, etc.). Choose stable lowercase `layer_id`s (for example `kingdoms`, `cities`, `cultures`, `religions`, `languages`, `clans`, `alliances`). Toggle them the same way the game buttons do.
3. Put the layer table (id → game setting/method) in `Core/Ui/LayerTable.cs` as data and report it so GAME_API.md §11 can be updated by the parent.

**Acceptance (extra)**: live check hides the UI, toggles each layer, restores the original state at the end.

---

## g12-markers — Sigils, labels and speech bubbles on the map

| Field | Value |
|---|---|
| Phase | 2 |
| Role · depth | implementation · 4 |
| Target | Codex · gpt-6.2-sol (reasoningEffort=high) |
| Depends on | f04-bridge-core |
| Area | `Markers` |
| Contracts | CONTRACTS.md §2.11 |
| Game API | GAME_API.md §12 |

**Objective.** Draw temporary god markers on the map: a colored sigil pulse at a point, a text label, or a speech bubble that follows an actor.

**Spec**
1. `Core/Markers/MarkerStore.cs`: add/remove/expire markers, max 64 (oldest removed), ids increasing; fade in 0.2 s, fade out 0.4 s (alpha curve in Core, tested).
2. `Game/Markers/MarkerRenderer.cs`: one screen-space overlay canvas created by `Game/Markers/MarkersStartup.cs` (`IAiGodStartup`) under `ctx.RootObject` (sorting order above the game world, below game windows). Each frame: world → screen conversion, hide markers outside the view. Sigil: a generated ring texture tinted with `color_hex`, pulsing scale. Label: text with outline. Bubble: rounded box (9-slice generated texture) with a tail toward the actor's head; max width 320 px, wraps text.
3. Font: reuse the game's UI font (find one used by `NameplateText` or the tooltip). Report it.
4. Markers must not appear when `Config.ui_main_hidden` is true **only if** they are labels for UI; sigils and bubbles stay visible (they are content). Make this a per-kind flag in Core.

**Acceptance (extra)**: MarkerStore tests; live check shows each kind for 4 s at different zooms; a bubble follows a walking unit.

---

## g13-map-grid — Compact map grid

| Field | Value |
|---|---|
| Phase | 1 |
| Role · depth | implementation · 3 |
| Target | Cursor · Grok 4.7 (reasoning_effort=high) |
| Depends on | f04-bridge-core, f03-fake-bridge |
| Area | `MapGrid` |
| Contracts | CONTRACTS.md §2.12 |
| Game API | GAME_API.md §2 |

**Objective.** Return the map as a small character grid so a model can understand geography in a few hundred tokens.

**Spec**
1. `Core/MapGrid/GridReducer.cs`: input = width, height, cell size and a function `(x, y) → string id`; output = rows and legend (majority per cell, ties by first seen; ≤ 62 legend chars, others `?`; water ids map to `~` and empty/none to `.` before the legend). Tested with synthetic maps.
2. Layers: `terrain` = tile type id (`tile.Type.id` or similar; check upstream `get_tile`), `kingdom` = owning kingdom id of the tile's zone/city (check `tile.zone.city.kingdom`), `biome` = biome id if tiles expose it.
3. Performance: a 512×512 map with cell 8 must finish in < 50 ms on the main thread; sample the cell's 4 corners + center if a full scan is slower (make the sampling mode a Core option, tested).
4. Rows are ordered top to bottom (highest y first) so the text looks like the map.

**Acceptance (extra)**: GridReducer tests; live check prints the grid and the human confirms the shape matches.

---

## g14-kingdom-mutators — Rename and recolor

| Field | Value |
|---|---|
| Phase | 4 |
| Role · depth | implementation · 2 |
| Target | Cursor · DeepSeek V4.1 Flash (reasoning_effort=high) |
| Depends on | f04-bridge-core |
| Area | `Kingdoms` |
| Contracts | CONTRACTS.md §2.13 |
| Game API | GAME_API.md §2, §9 |

**Objective.** Rename kingdoms and cities and change a kingdom's color.

**Spec**: names 1–40 chars. Color: find how `KingdomCustomizeWindow` sets a color (index into `KingdomColorsLibrary`); `color_index` out of range → `BAD_ARGS`. Banners and map colors must refresh (call what the window calls).
