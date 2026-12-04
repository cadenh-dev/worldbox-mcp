# Architecture

Principle: **thin bridge, smart hub.** The game side only exposes game primitives. All rules (mana, roles, turns, speech, triggers, recording) live in the Python hub, where they can be tested without the game.

## 1. Components

```
                 ┌──────────────── AI gods ────────────────┐
                 │ external MCP clients        in-process   │
                 │ (Gemini CLI, Claude Code,   runner loops │
                 │  opencode, Codex ...)       (aigod.runner)│
                 └──────┬─────────────────────────┬─────────┘
                        │ MCP over HTTP            │ direct calls
                        │ (one bearer per god)     │ (same tool functions)
                 ┌──────▼─────────────────────────▼─────────┐
                 │            PANTHEON HUB (Python)          │  port 8730
                 │  aigod.mcp_server  tools  gods  mana      │  /mcp  /ws  /overlay  /dashboard  /api
                 │  events  rules  memory  stats  snapshots  │
                 │  studio (tts, speech, cues, obs, timeline)│
                 └───┬──────────────┬─────────────┬─────────┘
       HTTP+bearer   │              │ read copy   │ obs-websocket v5 (4455)
       (hub only)    │              │             ▼
   ┌─────────────────▼───────┐      │        ┌─────────┐   ┌──────────────────┐
   │ worldbox.exe (Unity)    │      │        │   OBS   │◄──│ browser source:  │
   │ ┌─────────────────────┐ │      │        └────┬────┘   │ hub /overlay page│
   │ │ WorldBoxBridge 0.6.0│◄┼─ :8723 (one port)  │        └──────────────────┘
   │ │ (upstream, pinned)  │ │      │             ▼ recordings
   │ │   CommandRegistry ◄─┼─┼─ AiGodBridge registers its commands here
   │ └─────────────────────┘ │      │        episodes/<id>/ → timeline export
   │ ┌─────────────────────┐ │      │                         → DaVinci Resolve
   │ │ AiGodBridge (ours)  │ │      │
   │ │ chronicle hook,     │ │      │
   │ │ camera, markers ... │ │      │
   │ └─────────────────────┘ │      │
   │ UnlockEverything (ours) │      │
   │ stats.s3db  ────────────┼──────┘  (~/AppData/LocalLow/mkarpenko/WorldBox/stats.s3db)
   └─────────────────────────┘
```

| Component | Language | Location | Owns |
|---|---|---|---|
| WorldBoxBridge | C# | upstream release DLL, pinned 0.6.0 | HTTP server on 127.0.0.1:8723, auth, main-thread dispatcher, 29 base commands |
| AiGodBridge | C# | `mods/AiGodBridge/` | New `aigod_*` commands, the chronicle hook, camera tweens, on-map markers. It registers commands into WorldBoxBridge's registry at startup (DECISIONS D-01). |
| UnlockEverything | C# | `mods/UnlockEverything/` | Unlocks all game content at runtime. Done. |
| Pantheon Hub | Python | `hub/` (package `aigod`) | Everything else. One process. |
| Overlay + dashboard | HTML/JS | `overlay/` | OBS browser-source pages and the control dashboard. The hub serves them. |

## 2. Processes and ports

| Process | Port | Started by |
|---|---|---|
| WorldBox + plugins | 8723 (bridge, loopback only) | human, from Steam (BepInEx loads through `winhttp.dll`) |
| Hub (`uv run aigod serve`) | 8730: `/mcp` (Streamable HTTP MCP), `/ws` (overlay + dashboard websocket), `/overlay/*`, `/dashboard/*`, `/api/*` (dashboard REST) | human or script |
| OBS | 4455 (obs-websocket v5) | human |
| DaVinci Resolve | scripting API (local) | human; hub only exports files + runs an import script |

All sockets bind to 127.0.0.1. Only the hub knows the bridge token.

## 3. Hub packages (`hub/src/aigod/`)

| Package | Purpose | WPs |
|---|---|---|
| `contracts` | Pydantic models for every shared shape; error codes | f02 |
| `core` | Config loading, episode folders, clock, logging, CLI | h01 |
| `bridge` | Async bridge client (wraps upstream `worldbox_mcp.client.BridgeClient`) | h01 |
| `gods` | God registry, tokens, roles, permissions, character sheet store | h02, c01 |
| `mcp_server` | Multi-tenant MCP server, tool registry, call pipeline (auth → permission → turn → mana → execute → log) | h03 |
| `tools` | Tool modules, one per group (drop-in) | h04, h05, h09, … |
| `mana` | Ledger, costs, regen, cooldowns | h06 |
| `timectl` | Pause/speed arbitration | h07 |
| `events` | Chronicle poller, normalizer, attribution, pub/sub, `events.jsonl` | h08, h09 |
| `decisions` | Action records, `decisions.jsonl` | h10 |
| `snapshots` | Periodic and pre-destructive saves | h11 |
| `stats` | Reader for `stats.s3db` | h12 |
| `highlights` | Event scoring | h13 |
| `runner` | In-process LLM god loops, model routing, budgets | h14 |
| `prompts` | Persona prompt packs | h15 |
| `rules` | Triggers, prophecies, prayers, bets, scenarios, champions | r01–r06 |
| `memory` | God journals, world bible | c05, c06 |
| `studio.characters` / `studio.images` | Character sheets → portraits | c01, c02 |
| `studio.tts` / `studio.speech` | Voices, speech queue | c03, c04 |
| `studio.cues` / `studio.obs` / `studio.subtitles` / `studio.timeline` | Recording and editing | p01–p04 |
| `studio.timelapse` / `studio.shorts` / `studio.thumbnails` / `studio.music` | Video extras | p05–p08 |
| `studio.writers` | Recaps, news, interviews (LLM text) | p09–p11 |
| `director` | Camera director behaviors | p12 |
| `overlay` | Websocket fan-out + static serving | o01 |
| `audience` | Twitch, YouTube, votes, speech-to-text | a01–a04 |
| `lore` | Books, names, wiki export | l01–l03 |
| `bench` | Benchmark harness | v01 |

## 4. The tool call pipeline (hub)

Every god action, from an external MCP client or from the runner, takes the same path:

```
request(god token, tool, args, intent?)
  1 authenticate      token → GodIdentity              (gods)
  2 authorize         role allows tool?                (gods.permissions)
  3 turn gate         turn mode on and not your turn?  (timectl)
  4 price             cost = mana.price(tool, args, god)
  5 reserve           mana.reserve(god, cost) or INSUFFICIENT_MANA
  6 pre-hooks         snapshot before destructive power (snapshots)
  7 execute           tool function → bridge
  8 settle            success: mana.commit; failure: mana.refund
  9 record            ActionRecord → decisions.jsonl; Event(type=god_action) → events bus
 10 respond           compact result + mana_left
```

Step code lives in `mcp_server/pipeline.py` (h03). Other packages plug in through small interfaces (CONTRACTS.md §7). A tool function never calls mana or logging itself.

## 5. Event flow

```
WorldLog entry in game ──Harmony postfix──► AiGodBridge ring buffer (seq)
                                                  │ aigod_events_since(cursor)  (hub polls every 1 s)
hub actions (pipeline step 9) ──────────┐         ▼
audience input (a01/a02) ───────────────┼──► events.normalizer → attribution → EventBus
rules (prophecy, trigger, prayer) ──────┘                                │
                                    ┌───────────────┬───────────────┬────┴───────────┬──────────────┐
                                    ▼               ▼               ▼                ▼              ▼
                             events.jsonl   god subscriptions   overlay /ws    rules engine    director
                                            (wait_events tool)  (ticker etc.)  (triggers)      (camera alerts)
```

## 6. Recording model (DECISIONS D-04)

- OBS records continuously during an episode. Nothing depends on replaying the game the same way twice.
- The hub keeps one **episode clock**. Every cue (speech, camera move, title, SFX, chapter) is logged with `rec_time` = seconds since recording start.
- After the episode, the timeline exporter builds an edit from `cues.jsonl` + `events.jsonl` + highlights + audio stems.
- Snapshots exist for "what-if" branches and safety. A branch is a new episode, not a replay.

## 7. Episode folder (runtime, git-ignored)

See CONTRACTS.md §10 for the exact layout. Summary: `episodes/<episode_id>/` holds `episode.json`, `events.jsonl`, `decisions.jsonl`, `cues.jsonl`, `mana.jsonl`, `audio/`, `images/`, `snapshots.json`, `exports/`.

Persistent across episodes: `data/gods/<god_id>/` (journal, character sheet, portraits) and `data/world_bible/`.

## 8. Testing model

| Layer | How it is tested | Needs game? |
|---|---|---|
| C# `src/Core` | xUnit (`dotnet test`) | no |
| C# commands | build succeeds; live check script | build: no. behavior: yes (human) |
| Hub | pytest with `tests/fakes/fake_bridge.py` (ASGI fake of the bridge) | no |
| Overlay pages | load with `aigod dev fake-hub` (replays a recorded event stream) | no |
| End-to-end | `LIVE_TESTS.md` checklists | yes (human) |
