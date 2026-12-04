# AI God — plan

AI agents play gods inside WorldBox. Several gods share one world, pay mana for their powers, talk with voices and portraits, and every episode is recorded and turned into video.

This folder is the complete plan. It holds no code. Work is cut into **75 work packages (WPs)**. Each WP has a fixed write scope, a spec, acceptance tests and a target model, so a fleet of agents (Codex for the hardest, Cursor Grok 4.7 and DeepSeek V4.1 Flash for most backend work, Antigravity Hydrogen for overlay, voice and narrative, Mistral Large 4 and GLM 5.3 on Mistral Vibe for self-contained modules, GLM 5.3 Flash and DeepSeek Flash for small low-context ones) can build them in parallel without merge conflicts. Kiro (Haiku 5.5) and Claude Sonnet 5.5 review every WP; HANDOFF.md has the routing matrix.

## Read in this order

| # | File | What it is | Who reads it |
|---|---|---|---|
| 1 | [`../../AGENTS.md`](../../AGENTS.md) | Rules for every agent: layout, drop-in rule, commands, must-nots | everyone |
| 2 | [`ARCHITECTURE.md`](ARCHITECTURE.md) | Components, ports, hub packages, data flow, recording model | everyone once |
| 3 | [`DECISIONS.md`](DECISIONS.md) | Decisions made (D-01…D-16) and open questions for the user (O-01…O-08) | everyone once |
| 4 | [`CONTRACTS.md`](CONTRACTS.md) | Every shared shape: bridge commands, events, tools, configs, folders, overlay messages | agents, by section |
| 5 | [`GAME_API.md`](GAME_API.md) | WorldBox classes and methods for C# WPs, with the decompile recipe | C# agents |
| 6 | [`tasks/`](tasks/) | The WPs, grouped by epic | the agent doing that WP |
| 7 | [`ROADMAP.md`](ROADMAP.md) | Phases 0–5, milestones M0–M5, dependency tables, waves | orchestrator |
| 8 | [`HANDOFF.md`](HANDOFF.md) | Fleet routing matrix, the brief template, the review pipeline (Kiro → Sonnet → Opus) | orchestrator |
| 9 | [`STATUS.md`](STATUS.md) | Live state of every WP | orchestrator, user |
| 10 | [`LIVE_TESTS.md`](LIVE_TESTS.md) | Checks a human runs with the real game | user |

Upstream reference (offline copy of worldbox-mcp v0.6.0 docs and example commands): [`../upstream/worldbox-mcp/`](../upstream/worldbox-mcp/).

## Epics

| File | Area | WPs |
|---|---|---|
| [`E0-foundation.md`](tasks/E0-foundation.md) | Scaffold, contracts, fake bridge, C# bridge core, live baseline | f01–f05 |
| [`E1-game-primitives.md`](tasks/E1-game-primitives.md) | New `aigod_*` game commands (C#) | g01–g14 |
| [`E2-hub-core.md`](tasks/E2-hub-core.md) | Hub, MCP server, tools, mana, events, logs, snapshots, stats, runner | h01–h16 |
| [`E3-rules.md`](tasks/E3-rules.md) | Triggers, prophecies, prayers, bets, scenarios, champions, human god | r01–r07 |
| [`E4-characters-voice-memory.md`](tasks/E4-characters-voice-memory.md) | Character sheets, portraits, TTS, `speak`, journals, lore bible | c01–c06 |
| [`E5-production.md`](tasks/E5-production.md) | Cue clock, OBS, director, subtitles, timeline, timelapse, shorts, music | p01–p12 |
| [`E6-overlay.md`](tasks/E6-overlay.md) | OBS overlay, talking heads, captions, charts, ticker, dashboard, family tree | o01–o07 |
| [`E7-audience-lore-eval.md`](tasks/E7-audience-lore-eval.md) | Twitch, YouTube, votes, voice commands, books, names, wiki, benchmark | a01–a04, l01–l03, v01 |

Phases 0–2 are fully specified and ready to delegate in order. Phase 3+ WPs are marked `needs-refine`: a design unit expands each one before it is built (HANDOFF.md §6).

## How to run the plan

1. **Answer what you can in DECISIONS.md "Open".** Nothing there blocks Waves 1–7.
2. **Commit the plan to `ai-god-plan`** (the integration branch, HANDOFF.md §7). Delegated agents work in git worktrees, which only see committed files.
3. **Launch Wave 1** (f01-scaffold) from [`plan.wave1.json`](plan.wave1.json). It is validated against the orchestrator schema. Before launch, the orchestrator re-reads live targets and runs the off-peak gate (the Wave 1 target is Cursor DeepSeek V4.1 Flash).
4. **Accept each WP through the gates** in HANDOFF.md §4, merge it, and update STATUS.md. Then write `plan.wave<N>.json` for the next wave from ROADMAP.md "Waves".
5. **Run the live checks** in LIVE_TESTS.md when C# WPs land. f05 (does upstream worldbox-mcp work on game 0.51.2 with experimental mode on?) can run any time and should run before Wave 3.

## Milestones

| | When it is reached |
|---|---|
| M0 | `aigod_ping` answers through port 8723 in the live game, and `make check` passes. |
| M1 | Two outside MCP clients play as gods, pay mana, see each other's actions, and every action is logged. |
| M2 | A 20-minute recorded episode with camera moves, a clean UI, talking portraits with voice, and captions. |
| M3 | One command turns an episode folder into a Resolve timeline with video, voice, music and subtitle tracks, plus 3 Shorts. |
| M4 | A 300-year scenario runs unattended with 3 LLM gods, prophecies and prayers, inside its cost cap. |
| M5 | A live stream where chat votes on a disaster, plus a benchmark that compares 3 models. |
