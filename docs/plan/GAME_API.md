# WorldBox game API notes (for AiGodBridge)

Researched on the installed build: WorldBox native Linux, Unity 2022.3.60f1 (Mono), `Assembly-CSharp.dll` decompiled with ILSpy 8.2 on 2026-12-03. Upstream WorldBoxBridge is 0.6.0. Names below are exact. That build was 0.50.0. The build machine (DESKTOP-BQN5VN2, Windows) now runs WorldBox 0.51.2 with experimental mode on, so recheck any name your WP relies on in a fresh decompile. Line numbers are approximate and help you find code in a decompile.

**How to look up more:** decompile once, then grep.
```
export DOTNET_ROOT=$HOME/.dotnet PATH=$HOME/.dotnet:$PATH DOTNET_ROLL_FORWARD=Major
M="/c/Program Files (x86)/Steam/steamapps/common/worldbox/worldbox_Data/Managed"   # Linux: M=$HOME/.local/share/Steam/steamapps/common/worldbox/worldbox_Data/Managed
~/.dotnet/tools/ilspycmd -p -o /tmp/wb-decomp -r "$M" "$M/Assembly-CSharp.dll"
grep -rn "void startWar" /tmp/wb-decomp
```
Put the decompile outside the repo. Never commit decompiled game code.

**Mark every API you use but did not find here** in your report, so this file can be updated.

## 1. Upstream WorldBoxBridge (public API we use)

| Item | Kind | Notes |
|---|---|---|
| `WorldBoxBridge.Commands.ICommand` | public interface | `Name`, `Category` (`CommandCategory` enum), `Description`, `ArgsSchema` (JObject), `RequiresMainThread`, `Task<object?> ExecuteAsync(JObject args, RequestContext ctx, CancellationToken ct)` |
| `WorldBoxBridge.Session.RequestContext` | public readonly struct | caller identity; we ignore it (hub is the only caller) |
| `WorldBoxBridge.Threading.MainThreadDispatcher` | public static | `RunOnMainThreadAsync<T>(...)`, `RunPerFrameOnMainThreadAsync<T>(...)` |
| `WorldBoxBridge.Commands.Action.BridgeRejectionException` | exception → error codes | check its constructor in the upstream source before use |
| Plugin GUID | `"com.fullya99.worldbox-mcp.bridge"` | use in `[BepInDependency]` |
| Registry path (private) | `Plugin._bridge` (HttpBridge) → `HttpBridge._registry` (CommandRegistry) → `Register(ICommand)` | reflection, only in `src/Game/UpstreamRegistryHook.cs` (D-01) |

Upstream source vs the offline docs (checked in the h01 and f03 reviews): `GET /health` returns the success envelope `{ok, result:{ok, mod_version, worldbox_version, unity_version, tick, ...}, tick}` (HttpBridge.cs, HealthCommand.cs at ec3dbab), not the flat body that docs/upstream/worldbox-mcp/protocol.md shows; hub clients return the inner `result`. `BUSY` is described in the docs but does not appear in the ec3dbab source; the hub still retries it as the spec says.

Load order (checked in the f04 review): upstream assigns `_bridge` synchronously in its own `Awake` (`Plugin.cs:94`) and BepInEx runs a hard dependency's `Awake` first, so AiGodBridge can hook the registry in its `Awake`. Upstream notes that its plugin MonoBehaviour is destroyed shortly after `Awake` on this game (`Plugin.cs:110`), so compare that instance with `ReferenceEquals`, not Unity's `==`. MonoBehaviours created from a plugin's `Awake` may also be destroyed (upstream `MainThreadDispatcher.cs`); AiGodBridge's startup root uses `HideFlags.HideAndDontSave` and must be proven alive live (LIVE_TESTS.md f04) before g10 or g12 rely on it.

If `RequiresMainThread` is `true`, upstream runs `ExecuteAsync` on the main thread. Do not `await` inside such a command (see the long remark in upstream `ICommand.cs`). Write one synchronous body and return `Task.FromResult(...)`.

Upstream source: https://github.com/fullya99/worldbox-mcp (MIT). Read `mod/src/WorldBoxBridge/Commands/Read/ListKingdomsCommand.cs` as a worked example of a command.

## 2. World access

| Need | API |
|---|---|
| The world | `World.world` (static `MapBox`), also `MapBox.instance` |
| Tile | `World.world.GetTile(int x, int y)` → `WorldTile` (null when out of bounds) |
| Map size | `MapBox.width`, `MapBox.height` (check field names; upstream `WorldAccess.cs` reads them) |
| Current game time | `World.world.getCurWorldTime()` (double); `World.world.map_stats.world_time` |
| Year | `Date.getCurrentYear()`; `Date.getYear(double timestamp)` |
| Paused | `Config.paused` (static; upstream `pause`/`resume` write it as a property). This is the explicit pause; upstream `get_world_state.paused` also counts open windows |
| Boot | No main menu: boot runs `MapBox.startTheGame(pForceGenerate: true)` (`SmoothLoader.cs:128`); the main scene loads with `SceneManager.LoadSceneAsync("World")` (`LoadingScreen.cs:237`). `Config.game_loaded` is true once the game is up |
| World loading | `Config.worldLoading` (static bool, `SmoothLoader.isLoading()`); upstream `WorldAccess.IsWorldLoading` (`WorldAccess.cs:123-134`), surfaced as `get_ui_state.world_loading` |
| Speed | `Config.time_scale_asset` (static field), then `.id` (string); upstream `GameSpeedAccess.CurrentSpeedId` (`GameSpeedAccess.cs:42-56`) |
| Current age id | `World.world.era_manager.getCurrentAge().id` (compiles against 0.51.2; not used by upstream). Guard `era_manager` for null |
| Game version | `UnityEngine.Application.version` (upstream `Plugin.cs`, passed to `VersionDetector.Detect`) |
| Managers (fields on `MapBox`) | `units` (ActorManager), `kingdoms`, `kingdoms_wild`, `cities`, `wars`, `plots`, `alliances`, `clans`, `cultures`, `books`, `subspecies`, `religions`, `languages`, `families`, `armies`, `items` (ItemManager), `diplomacy` (DiplomacyManager), `buildings`; internal: `era_manager` (WorldAgeManager), `world_laws` (WorldLaws), `nameplate_manager`, `save_manager`, `map_stats` |
| Object by id | every manager inherits `SystemManager<T,D>.get(long id)` → object or null |
| Iterate | managers implement `IEnumerable<T>` (`foreach (var k in World.world.kingdoms)`) |

## 3. Chronicle (g01)

- Every log entry calls the extension method `WorldLogMessageExtensions.add(this WorldLogMessage msg)` (static class `WorldLogMessageExtensions`). It calls `HistoryHud.instance.newHistory(msg)` and `DBInserter.insertLog(msg)`. **Hook this method with a Harmony postfix.**
- `WorldLogMessage` properties: `asset_id`, `timestamp` (int), `special1..3`, `color_special_1..3`, `unit_id` (long, -1 = none), `kingdom_id` (long, -1 = none), `x`, `y` (int?, null when the message has no place; only the derived `location` uses -1), `location` (Vector2). World loaded: generation (`MapBox.cs:1073`) and save loading (`SaveManager.cs:1063`) both call `MapBox.finishMakingWorld()`; g01 postfixes it.
- `WorldLog` (static helpers `logNewKing`, `logKingDead`, `logNewWar`, …) creates messages; you do not need to patch them.
- Asset ids (`WorldLogLibrary`): `king_new king_left king_fled_capital king_fled_city king_dead king_killed favorite_dead favorite_killed city_new log_city_revolted diplomacy_war_ended diplomacy_war_started total_war_started alliance_new alliance_dissolved kingdom_new kingdom_destroyed kingdom_shattered kingdom_fractured kingdom_royal_clan_new kingdom_royal_clan_changed kingdom_royal_clan_dead city_destroyed worldlog_disaster_tornado worldlog_disaster_meteorite worldlog_disaster_hellspawn worldlog_disaster_earthquake worldlog_disaster_greg_abominations worldlog_disaster_ice_ones worldlog_disaster_sudden_snowman worldlog_disaster_garden_surprise worldlog_disaster_dragon_from_farlands worldlog_disaster_bandits worldlog_disaster_alien_invasion worldlog_disaster_biomass worldlog_disaster_tumor worldlog_disaster_heatwave worldlog_disaster_evil_mage worldlog_disaster_underground_necromancer worldlog_disaster_mad_thoughts` (ignore `auto_tester`).
- The postfix runs on the main thread. Copy the fields into a plain struct and push it into a lock-protected ring buffer (`src/Core/EventRing.cs`). Do no other work there.

## 4. Stats database (h12, read by Python)

- File: `~/AppData/LocalLow/mkarpenko/WorldBox/stats.s3db` (SQLite; on Linux `~/.config/unity3d/mkarpenko/WorldBox/stats.s3db`). `DBManager` deletes and replaces it when a world loads (`loadDBFrom`), so always open a **copy**.
- Tables: `<Meta>Yearly<N>` for Meta in `World Kingdom City Clan Culture Family Language Religion Subspecies War Army Alliance` and N in `1 5 10 50 100 500 1000 5000 10000` (rows every N years). Plus `WorldLogMessage` and `KingdomData`.
- Common columns: `id` (meta id), `timestamp` (game time; convert with the `Date.getYear` formula), then counters. Examples: KingdomYearly has `population adults children boats army sick hungry starving happy kills deaths births joined left moved migrated territory buildings homeless housed food families males females cities renown …`; WarYearly has `population_attackers population_defenders army_attackers army_defenders deaths_attackers deaths_defenders …`.
- Year formula (from `Date.cs`, exact): `year0 = int(t / 60.0)`, `year = year0 + 1`; `month = int((t - year0 * 60) / 5) + 1` (12 months of 5 game-seconds; 60 game-seconds per year). Port it exactly in h12 and test it.
- Writes are batched (`DBInserter`), so the newest year can lag by a few seconds.

## 5. Actors (g02, g03, g04)

| Need | API |
|---|---|
| Find | `World.world.units.get(id)` |
| Name | `actor.getName()`; set: `actor.data.setName(string)` (on `NanoObject`/data — verify which object has `setName(string pName, bool pTrack=true)`) |
| Traits | `actor.addTrait(string id, bool pRemoveOpposites=false)` → bool; `actor.removeTrait(string id)`; `actor.hasTrait(string id)`; `actor.clearTraits()` |
| Trait catalogs | `AssetManager.traits` (actor), `culture_traits`, `religion_traits`, `kingdoms_traits`, `clan_traits`, `language_traits`, `subspecies_traits` (each has `.list`) |
| Favorite | `actor.isFavorite()`, `actor.switchFavorite()` |
| Parents | `actor.data.parent_id_1`, `parent_id_2` (long, -1 = none) |
| Links | `actor.kingdom`, `actor.city`, `actor.clan`, `actor.culture` (+ check `religion`, `language`, `family`, `subspecies` fields) |
| Equipment | `actor.equipment` (`ActorEquipment`, enumerable of `ActorEquipmentSlot`). Create: `World.world.items.generateItem(EquipmentAsset asset, Kingdom k=null, string who=null, int tries=1, Actor a=null, ...)`. Put on: `actor.equipment.setItem(item, actor)` (public; it takes the old item off and calls `setStatsDirty`; `ActorEquipmentSlot.setItem` is internal). `actor.equipment` is null unless `asset.use_items`: guard with `actor.canEditEquipment()`, `actor.hasEquipment()` and `actor.asset.canEditItem(asset)` (as `EquipmentEditor.OnEnable` does). `ActorEquipment.getSlot(EquipmentType)` (all six types present); `ActorEquipmentSlot.takeAwayItem()` (no-op on an empty slot) then `actor.setStatsDirty()`. `EquipmentType` order: Weapon, Helmet, Armor, Boots, Ring, Amulet; enumerating `ActorEquipment` yields helmet, armor, weapon, boots, ring, amulet (empty slots skipped). `generateItem(asset, kingdom=null, who=null, tries=1, actor=null, fakeYear=0, byPlayer=false)`: a null kingdom is fine. Catalog: `AssetManager.items.getSimple(id)` (null when unknown); editor items have `ItemAsset.show_in_meta_editor` (default true). The editor refuses to replace a cursed slot (`canChangeSlot()`) and adds a `divine_rune` mod; g03 does neither. 0.51.2 has no material variants. Checked by g03 Sonnet review against the 0.51.2 decompile |
| Move (g04, verified 0.51.2) | `actor.stopSleeping()`, `actor.cancelAllBeh()`, `actor.stopMovement()`, then `actor.goTo(WorldTile pTile, bool pPathOnWater=false, bool pWalkOnBlocks=false, bool pWalkOnLava=false, int pLimitPathfindingRegions=0)` → `ai.ExecuteEvent` (`True` = walk started; `False` = no path; `Continue` = not started). `goTo` sets the tile target, then `ActorMove.goTo`. Same steps as the player order `PlayerControl.tryToMoveSelectedUnit`, which also adds the `strange_urge` status (100 s; the unit ignores enemies) and `clearWait()`; g04 skips `strange_urge` |
| Attack (g04) | `actor.cancelAllBeh()`, `actor.addAggro(Actor target)`, `actor.startFightingWith(BaseSimObject target)` (the player fight order). `actor.setAttackTarget(BaseSimObject)` only sets `attack_target` for the next enemy check |
| Stop (g04) | `actor.cancelAllBeh()` (`ai.clearBeh`, `setTaskBehFinished`, `endJob`, `clearTasks()`: exits a building, clears attack and tile targets, stops movement), then `actor.stopMovement()` (clears path and tile target; ends `strange_urge`) |
| Tiles | `World.world.GetTile(x, y)` returns null out of bounds; `MapBox.width`, `MapBox.height` are static ints |
| Built-in possession | `ControllableUnit` (player mouse/keyboard control). **Not used**: it reads human input. |

## 6. World laws and ages (g05)

- Laws: `World.world.world_laws` (`WorldLaws`): `list`, `dict` (`Dictionary<string, PlayerOptionData>`), `isEnabled(string id)`. Set by changing the `PlayerOptionData` value (check its `boolVal` field) and then calling whatever the laws window calls on toggle (see `WorldLawElement` click handler). Catalog: `AssetManager.world_laws_library`. Ids start with `world_law_` (e.g. `world_law_diplomacy`, `world_law_rebellions`, `world_law_old_age`, `world_law_hunger`, `world_law_kingdom_expansion`, `world_law_disasters_nature`, `world_law_civ_army`, …).
- Ages: `World.world.era_manager` (`WorldAgeManager`): `getCurrentAge()`, `getNextAge()`, `getTimeTillNextAge()`, `isPaused()`, `togglePlay(bool)`, `startNextAge(float progress=0)`, `setAgeToSlot(WorldAgeAsset, int slot)`, `getCurrentSlotIndex()`, `getNextSlotIndex()`, `setCurrentSlotIndex(int, float)`. Catalog: `AssetManager.era_library`. Ids: `age_hope age_sun age_dark age_tears age_moon age_chaos age_wonders age_ice age_ash age_despair age_unknown`.
- To set "now": put the asset in the next slot, then `startNextAge()`. To set "next": `setAgeToSlot(asset, getNextSlotIndex())`.

## 7. Diplomacy (g06)

| Need | API |
|---|---|
| Start war | `World.world.diplomacy.startWar(Kingdom attacker, Kingdom defender, WarTypeAsset type, bool pLog=true)` (internal; publicized) |
| End war | `World.world.wars.endWar(War war, WarWinner winner = WarWinner.Nobody)` |
| War types | `AssetManager.war_types_library` |
| Alliance | `World.world.alliances.newAlliance(Kingdom a, Kingdom b)`, `dissolveAlliance(Alliance)`; `alliance.join(Kingdom, bool recalc=true, bool force=false)`, `alliance.leave(Kingdom)` |
| Rebellion | `DiplomacyHelpersRebellion.startRebellion(Actor leader, Plot plot, bool checkHappiness)`. Simplest route: start the `rebellion` plot with the city leader as author (see §8). |

## 8. Plots (g07)

- `World.world.plots` (`PlotManager`): `tryStartPlot(Actor author, PlotAsset asset, bool forced=true)`, `newPlot(Actor, PlotAsset, bool forced)`, `cancelPlot(Plot)`.
- Catalog: `AssetManager.plots_library`. Ids: `rebellion new_war alliance_create alliance_join alliance_destroy attacker_stop_war new_book new_language new_religion new_culture clan_ascension culture_divide religion_schism language_divergence summon_meteor_rain summon_earthquake summon_thunderstorm summon_stormfront summon_hellstorm summon_demons summon_angles summon_skeletons summon_living_plants big_cast_coffee big_cast_bubble_shield big_cast_madness big_cast_slowness cause_rebellion`.
- As built (g07, merged): `World.world.plots.get(long id)` and enumeration; `Plot.data` (`PlotData.id`, `founder_id` long default -1, `plot_type_id`, `progress_current`), `getID()`, `getAsset()`, `getState()` (`PlotState` Active 0, Finished 1, Cancelled 2), `isActive()`, `getProgress()`, `getProgressMax()` (`PlotAsset.progress_needed`, default 60). `PlotAsset.group_id`, `canBeDoneByRole(Actor)`, `check_can_be_forced` (nullable delegate; throws on an actor without kingdom or city), `isAllowedByWorldLaws()` (diplomacy and rebellion laws), `try_to_start_advanced`; `isTemplateAsset()` (Asset.cs). `Actor.plot`, `hasPlot()`.
- Behaviour: `tryStartPlot` gates nothing on the plain path; the editor (`PlotsEditor.addAugmentation`) checks role and force first, and the bridge also applies world laws (CONTRACTS 2.6). An advanced starter can return true and create nothing. `attacker_stop_war` can `setPlot` onto another founder's plot. `checkForgottenPlots` cancels a plot whose author died.

## 9. Meta objects, families, books (g08, g09)

- Each manager in §2 holds objects with `id`, `name`/`getName()`, `data` (has `created_time`), and usually `countUnits()` or similar for population (check per type).
- Kingdom: `kingdom.culture`, `.language`, `.religion`, `getReligion()`, `getColor()`, `location`.
- Families: `World.world.families`; family tree comes from actor `parent_id_1/2` (walk up with `units.get`; walking down needs a scan of living units, limit it).
- Books: `World.world.books` (`BookManager`): `generateNewBook(Actor)`, `newBook(Actor)`, `copyBook`, `burnBook`. `BookData` fields: `book_type`, `author_name`, `author_clan_name`, `author_kingdom_name`, `author_city_name`, `language_name`, `culture_name`, `religion_name`, `times_read`. No text field.
- Book create (g09, merged): `BookManager.generateNewBook(Actor)` returns null when `City.getBuildingWithBookSlot()` is null or `getPossibleBookType` finds no eligible type, and throws when the actor has no city (the mod checks first). `Book.newBook` dereferences the author's `language` and `culture`. Type eligibility is `BookTypeAsset.requirement_check` (12 types; most need `kingdom.hasKing()` with a clan and a leader; family stories need `Actor.hasFamily`). Slots: `Building.hasFreeBookSlot`, `Building.addBook`, `StorageBooks.list_books` (libraries 5, halls 3). The game bumps `booksWritten`, the author's happiness and the building's storage itself. Extra `BookData` fields: `author_id`, `author_*_id`, `language_id`, `culture_id`, `religion_id`, `custom_name`, `past_names`.
- Book shelves: `IBooksWindow` is implemented by the City, Culture, Language and Religion windows (not Kingdom). `Book.newBook` marks `Culture.books` and `Language.books` dirty at once; `City.getBooks()` reads `City._cached_book_ids`, rebuilt only when buildings are relisted (CONTRACTS 2.8). `BookManager.burnBook` exists; no bridge command exposes it.
- Rename (g09, g14): `NanoObject.setName(string, bool pTrack)` with `data.custom_name = true`, as `WindowMetaGeneric.onNameChange` does (`KingdomWindow.onNameChange`, `CityWindow.onNameChange` add their own refreshes). `isRekt()` (NanoObjectExtensions) guards dead objects. Kingdom rename also calls `Army.onKingdomNameChange()` for armies where `army.getKingdom() == kingdom` (`getKingdom()` does not throw in 0.51.2) and rewrites cached names: `WarData.started_by_kingdom_*`, `AllianceData.founder_kingdom_*`, `ReligionData`/`CultureData`/`LanguageData.creator_kingdom_*` and `creator_city_*`, `ClanData`/`FamilyData.founder_kingdom_*` and `founder_city_*`, `BookData.author_kingdom_*` and `author_city_*`, `ItemData.creator_kingdom_id` and `from`.
- Kingdom color (g14, merged): `AssetManager.kingdom_colors_library` (`ColorLibrary.list`); `Kingdom.updateColor(ColorAsset)` returns bool (calls `MetaObject.updateColor`); `MetaObjectData.setColorID(int)` / `color_id`; redraw zones with `MapBox.zone_calculator` (internal) `.dirtyAndClear()`. Banners follow `BannerGeneric.updateColor`. `Kingdom.wild` and `Kingdom.isCiv()` separate wild kingdoms.

### Religion and temples (g15)

- In WorldBox 0.51.2, `BuildingLibrary` sets `Building.asset.type` to `"type_temple"` for `temple_human`. The orc, elf and dwarf temples, and the styled temples `initBuildingsFromArchitectures` clones from a template (for example `order_temple`), inherit it.
- Attribute each temple to the living religion returned by its living owner's `Building.getCity().getReligion()`. Cities store their own `City.religion`, and `ReligionManager.updateDirtyCities()` groups cities by that field. A city without a living religion adds no temples to any religion. Kingdom counts use `Kingdom.getReligion()` independently.
- Require `Building.isAlive()`, `Building.isNormal()` (its `BuildingData.state` is `BuildingState.Normal`, which excludes ruins and removed buildings), and a false `Building.isUnderConstruction()` (the game's construction flag).

## 10. Camera (g10)

- `MoveCamera.instance` (internal static). Instance methods: `focusOn(Vector3 pos)`, `focusOn(pos, Action reached, Action cancelled)`, `focusOnAndFollow(Actor, Action, Action)`, `forceZoom(float)`, `setTargetZoom(float)`, `getTargetZoom()`. Static: `setFocusUnit(Actor)`, `getFocusUnit()`, `clearFocusUnitOnly()`, `hasFocusUnit()`.
- Smooth moves: write our own tween (a MonoBehaviour created by the plugin) that sets the camera transform position and zoom each frame, with the easing math in `src/Core/Easing.cs`. Read `MoveCamera.update()` first to avoid fighting it (it also moves the camera); disable its follow while tweening.
- Tile → world position: check how `focusOn` is called from tile code (search `focusOn(` callers); tiles have a `posV3` or similar.
- As built (g10, merged): `CameraDirector` (plugin MonoBehaviour) owns tweens, follow and shake. Harmony prefixes on the 8 `MoveCamera` input/focus methods in 0.51.2 (`focusOn` x2, `focusOnAndFollow`, static `move`, `zoomIn`, `zoomOut`, `zoomInWheel`, `zoomOutWheel` taking `HotkeyAsset`) cancel scripted motion on player input; startup warns if the count changes. Scripted motion also yields while `ControllableUnit.isControllingUnit()` (public static; `ControllableUnit.cs:58`) is true. A stale `MoveCamera.camera_drag_run` can cancel motion while controls are locked.
- `MoveCamera.orthographic_size_max` starts at 130 and is recomputed as `(int)(1.1 * map width or height)`; zoom is clamped to it (`MoveCamera.cs:150-161`). Fit-world zoom can exceed it below aspect ~0.48; the game clamps it back.
- Follow by id: pooled `Actor` objects are revived with new ids, so a follow stores `getID()` and ends when `!isAlive()` or the id changes.

## 11. UI (g11)

- Clean plate: `Config.ui_main_hidden` (bool). The `H` hotkey flips it (`HotkeyLibrary.hide_ui`).
- Map layers (kingdom borders, city zones, etc.): **not researched yet.** g11 starts with a research step: find the map-mode toggles (search `MetaZoneDrawAction`, `PlayerConfig` options like `map_kingdom_layer`, and the zone toggle buttons) and document the layer ids here.

### Native window stats rows (x20 research, 0.51.2 Windows decompile, 2026-12-06)

- `KingdomWindow : WindowMetaGeneric<Kingdom, KingdomData>` (window id `"kingdom"`) and `ReligionWindow : WindowMetaGeneric<Religion, ReligionData>` (id `"religion"`). Each has a concrete `internal override void showStatsRows()` (non-generic, not inlined; called by `StatsRowsContainer.showStats()` through virtual dispatch). Postfix these, not the generic base. `ReligionWindow.showStatsRows` already adds a `"deity"` row with value `"??"`; keep it.
- The shown object: `__instance.getMetaObject()` (public, `WindowMetaGeneric`), backed by `SelectedMetas.selected_kingdom` / `.selected_religion`. Ids: `CoreSystemObject<TData>.getID()` returns `long data.id`. Guard null, dead (`isRekt()`) and loading states in the postfix.
- Add a row: `StatsWindow.showStatRow(string pKey, object pValue, string pColor = null, ..., bool pLocalize = ...)` (use the long overload with `pLocalize: false` for a literal caption). Rows come from `StatsWindow.stats_rows_container` (`"content_stats"`, a `StatsRowsContainer` with an `ObjectPoolGenericMono<KeyValueField>` of `"ui/KeyValueFieldStats"`); `KeyValueField.name_text`, `.value` (`UnityEngine.UI.Text`), `.icon` (`Image`). Rows are pooled and rebuilt; never keep a `KeyValueField` across a refresh.
- `LocalizedTextManager.getText()` returns an unknown key verbatim but logs a missing-locale error on the first miss; `pLocalize: false` avoids that. Keys containing `_placeholder` give empty text.
- Refresh: `StatsRowsContainer.OnEnable()` calls `showStats()` (rows reveal one per frame); `OnDisable()` returns rows to the pool. To rebuild an open window: `ScrollWindow.getCurrentWindow()`, check `screen_id` and `stats_rows_container.isActiveAndEnabled`, then `StatsWindow.updateStatsRows()` (toggles only `content_stats`). Do not call `showStatsRows()` directly (it appends). `updateStats()` only refreshes cached `IRefreshElement`s.
- As built (x20): the plugin finds the stats component of the open window with Unity's `Component.TryGetComponent<StatsWindow>()` on the `ScrollWindow` (vanilla `MetaSwitchManager` does the same with `GetComponent<StatsWindow>`).
- World lifetime: `MapBox.clearWorld()` runs for a new world, a save load (`addClearWorld()`) and the menu; prefix it to drop world-scoped state. Fresh `MapStats` restarts kingdom and religion id counters at 1, so ids repeat across worlds; `SystemManager<TObject, TData>` recycles objects and keeps saved ids on load.
- Also found (not used by x20): `CityWindow.showStatsRows()` (`getMetaObject().kingdom`), `UnitWindow.showStatsRows()` (`UnitWindow.actor` = `SelectedUnit.unit`); tooltips via private `TooltipLibrary.showKingdom(Tooltip, string pType, TooltipData)` / `showReligion(...)` (`pType` `"kingdom"`, `"kingdom_diplo"`; `"kingdom_dead"` is separate) and `Tooltip.addLineText(..., pLocalize: false, pLimitValue)` (default limit 21); custom windows via `ScrollWindow.showWindow(string id, ...)` need a `WindowLibrary` asset and a `"windows/" + id` prefab; `PowerButton.type = PowerButtonType.Window` with `open_window_id`.

## 12. Markers and name tags (g12)

- The game has `NameplateManager` (internal, `World.world.nameplate_manager`) for kingdom/city name plates. Do not reuse it for god markers; it is rebuilt every frame from game data.
- Plan: our own world-space canvas (Unity `Canvas` in `RenderMode.WorldSpace`, or screen-space with world→screen conversion each frame) owned by AiGodBridge. Text via `UnityEngine.UI.Text` with the game's font (find a font asset used by `NameplateText`). Sigil = colored sprite (generate a circle texture at runtime).
- As built (g12, merged): a screen-space overlay canvas created by an IAiGodStartup, bound to `CanvasMain.instance.canvas_windows` / `canvas_ui` (public `Canvas`, CanvasMain.cs:11,13) and re-bound when the canvas, render mode or `worldCamera` changes; world-to-screen uses the camera's `pixelRect`. Font: `LocalizedTextManager.current_font` (static; wait for internal `.initiated`). Labels hide while `Config.ui_main_hidden` (static bool, Config.cs:27); sigils and bubbles stay.
- Bubble anchors: `World.world.units.get(id)`, `Actor.isAlive()`, `Actor.getHeadOffsetPositionForFunRendering()` (Actor.cs:4703), `BaseSimObject.cur_transform_position` (internal Vector3, BaseSimObject.cs:41).
- Removing units: `MapAction.removeLifeFromTile` (MapAction.cs:495-510, used by `life_eraser`) spares actors with `created_time_unscaled >= PlayerControl.click_started_at`; the game refreshes `click_started_at` (PlayerControl.cs:248) every frame only while a hold-action power is selected over the map with the mouse up. Units spawned by a bridge call after that survive the eraser until the operator selects a brush power again.

## 13. Saves (h11 uses upstream; listed for reference)

- Upstream `save_world {folder}` / `load_world {folder}` already work and resolve names under `saves/`.
- Game API: `SaveManager.saveWorldToDirectory(string folder, bool compress=true, bool checkFolder=true)`, `SaveManager.saveMapData(...)`, `save_manager.loadWorld(string path, bool workshop=false)`.
- A save folder includes the stats DB (`DBManager.loadDBFrom` copies it back on load).

## 14. Unlocks (done: UnlockEverything plugin)

`DebugConfig.setOption(DebugOption.UnlockAllTraits|UnlockAllEquipment|UnlockAllGenes|UnlockAllActors|UnlockAllPlots, true)`; premium via `Config.hasPremium`. See `mods/UnlockEverything/UnlockEverythingPlugin.cs`.
