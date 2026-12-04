# AGENTS.md — rules for every agent in this repository

Read this file first. Then read only the documents your task names.

## What this project is

"AI God" for WorldBox. AI agents act as gods inside the game WorldBox. Many gods can share one world.
The system records what happens and helps produce videos (voices, overlays, timelines).

The full plan is in `docs/plan/`. Start at `docs/plan/README.md` only if your task tells you to.

## Documents (single source of truth)

| File | Use it for |
|---|---|
| `docs/plan/ARCHITECTURE.md` | Components, processes, ports, folders, data flow |
| `docs/plan/CONTRACTS.md` | Every shared data shape, bridge command, hub tool, config file. **Do not invent fields.** |
| `docs/plan/GAME_API.md` | WorldBox class and method names for C# work |
| `docs/plan/DECISIONS.md` | Decisions already made. Do not reopen them. |
| `docs/plan/tasks/*.md` | Work packages (WPs). Your task names one WP id. |

If a document and your task disagree, stop and ask. Do not guess.

## Repository layout

```
AGENTS.md                 this file
config/                   user-editable TOML config (examples are committed)
mods/UnlockEverything/    done; do not touch
mods/AiGodBridge/         C# BepInEx plugin (new game commands)
  src/Core/               pure C#: no UnityEngine, no Assembly-CSharp references
  src/Commands/<Area>/    one folder per command area
  src/Game/               code that calls WorldBox APIs
  tests/AiGodBridge.Tests xUnit tests; they compile src/Core only
hub/                      Python project "aigod" (uv)
  src/aigod/<package>/    one package per area (see ARCHITECTURE.md)
  tests/                  pytest; tests/fakes/ holds the fake game bridge
  livecheck/checks/       scripts that test against the real game (run by a human)
overlay/                  static web pages for OBS and the dashboard (plain ES modules)
docs/plan/                the plan
episodes/  data/          runtime output; git-ignored
```

## The drop-in rule (prevents merge conflicts)

Many agents work in parallel. Do not edit shared registration files. Add new files instead.

- C# commands: add a class with the `[AiGodCommand]` attribute. The plugin finds it by reflection. Do not edit `Plugin.cs`.
- Hub MCP tools: add a module in `hub/src/aigod/tools/` that defines `register(registry)`. Do not edit the tool loader.
- Fake bridge handlers: add a module in `hub/tests/fakes/handlers/`. Do not edit `fake_bridge.py`.
- Live checks: add a module in `hub/livecheck/checks/`.
- Dependencies: `hub/pyproject.toml` and the `.csproj` files already list the planned dependencies. Do not add a dependency. If you need one, stop and report it.

## Stack and commands

- C#: `net472`, C# 10, BepInEx 5.4, HarmonyX, Newtonsoft.Json (from the game folder). Build with the user-local .NET SDK:
  ```
  export DOTNET_ROOT=$HOME/.dotnet PATH=$HOME/.dotnet:$PATH
  dotnet build mods/AiGodBridge -c Release
  dotnet test  mods/AiGodBridge/tests/AiGodBridge.Tests
  ```
  Code must work on Windows and Linux (DECISIONS D-17): use `pathlib`, never hard-code one machine's paths, and resolve game paths through config (`"auto"`). The game folder on this build machine is `C:\Program Files (x86)\Steam\steamapps\common\worldbox` (Git Bash: `/c/Program Files (x86)/Steam/steamapps/common/worldbox`); on Linux it is usually `~/.local/share/Steam/steamapps/common/worldbox`. Builds never copy the DLL into the game. Only the orchestrator deploys, with `make deploy` from the integration checkout, so the game always runs merged code.
- Python: 3.12, uv, pydantic v2, mcp SDK 2.x, httpx, starlette/uvicorn, pytest + pytest-asyncio, ruff.
  ```
  cd hub && uv sync          # core + dev group only
  uv sync --extra tts        # only if your WP says it needs an extra (tts, stt, obs, images, llm, video, audience)
  uv run ruff check . && uv run ruff format --check .
  uv run pytest -q
  ```
  Tests must pass without any extra installed. Code that needs an extra imports it inside the function and is skipped in tests with `pytest.importorskip`.
- Upstream reference (offline): `docs/upstream/worldbox-mcp/` (protocol, command reference, example C# commands).
- Web: plain HTML + ES modules in `overlay/`. No bundler, no npm install. Test pages with the fake hub (`uv run aigod dev fake-hub`).

## Coding rules

1. Follow `CONTRACTS.md` exactly: names, types, units, defaults.
2. All game access goes through the bridge. Python code never touches game files, with one exception: `aigod.stats` reads a copy of `stats.s3db` (read-only).
3. C# game code runs on the Unity main thread. Use `MainThreadDispatcher` from WorldBoxBridge (see GAME_API.md §1). Do not touch game objects from an HTTP thread.
4. Put logic that does not need the game in `src/Core/` (C#) or in plain functions (Python), and test it.
5. Every new behavior has a test that runs without the game. Use `hub/tests/fakes/` for the bridge.
6. Errors: C# commands raise the upstream error codes (`BAD_ARGS`, `UNKNOWN_ASSET`, `OUT_OF_BOUNDS`, `GAME_REJECTED`). Python raises `aigod.contracts.errors.HubError` with a code from CONTRACTS.md §8.
7. Keep tool outputs small. Paginate lists (`limit`, `offset`, `has_more`). Never return full tile arrays or all units.
8. No secrets in code, tests, logs or commits. Read API keys from environment variables named in CONTRACTS.md §9.
9. English only. Short, plain sentences in comments and docs.
10. Do not reformat, rename or clean up code outside your write scope.

## Things you must not do

- Do not edit `mods/UnlockEverything/`, `docs/plan/` (unless your WP says so), or another WP's write scope.
- Do not change the upstream mod (WorldBoxBridge). We pin version 0.6.0 and only call its public API.
- Do not start the game, Steam, OBS, or DaVinci Resolve. Live tests are run by a human (`docs/plan/LIVE_TESTS.md`).
- Do not start subagents unless your task says so.
- Do not push to `main`. Work on the branch your task names.

## Reporting

End every task with:
- Changed files.
- Commands you ran and their results (paste the last lines of test output).
- What you could not verify (for example: needs the live game).
- Open questions.
