# E0 — Foundation

## Epic context

These WPs create the skeleton every other WP builds on. f01 runs alone first. After it, f02 and f04 can run in parallel.

Shared interfaces defined here and used by later epics:

**Live check module** (`hub/livecheck/checks/<wp>.py`). The runner (`aigod livecheck`) is built in h01. A check module contains:
```python
WP_ID = "g01"                       # matches the WP id prefix
TITLE = "Chronicle hook"
async def run(bridge, ask) -> list[tuple[str, bool, str]]:
    """bridge: aigod.contracts.ports.BridgePort. ask(question) -> bool asks the human (y/n).
    Return (step_name, passed, detail) per step."""
```

**Fake bridge handler module** (`hub/tests/fakes/handlers/<name>.py`):
```python
HANDLERS = {"aigod_events_since": handle_events_since}   # name -> fn(world: FakeWorld, args: dict) -> dict
SCHEMAS = {"aigod_events_since": {...}}                   # optional JSON schema per command
```
A handler raises `FakeBridgeError(code, message)` for errors.

---

## f01-scaffold — Repository skeleton

| Field | Value |
|---|---|
| Phase | 0 |
| Role · depth | implementation · 2 |
| Target | Cursor · DeepSeek V4.1 Flash (reasoning_effort=high) |
| Depends on | – |
| Read | AGENTS.md, ARCHITECTURE.md §3 and §7, CONTRACTS.md §9 |

**Objective.** Create the empty project structure, build files and default configs so later WPs only add files.

**Write scope**
- `Makefile`, `.gitignore`
- `config/hub.toml`, `config/gods.example.toml`, `config/balance.toml`, `config/importance.toml`, `config/scenarios/.gitkeep`
- `hub/pyproject.toml`, `hub/uv.lock`, `hub/README.md`, `hub/src/aigod/**/__init__.py` (one empty package per row of ARCHITECTURE.md §3), `hub/tests/conftest.py`, `hub/tests/test_smoke.py`, `hub/tests/fakes/__init__.py`, `hub/tests/fakes/handlers/__init__.py`, `hub/livecheck/__init__.py`, `hub/livecheck/checks/__init__.py`
- `hub/src/aigod/core/cli.py` (only a stub `main()` with `--help` and `--version`)
- `mods/AiGodBridge/AiGodBridge.csproj`, `mods/AiGodBridge/src/Core/.gitkeep`, `mods/AiGodBridge/src/Commands/.gitkeep`, `mods/AiGodBridge/src/Game/.gitkeep`
- `mods/AiGodBridge/tests/AiGodBridge.Tests/AiGodBridge.Tests.csproj`, `mods/AiGodBridge/tests/AiGodBridge.Tests/SmokeTests.cs`
- `overlay/shared/.gitkeep`, `overlay/overlay/.gitkeep`, `overlay/dashboard/.gitkeep`, `overlay/tree/.gitkeep`

**Spec**
1. `.gitignore`: keep the existing `bin/` and `obj/` lines. Add `episodes/`, `data/`, `config/gods.toml`, `.env`, `*.s3db`, `hub/.venv/`, `__pycache__/`, `.pytest_cache/`, `.ruff_cache/`, `hub/schemas/` is **not** ignored.
2. `hub/pyproject.toml`:
   - `name = "aigod"`, `requires-python = ">=3.12"`, src layout, script `aigod = "aigod.core.cli:main"`.
   - Core dependencies: `mcp>=2.0,<3`, `worldbox-mcp==0.6.0`, `httpx>=0.27`, `pydantic>=2.7`, `starlette>=0.40`, `uvicorn>=0.30`, `websockets>=13`, `pillow>=10`.
   - `[dependency-groups] dev`: `pytest>=8`, `pytest-asyncio>=0.24`, `ruff>=0.6`, `respx>=0.21`.
   - Extras: `tts = ["kokoro>=0.9", "soundfile>=0.12", "piper-tts>=1.2"]`, `stt = ["faster-whisper>=1.0"]`, `obs = ["obsws-python>=1.7"]`, `images = ["openai>=1.40"]`, `llm = ["openai>=1.40", "anthropic>=0.40", "google-genai>=0.3"]`, `video = ["opentimelineio>=0.17"]`, `audience = ["twitchio>=2.10", "pytchat>=0.5"]`.
   - Ruff: line length 100, target py312, rules `E,F,I,UP,B,ASYNC`. Pytest: `asyncio_mode = "auto"`, `testpaths = ["tests"]`.
   - Run `uv lock` and commit `hub/uv.lock`. If an extra fails to resolve, drop only that package, keep the extra name, and report it.
3. `config/*.toml`: copy the content of CONTRACTS.md §9.1 (hub.toml), §9.2 (gods.example.toml, with two gods `ignis` and `mira` and one `director`), §9.3 (balance.toml). `importance.toml`: one `[importance]` table with every WorldLog id from GAME_API.md §3 and every hub type from CONTRACTS.md §3.2, values from CONTRACTS.md §3.4 (default 30 where not listed), plus the `[attribution]` table from §3.3.
4. `mods/AiGodBridge/AiGodBridge.csproj`: model it on `mods/UnlockEverything/UnlockEverything.csproj`, plus:
   - `TargetFramework net472`, `LangVersion 10`, `Nullable enable`, `AssemblyName AiGodBridge`, `RootNamespace AiGodBridge`.
   - `PackageReference BepInEx.AssemblyPublicizer.MSBuild` (latest 0.4.x) with `PrivateAssets=all`; `Assembly-CSharp` reference with `Publicize="true"`.
   - References (all `Private=false`): `Assembly-CSharp`, `UnityEngine`, `UnityEngine.CoreModule`, `UnityEngine.UI`, `UnityEngine.UIModule`, `UnityEngine.TextRenderingModule`, `UnityEngine.ImageConversionModule`, `UnityEngine.IMGUIModule` (from `worldbox_Data/Managed`), `Newtonsoft.Json` (from `worldbox_Data/Managed`), `BepInEx`, `0Harmony` (from `BepInEx/core`), `WorldBoxBridge` (from `BepInEx/plugins/WorldBoxBridge.dll`).
   - `WorldBoxDir` defaults per OS (x02): Windows `C:\Program Files (x86)\Steam\steamapps\common\worldbox`, Linux `$(HOME)/.local/share/Steam/steamapps/common/worldbox`. Keep the `-p:WorldBoxDir=` override.
   - Compile items: `src/**/*.cs`. The same deploy target as UnlockEverything.
5. Test project: `net8.0`, xunit + FluentAssertions; compiles `../../src/Core/**/*.cs` as linked files; no game or Unity references. `SmokeTests.cs` has one passing test.
6. `Makefile` (bash; sets `DOTNET_ROOT=$(HOME)/.dotnet` and adds it to `PATH`):
   - `check: check-py check-cs`
   - `check-py`: `cd hub && uv sync && uv run ruff check . && uv run ruff format --check . && uv run pytest -q`
   - `check-cs`: `dotnet build mods/AiGodBridge -c Release && dotnet test mods/AiGodBridge/tests/AiGodBridge.Tests -c Release`
   - `schemas`: `cd hub && uv run python -m aigod.contracts.export_schemas` (target exists now; the module comes in f02)
7. `cli.py`: `aigod --version` prints the package version; `aigod --help` lists no commands yet. Use `argparse` with subparsers so later WPs add subcommands by dropping modules into `aigod/core/commands/` (each defines `register(subparsers)`); write that discovery now.

**Acceptance**
- `make check` passes.
- `cd hub && uv run aigod --version` prints `0.1.0`.
- `dotnet build mods/AiGodBridge -c Release` produces `AiGodBridge.dll` (no plugin class yet is fine).
- Every package in ARCHITECTURE.md §3 exists as an importable module (`test_smoke.py` imports them all).

**Commands**: `make check`, `cd hub && uv run aigod --version`.

**Out of scope**: any real logic, contracts, the plugin class.

---

## f02-contracts — Shared data contracts

| Field | Value |
|---|---|
| Phase | 0 |
| Role · depth | implementation · 3 |
| Target | Cursor · Grok 4.7 (reasoning_effort=high) |
| Depends on | f01-scaffold |
| Read | CONTRACTS.md (all), DECISIONS D-15 |

**Objective.** Implement every shape in CONTRACTS.md as pydantic v2 models with validation, JSON-schema export and tests.

**Write scope**: `hub/src/aigod/contracts/**`, `hub/tests/contracts/**`, `hub/tests/fixtures/contracts/**`, `hub/schemas/**`.

**Spec**
1. Modules: `common.py` (ids, regex constraints, `Emotion`, `Role`, `MetaType`, time helpers), `bridge.py` (§2 result shapes: `RawEvent`, `EventsPage`, `ActorDetail`, `MetaSummary`, `FamilyTree`, …), `events.py` (§3), `logs.py` (§4), `studio.py` (§5), `rules.py` (§6 incl. a recursive `Predicate` discriminated union), `errors.py` (§8.3: `HubErrorCode` enum, `HubError(Exception)` with `code`, `message`, `detail: dict`), `config.py` (§9 models: `HubConfig`, `GodConfig`, `GodsFile`, `BalanceConfig`, `ImportanceConfig`, `ScenarioConfig`; parsing only, no file IO), `overlay.py` (§11 discriminated union on `type`), `api.py` (§12 request/response bodies), `ports.py` (§7 `typing.Protocol`s, `runtime_checkable`).
2. All models: `model_config = ConfigDict(extra="forbid")` except `params`/`extra`/`args` dict fields.
3. `export_schemas.py`: writes one JSON schema per top-level model to `hub/schemas/<Model>.json`, sorted keys, stable output. Commit the generated files.
4. Fixtures: one valid JSON per top-level model in `hub/tests/fixtures/contracts/valid/`, and at least 10 invalid cases total in `invalid/` (bad god_id, text > 280, unknown emotion, unknown event source, predicate with unknown leaf, extra field, negative mana, …).
5. Tests: every valid fixture parses and round-trips (`model_dump_json` → parse → equal); every invalid fixture fails; schema export is stable (running it twice gives identical files).

**Acceptance**
- All shapes in CONTRACTS.md §2–§6, §8.3, §9, §11, §12 exist with the exact field names and types.
- `uv run python -m aigod.contracts.export_schemas` regenerates `hub/schemas/` with no diff.
- Tests pass. Coverage of `aigod.contracts` ≥ 90 % (use `pytest --cov` only if `pytest-cov` is present; otherwise skip this line and say so).

**Commands**: `make check-py`, `make schemas && git diff --exit-code hub/schemas`.

**Out of scope**: reading config files from disk (h01), behavior.

---

## f03-fake-bridge — Fake bridge for tests

| Field | Value |
|---|---|
| Phase | 0 |
| Role · depth | implementation · 3 |
| Target | Cursor · DeepSeek V4.1 Flash (reasoning_effort=max) |
| Depends on | f02-contracts |
| Read | CONTRACTS.md §1, §2.1, §7; `docs/upstream/worldbox-mcp/protocol.md`, `command-reference.md`, `examples/ScreenshotCommand.cs.txt` |

**Objective.** Build an in-memory fake of the game bridge (upstream protocol) that all hub tests use, with drop-in command handlers.

**Write scope**: `hub/tests/fakes/fake_bridge.py`, `hub/tests/fakes/fake_world.py`, `hub/tests/fakes/world_fixture.py`, `hub/tests/fakes/client.py`, `hub/tests/fakes/handlers/upstream_*.py`, `hub/tests/fakes/handlers/aigod_meta.py`, `hub/tests/test_fake_bridge.py`, `hub/tests/conftest.py` (add fixtures only; keep existing content).

**Spec**
1. `FakeWorld` (dataclasses): width/height, `year`, `game_time`, `paused`, `speed_id`, kingdoms, cities, actors, wars, alliances, laws, ages, `event_ring` (list of RawEvent with seq), `power_log` (every invoke_power/spawn/paint call), `saves` (name → deep copy), and `ext: dict[str, Any]` (handler-private state; each handler module uses its own key, for example `world.ext["markers"]`). Method `advance(years: int)` moves time and may append scripted events. Method `add_event(asset_id, **fields)` appends a RawEvent with the next seq.
2. `world_fixture.py`: `make_world(seed=1)` builds a deterministic world: 96×96, 4 kingdoms (ids 1–4, distinct names and colors), 2 cities each, 40 actors (each kingdom has a king), 1 war (1 vs 2), laws from GAME_API.md §6 (all enabled), age `age_hope`.
3. `fake_bridge.py`: a Starlette app factory `make_app(world, token="test-token")` with `GET /health`, `POST /cmd`, `GET /capabilities`; bearer or `X-WB-Token` auth; upstream success/error envelopes and HTTP codes from protocol.md. Handler discovery: import every module in `fakes/handlers/`, merge their `HANDLERS`/`SCHEMAS`; duplicate names raise at startup.
4. Upstream handlers (`upstream_read.py`, `upstream_action.py`, `upstream_control.py`, `upstream_discovery.py`): `get_world_state`, `list_kingdoms`, `list_cities`, `query_actors` (filters + pagination), `get_tile`, `screenshot` (tiny generated PNG, same result fields as upstream), `invoke_power` (validates power id against a small fake catalog; supports radius, pulses, x2/y2; appends to `power_log`; returns upstream-shaped result), `spawn`, `paint_tile`, `pause`, `resume`, `set_speed`, `save_world`, `load_world`, `list_powers`, `list_actors`, `list_tiles`, `list_speeds`, `get_ui_state`, `dismiss_window`. Result shapes follow command-reference.md; where it is vague, choose a shape and document it at the top of the module.
5. `aigod_meta.py`: `aigod_ping`, `aigod_world_time` per CONTRACTS.md §2.1.
6. `client.py`: `FakeBridgeClient` implementing `BridgePort` by calling the ASGI app through `httpx.ASGITransport` (no network).
7. `conftest.py` fixtures: `fake_world`, `fake_bridge_app`, `bridge` (a `FakeBridgeClient`).

**Acceptance**
- Wrong token → 401 + `UNAUTHORIZED`; unknown command → 404 + `UNKNOWN_COMMAND`; bad power id → 400 + `UNKNOWN_ASSET` with `did_you_mean`.
- `query_actors` pagination returns `has_more` correctly.
- A handler module created at test time in a temp package is discovered (test the discovery function with an explicit package path).
- `FakeBridgeClient` satisfies `isinstance(x, BridgePort)`.

**Commands**: `make check-py`.

**Out of scope**: aigod_* handlers other than meta (each g WP adds its own).

---

## f04-bridge-core — AiGodBridge plugin core

| Field | Value |
|---|---|
| Phase | 0 |
| Role · depth | implementation · 4 |
| Target | Codex · gpt-6.2-sol (reasoningEffort=high) |
| Depends on | f01-scaffold |
| Read | DECISIONS D-01, D-03, D-14; GAME_API.md §1, §2; CONTRACTS.md §2 intro and §2.1; `docs/upstream/worldbox-mcp/examples/*` |

**Objective.** Make AiGodBridge load after WorldBoxBridge, find its command registry, and register every `[AiGodCommand]` class, starting with `aigod_ping` and `aigod_world_time`.

**Write scope**: `mods/AiGodBridge/src/AiGodBridgePlugin.cs`, `mods/AiGodBridge/src/Core/**`, `mods/AiGodBridge/src/Game/**`, `mods/AiGodBridge/src/Commands/Meta/**`, `mods/AiGodBridge/tests/AiGodBridge.Tests/**`, `hub/livecheck/checks/f04_ping.py`.

**Spec**
1. `AiGodBridgePlugin : BaseUnityPlugin`, GUID `ai_god.bridge`, name `AiGodBridge`, version `0.1.0`, `[BepInDependency("com.fullya99.worldbox-mcp.bridge")]` (hard dependency).
2. `Core/AiGodCommandAttribute.cs`: `[AttributeUsage(Class)] sealed class AiGodCommandAttribute`.
3. `Core/Args.cs`: static helpers that read a `JObject` and throw `ArgError(field, message)`: `Int(args, name, min, max, default?)`, `Long`, `Float`, `Bool`, `Str(maxLen)`, `Enum(allowed[])`, `IntList`, `StrList`, `Optional*` variants. `ArgError` is a Core exception (no upstream types in Core).
4. `Core/SchemaBuilder.cs`: fluent builder that produces the JSON-schema `JObject` for `ArgsSchema` (`type`, `properties`, `required`, `minimum`, `maximum`, `enum`, `maxLength`, `additionalProperties=false`). Newtonsoft is allowed in Core (the test project references the NuGet package `Newtonsoft.Json` 13.0.x).
5. `Core/Paging.cs`: apply `limit`/`offset` (CONTRACTS.md §1) and compute `has_more`.
5b. `Core/Suggest.cs`: `Suggest.Top(string input, IEnumerable<string> candidates, int n=5)` by Levenshtein distance (ties: alphabetical). Later WPs use it for `UNKNOWN_ASSET` errors via `new BridgeRejectionException("UNKNOWN_ASSET", msg, suggestions)`.
6. `Game/AiGodCommandBase.cs`: abstract class implementing upstream `ICommand`. Subclasses set `Name`, `Description`, `Schema` and implement `object Execute(JObject args)`. `RequiresMainThread` returns `true` by default (virtual). `ExecuteAsync` calls `Execute` synchronously inside a try block and maps errors: `ArgError` → `BridgeRejectionException("BAD_ARGS", ...)`; `WorldRejection` (Game exception with code) → same code; anything else propagates (upstream turns it into `GAME_CRASH`). Returns `Task.FromResult<object?>(result)`. `Category` defaults to `CommandCategory.Read`; subclasses override.
7. `Game/WorldGuard.cs`: `RequireWorld()` throws `WorldRejection("GAME_REJECTED", "no world loaded")` when `World.world` is null or still loading (use the same check as upstream `get_ui_state.world_loading`, see command-reference).
8. `Game/UpstreamRegistryHook.cs`: from `BepInEx.Bootstrap.Chainloader.PluginInfos["com.fullya99.worldbox-mcp.bridge"].Instance`, read private field `_bridge`, then its private field `_registry`, then invoke public `Register(ICommand)`. Return a result object (ok, reason). All reflection lives in this file. Catch everything; on failure log one clear error naming the missing member.
9. `Game/CommandLoader.cs`: find all non-abstract types in this assembly with `[AiGodCommand]` implementing `ICommand`; create each with a constructor `(ManualLogSource)` or parameterless; register through the hook; on duplicate name log a warning and continue. Log `AiGodBridge 0.1.0: registered N commands into WorldBoxBridge` (N = successes).
9b. `Game/IAiGodStartup.cs`: `public interface IAiGodStartup { void Install(AiGodStartupContext ctx); }` where `AiGodStartupContext` holds the plugin's `Harmony` instance (id `ai_god.bridge`), `ManualLogSource`, and a root `GameObject` marked `DontDestroyOnLoad` for MonoBehaviours. The loader creates every non-abstract `IAiGodStartup` type in the assembly (parameterless constructor) and calls `Install` once during `Awake`, **before** registering commands. One failing startup logs an error and does not stop the others. This is how later WPs add Harmony patches and MonoBehaviours without editing the plugin class.
10. `Commands/Meta/PingCommand.cs` (`aigod_ping`, works without a world) and `WorldTimeCommand.cs` (`aigod_world_time`) per CONTRACTS.md §2.1. `speed_id`: read the same way upstream `set_speed` does (see command-reference); if not clear, return `null` and report.
11. Tests (Core only): Args (each type, bounds, missing, wrong type), SchemaBuilder output for a sample command, Paging edge cases (limit 0 rejected, offset beyond end).
12. `hub/livecheck/checks/f04_ping.py`: calls `aigod_ping` and `aigod_world_time`, checks fields exist, asks the human "Does the year match the game's year display?".

**Acceptance**
- `make check-cs` passes; tests cover Args, SchemaBuilder, Paging.
- `make deploy` copies `AiGodBridge.dll` into `BepInEx/plugins/` (changed by x01: plain builds no longer deploy).
- No reflection outside `UpstreamRegistryHook.cs` (grep for `GetField(`/`GetMethod(` finds only that file).
- Live (human, later): log shows the registration line; `aigod_ping` answers through port 8723.

**Commands**: `make check-cs`.

**Out of scope**: any other command area.

---

## f05-live-baseline — Verify upstream on this game build (human)

| Field | Value |
|---|---|
| Phase | 0 |
| Role · depth | test · 1 |
| Target | **Human** (needs the game). Not delegable. |
| Depends on | – |

**Objective.** Confirm WorldBoxBridge 0.6.0 and UnlockEverything work on the installed WorldBox build before we build on them.

**Steps**: LIVE_TESTS.md § f05. Record results in `docs/plan/STATUS.md`. If upstream fails on this build, stop Phase 1 and report the failing commands; DECISIONS D-01 fallback may be needed.
