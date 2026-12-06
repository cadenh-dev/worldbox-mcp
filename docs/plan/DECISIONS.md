# Decisions

Status values: **decided** (agents must follow), **default** (decided for now; the user may change it), **open** (needs the user; work that depends on it waits).

Agents: do not reopen a decided or default item. If your task conflicts with one, stop and ask.

## Architecture

### D-01 Extend upstream with a companion plugin, do not fork — default
AiGodBridge is a separate BepInEx plugin. It declares `[BepInDependency("com.fullya99.worldbox-mcp.bridge")]`. At startup it gets WorldBoxBridge's `CommandRegistry` by reflection (`Plugin._bridge` → `HttpBridge._registry`) and calls `Register(ICommand)` for each `aigod_*` command.
- Why: one port, one token, one main-thread dispatcher, and no merge work when upstream updates. `ICommand`, `RequestContext` and `MainThreadDispatcher` are public.
- Risk: the two private field names can change in a later upstream version. All reflection sits in one file (`src/Game/UpstreamRegistryHook.cs`). If it fails, the plugin logs one error and stays inert.
- Fallback: fork upstream into `vendor/` and register commands at compile time.

### D-02 Thin bridge, smart hub — decided
Game code exposes primitives only. Mana, roles, turns, speech, rules and recording live in the Python hub. Only the hub holds the bridge token. WorldBoxBridge runs in legacy single-token mode; its own multi-agent session layer is not used.

### D-03 AiGodBridge binds to the game at compile time — decided
It references a **publicized** `Assembly-CSharp.dll` (package `BepInEx.AssemblyPublicizer.MSBuild`, `Publicize="true"`), so internal members such as `MoveCamera.instance` are usable. The compiler then catches API changes after a game update. Upstream uses reflection only; we do not copy that style.

### D-04 Record everything, cut later; snapshots only for branches — decided
WorldBox does not replay the same way twice. Do not build features that assume re-simulation gives the same result. OBS records the whole episode. Cues and events carry `rec_time`, and editing cuts from the recording. Snapshots give "what-if" branches (each branch is a new episode) and safety saves.

### D-05 History comes from the game's own database — decided
The game writes yearly stats for every world, kingdom, city, clan, culture, family, language, religion, subspecies, war, army and alliance, plus every WorldLog message, to `stats.s3db` (SQLite, ~110 tables). `aigod.stats` reads a temporary copy of it. The live chronicle hook (g01) is only for push events with low latency.

### D-06 Overlays: OBS browser source first, small in-game markers second — decided
Portraits, subtitles, charts, ticker and title cards are web pages served by the hub. They appear as an OBS browser source. In the game, only small markers: god sigils at impact points, name tags, short speech bubbles.

### D-07 God characters are made once per god, by one image model — default
At first use, each god writes its own character sheet (text). The hub sends the appearance prompt to **one** configured image backend and stores 4 expressions (neutral, angry, pleased, shocked) in `data/gods/<god_id>/portraits/`. They are reused across episodes. Nothing is generated mid-episode.

### D-08 Voices: pluggable TTS, local by default — default
Default engine: Kokoro (local). Fallback: Piper. Cloud engines are optional adapters. Always write one WAV file per line plus a cue entry. Live playback during recording is optional (per episode).

### D-09 Gods connect to one multi-tenant MCP server — decided
The hub is one MCP server on `/mcp` (Streamable HTTP). Each god has its own bearer token. The token decides the god's identity and role. The in-process runner (h14) calls the same tool functions directly. External clients and the runner can be mixed in one episode.

### D-10 Balance numbers live in config — default
Mana costs, regen, discounts, cooldowns and power tiers are in `config/balance.toml`. Defaults are in CONTRACTS.md §9.3. Tuning needs no code change.

### D-11 Only the director controls time — default
`pause`, `resume` and `set_speed` are allowed only for the `director` role (and `human`). Other gods call `request_time_change`; the director decides. With no director in the episode, the hub applies requests itself, at most one change every 30 real seconds.

### D-12 Stack — decided
C#: net472, C# 10, BepInEx 5.4.23, HarmonyX. Python: 3.12, uv, pydantic v2, `mcp` 2.x, httpx, starlette + uvicorn, pytest. Web: plain HTML + ES modules, no build step. Video: ffmpeg (system binary), OpenTimelineIO, DaVinci Resolve scripting.

### D-13 Everything except game behavior is tested without the game — decided
See ARCHITECTURE.md §8. Agents never need the game. Humans run `LIVE_TESTS.md`.

### D-14 Drop-in registration — decided
Commands, tools, fake handlers and live checks are discovered by convention. Parallel agents add files; they never edit a shared list. See AGENTS.md.

### D-15 IDs and time — decided
- `god_id`: `^[a-z][a-z0-9_]{1,31}$`.
- `episode_id`: `YYYYMMDD-HHMMSS-<slug>` (UTC).
- Time fields: `wall_time` (ISO 8601 UTC string), `game_time` (game's double timestamp), `year` (int, from `Date.getYear`), `rec_time` (float seconds since OBS recording start, or null when not recording).
- Coordinates: tile x/y as used by upstream (origin bottom-left, same as `worldbox_get_tile`).

### D-16 Event attribution is a labeled guess — default
A game event is attributed to a god when the god acted within 20 tiles and 2 in-game years before it, and the god's power category can cause that event type (table in CONTRACTS.md §3.3). Such events carry `attribution: "heuristic"`. Direct effects of a hub action carry `attribution: "direct"`.

### D-17 Runs on Windows and Linux; a GPU is optional — decided
The hub, the plugin build and the live setup must work on Windows and Linux PCs (2026-12-04, user). Paths are resolved per OS (`"auto"` in hub.toml, an OS-conditional `WorldBoxDir` in the csproj); nothing hard-codes one machine. Local models (TTS first) use a CUDA GPU when present and fall back to CPU. The Windows mini PC is the build and test machine for agents, not the only target.

### D-18 Gods and voice commands may run on local subscription harnesses — decided (2026-12-05, user)
Besides the pay-per-token `openai` and `anthropic` adapters, a god can run as `cli_mcp` (the h14 runner starts a local CLI such as `claude -p` on each wake with a per-god MCP config pointing at `/mcp`) or as `mcp_external` (an external MCP client drives it; the runner starts no loop). a04 command mode may use a CLI harness as a planner that returns one tool call as JSON and never runs it. Rules (h17):
- The CLI subprocess never sees provider credentials or another identity's token: the hub strips them (CONTRACTS §9.5), so a subscription harness cannot fall back to API billing.
- The MCP config names the bearer as `${<token_env>}`; the token value is never written to disk. A temp-file fallback is built only if the live check shows the CLI does not expand it.
- The hub enforces `timeout_s` and `max_actions_per_wake` itself and does not rely on CLI turn flags (`claude` 2.1.326 does not list `--max-turns`). `max_calls_per_episode` caps wakes and survives a hub restart (`runner_usage.jsonl` rows with `usd_delta: "0"`).
- Claude Code gods run in a separate `CLAUDE_CONFIG_DIR` profile logged in with the subscription (isolates the user's own CLAUDE.md, settings and MCP servers); `--bare` is not used because it forces API-key auth.
- The model is chosen once per wake; harness tool calls are logged with `via: mcp`.

### D-19 A load that passes through "no world" is a new baseline — default (2026-12-05, user, Option A)
Regen and the religion bonus pay each in-game year at most once per baseline (x15). A no-world poll (`GAME_REJECTED`, for example while a save loads) starts a new baseline, so replayed years after such a load can pay again, and a new world loaded without such a poll counts as a rewind until it passes the old year. Accepted: the cost is a little extra mana. Revisit only if live play shows a problem; the fix would be a world id from the bridge (C# and contract change).

### D-20 Local hosted image models are set aside for now — decided (2026-12-05, user)
God portraits come from Antigravity (cloud) and reach the hub through the `local_file` backend (`data/gods/<id>/portraits_src/<emotion>.png`). No local image-model backend (ComfyUI or similar) is built for now. A bake-off ran on the Linux PC (RX 7900 XTX 24 GB, 31 GB RAM). Best local option: FLUX.2 [klein] 4B distilled + the Limbicnation pixel-art LoRA at 512 px, shown on a 128 pixel grid (about 1 s per image, 2 s per expression edit). Rejected: Qwen-Image 2512 / Edit 2511, Qwen-Image 2.1 and klein 9B (RAM and swap pressure, one OOM kill), SDXL + Pixel Art XL (wrong framing, weak expressions). Expression edits from one neutral image keep the identity; full-body and turnaround sheets drift. Only the klein 4B files are kept, in `~/AI/ComfyUI` outside the repo; results and scripts are in `~/AI/portrait-bakeoff/`. Cleanup of cloud images (pixel grid, palette) is planned with Chickxel (x22). Revisit if Antigravity quality or cost becomes a problem; compare it fairly by having Antigravity make the four emotions without a reference image.

## Open (needs the user)

| Id | Question | Default used until answered | Blocks |
|---|---|---|---|
| O-01 | Art style for god portraits (pixel art, painterly, stained glass, ...) | painterly fantasy bust portrait, transparent background | c02 final assets only |
| O-02 | Which image model / API for portraits | adapter interface + `openai_images` and `local_file` backends; user picks in config | c02 live use |
| O-03 | Which LLMs play which gods, and the cost cap per episode | gods.example.toml lists placeholders; runner refuses to start without `budget_usd` | h14 live use |
| O-04 | Cloud TTS allowed? (quality vs cost) | local only (Kokoro, Piper) | c03 cloud adapter |
| O-05 | Streaming platform(s): Twitch, YouTube, both, none | build both adapters; disabled in config | a01, a02 live use |
| O-06 | Content tone limits for gods (violence wording, insults between gods) | PG-13 wording rules in persona prompts | h15 |
| O-07 | Video formats to prioritize first (long documentary, Shorts, live stream) | long documentary first | phase order of p05–p11 |
| O-08 | ~~Web-research target `antigravity:gemini-3.8-flash` is not offered~~ **Resolved 2026-12-03:** web research goes to `antigravity:gemini-4-hydrogen` (routing policy updated) | – | none |

## O-03 answer sheet (to fill in by the user; revised 2026-12-05, session 6: local harnesses, no API keys)

User direction: AI gods and a04 command mode run through local CLI/MCP harnesses on subscriptions, not pay-per-token API keys. Needs h17-harness-runner (tasks/E2-hub-core.md). Fill in every `<…>`; the orchestrator copies the answers into the git-ignored `config/gods.toml`, `config/models.toml` and `config/hub.toml`. No API keys are needed or wanted for these entries.

1. **Gods** (gods.toml `runner = {…}`):

   | god_id | mode (`cli_mcp`, `mcp_external`, or off) | routine_model | major_model | think_every_s | max_calls_per_episode |
   |---|---|---|---|---|---|
   | ignis | `<…>` | `<e.g. claude-cli:sonnet>` | `<e.g. claude-cli:opus>` | `<e.g. 300>` | `<e.g. 40>` |
   | mira | `<…>` | `<…>` | `<…>` | `<…>` | `<…>` |
   | director | `<…>` | `<…>` | `<…>` | `<…>` | `<…>` |

   `mcp_external` gods need only their token (`AIGOD_TOKEN_<ID>`), which you paste into the external client's MCP config; the model columns stay empty.
2. **Harness tables** (models.toml `adapter = "cli"`, one per model id named above):

   | model id | harness command (`claude`, `codex`, `kiro-cli`, `vibe`, `opencode`) | model name passed to the CLI | profile dir (`CLAUDE_CONFIG_DIR`, logged in once with `claude /login`) | timeout_s | max_actions_per_wake | max_parallel |
   |---|---|---|---|---|---|---|
   | `<claude-cli:sonnet>` | `<claude>` | `<sonnet>` | `<…>` | `<300>` | `<6>` | `<1>` |
   | `<claude-cli:opus>` | `<claude>` | `<opus>` | `<same>` | `<300>` | `<6>` | `<1>` |

   Only `claude` has checked flags so far; the other harnesses are examples until a live check.
3. **a04 voice command mode**: the model id for `--voice-model` (a `cli` table with `planner_command`): `<e.g. claude-cli:sonnet>`.
4. **Episode cost cap**: `[runner] episode_budget_usd` may stay `0` when no god uses `mode = "api"`. Optional API gods later: `<none>`.
5. **Benchmark (v01)**, optional and later: seats (god_id → model id) and `repeats`: `<…>`. Note: v01 compares models by USD; harness runs report $0, so v01 would compare by calls and outcomes only.

Rate-limit guide: each wake is one CLI session of several model turns on the subscription that the `claude` login uses, shared with your own Claude Code use. Three gods at `think_every_s = 20` would start about 540 sessions an hour. Start with 300 s or more and a cap of about 30–60 wakes per god per episode, and use `max_parallel = 1`.

## O-09 Open: new episode replay and game session id (2026-12-04)
- A new episode starts reading the chronicle from cursor 0, so up to 5000 older lines reach overlays and chapters on the first polls. Kept for now (the fake-world tests rely on it). Revisit after the first live runs: if stale events show, a new episode starts at the ring tail.
- Game-restart detection uses the probe `aigod_events_since(cursor = saved - 1, limit = 1)`. A restart whose new head already passed the saved cursor cannot be seen from the chronicle alone; a boot or session id in `aigod_ping` would fix it (a g01/f04 contract change, deferred).
