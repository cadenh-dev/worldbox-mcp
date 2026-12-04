# Status

Owned by the orchestrating agent. Delegated agents never edit this file. Update it after every launch, gate and merge (HANDOFF.md §5).

States: `todo` (dependencies not accepted) · `ready` (can launch) · `needs-refine` (run a design unit first, HANDOFF.md §6) · `running` · `review` · `accepted-build` (C#: built and tested without the game) · `accepted-live` (C#: live checks passed) · `accepted` (Python/web) · `blocked`.

Last update: 2026-12-03. Wave 1 (f01) accepted and merged. Wave 2 accepted and merged (f04 build-verified). x01 merged and deployed to the game (2247bf7). Pipelined: Wave 3, x02, c03 fix, g01, g02, g05 building. Targets follow the fleet routing matrix in HANDOFF.md §2 (re-read on DESKTOP-BQN5VN2: Claude roles on Claude Zach, Kiro on Haiku 5.5, tier E and the DeepSeek low-context slot on Mistral Vibe). The plan is committed on branch `ai-god-plan`, not on `main`. `origin` has it up to c5c33ed; later commits are local until the user asks for a push.

## Phase 0

| WP | Depth | State | Target | Depends on | Branch | PR | Notes |
|---|---|---|---|---|---|---|---|
| f01-scaffold | 2 | accepted-build | Cursor DeepSeek Flash (high) | – | wp/f01-scaffold-r2 (cd1106f) | – | Merged into ai-god-plan. Gates: Kiro PASS x2, Sonnet approve after 1 fix round. Contract fix b05f782. Open nits for a Kiro test-hardening unit: pin the CHOOSE_MODEL placeholder in a test; Iterator[str] on probe_package |
| f02-contracts | 3 | accepted | Cursor Grok 4.7 (high) | f01-scaffold | wp/f02-contracts-r2 (7dd6e96) | – | Merged. Kiro K3 override (EventMatch open keys, approved by Sonnet), Sonnet approve after 1 fix round, Opus sign-off (shared interface). Contract decisions fc19c58, fea4372, 6.1 typing. Follow-up x02: EventMatch strict types (no bool/str coercion), finite params values and LlmResponse.usd, schema minimum for patron int, sharper fixture pins |
| f03-fake-bridge | 3 | review | Cursor DeepSeek Flash (max) | f02-contracts | wp/f03-fake-bridge-r2 | – | Built at 3bed385 (310 tests). Kiro PASS. Sonnet: changes (B1 save/load seqs, B2 query_actors shape, 8 upstream-fidelity items). Decisions: generate_world and load latency now; /health nested per upstream source; no seeded world-loaded event; per-world catalogs and saved_ext_keys approved; stricter-than-live kept and documented. Fix round 1 running (7th builder: critical path for every g WP merge). g02/g05/g06 may need a small adaptation after it merges |
| f04-bridge-core | 4 | accepted-build | Codex sol (high) | f01-scaffold | wp/f04-bridge-core-r2 (8c61402) | – | Merged. Kiro PASS x2, Sonnet approve after 1 fix round, Opus sign-off (plugin core). Live check queued (LIVE_TESTS.md f04: registration line, ping at menu, GAME_REJECTED at menu, year, root alive). Follow-up nits: add RootProbe only after CommandLoader.Load succeeds; log each LoaderExceptions entry; read age id once in WorldTimeCommand |
| f05-live-baseline | 1 | ready | Human | – | – | – | human; LIVE_TESTS.md. WorldBox 0.51.2 + BepInEx + WorldBoxBridge 0.6.0 + UnlockEverything installed, game not started yet |
| x01-foundation-hardening | 3 | accepted-build | Codex sol (high) | f01-scaffold, f04-bridge-core | wp/x01-foundation-hardening (1d8e3ea) | – | Merged. Kiro PASS, Sonnet approve (17/17), Opus sign-off. Follow-up x01b: canary at AiGodBridge root, Suggest input cap, f04_ping retry BUSY/MAIN_THREAD_TIMEOUT, schema clone, RootProbe disable after log |
| x01b-hardening-followup | 2 | accepted-build | Codex sol (high) | x01 | wp/x01b-hardening-followup (756a54d) | – | Merged and deployed. Parent mechanical check, Sonnet approve (canary proven to fail CS0234 in a command namespace). Optional nits: a clone-isolation test; extend the canary list (Building, WorldTile, Clan, Culture) when a WP starts using those types; document the 64-char cap on Suggest.Top |
| x02-platform-and-contracts | 3 | review | Cursor Grok 4.7 (high) | x01-foundation-hardening (built), f02-contracts | wp/x02-platform-and-contracts | – | D-17 Windows+Linux and GPU: per-OS csproj default, Makefile .NET detection, hub.toml auto paths and tts device; f02 strictness nits N1-N5. Launched from d1cb7cb + wp/x01 (pipelined) Built at 3dff15a (252 py, 70 C#; msbuild shows Windows and Linux WorldBoxDir). Gate 1 (Kiro): K1/K3 PASS, K2 scope flag overridden (base-range artifact; x02's own commit 3dff15a touches 29 in-scope files only). Gate 2 (Sonnet) running; Opus sign-off required (shared contracts) |
| x03-gpu-packaging | 2 | todo | (route at launch) | c03-tts-engine | 3 | accepted | Antigravity Hydrogen (high) | f02-contracts | wp/c03-tts-engine-r2 (c23d436) | – | Merged. Kiro PASS, Sonnet changes then approve after 1 fix round (thread-safe cache, speed/pitch bounds, warmup, CUDA fallback). Real Kokoro/Piper and GPU unverified (extra not installed; x03 adds a CUDA extra). Nits for the next touch: get_tts_cache max_entries mismatch warning, no index rewrite on cache hit, in-flight dedupe across engine instances, Piper SynthesisConfig ImportError path drops speed, deterministic sleep in the concurrency test |
| h01-hub-skeleton | 3 | review | Cursor Grok 4.7 (high) | f02-contracts | wp/h01-hub-skeleton | – | Wave 3 from d1d2fc0; steered for D-17 auto paths. Provider error mid-build (14 files uncommitted, no tests); resumed in the same thread and worktree, told to commit in small steps. Builder done (282 py). Open points for review: missing auto game dir stored as the sentinel 'not-found'; [tts] device ignored until x02 merges. Gate 1 (Kiro) running |

## Phase 1

| WP | Depth | State | Target | Depends on | Branch | PR | Notes |
|---|---|---|---|---|---|---|---|
| g01-chronicle | 3 | review | Codex astra (high) | f04-bridge-core, f03-fake-bridge | wp/g01-chronicle-r2 (2746088) | – | Sonnet approve after fix round 1. Waiting for f03 acceptance before merge (branch carries unreviewed f03). Fix round 2 running on wp/g01-chronicle-r3: g01_chronicle.py load-poll loop retries BRIDGE_UNAVAILABLE/UNKNOWN_COMMAND/OSError like the bridge wait; move _wait_for_ping into a shared livecheck helper; conditional suppressed-count text. C#: needs live check |
| g02-actor-editor | 3 | running | Cursor DeepSeek Flash (max) | f04-bridge-core, f03-fake-bridge | wp/g02-actor-editor | – | Pipelined from 19394f2 + x01 + f03. C#: needs live check |
| g05-laws-ages | 2 | review | Cursor DeepSeek Flash (high) | f04-bridge-core, f03-fake-bridge | wp/g05-laws-ages | – | Area Laws. Built (99 C#, 347 py); follows WorldLawElement.click. Answers: age_unknown BAD_ARGS, laws_list keeps the premium law (gated), when=now starts at 0.5 like the window. Gate 1 (Kiro) running. At merge: add its game APIs to GAME_API 6. C#: needs live check |
| g06-diplomacy | 3 | running | Cursor Grok 4.7 (high) | f04-bridge-core, f03-fake-bridge | wp/g06-diplomacy | – | Pipelined from 1a556bc + f03. C#: needs live check |
| g13-map-grid | 3 | running | Cursor Grok 4.7 (high) | f04-bridge-core, f03-fake-bridge | wp/g13-map-grid | – | Pipelined from e047360 + f03. C#: needs live check |
| h02-god-registry | 3 | todo | Cursor Grok 4.7 (high) | h01-hub-skeleton | – | – |  |
| h03-mcp-server | 4 | todo | Codex sol (high) | h02-god-registry | – | – |  |
| h04-tools-observe | 3 | todo | Cursor DeepSeek Flash (max) | h03-mcp-server, f03-fake-bridge | – | – |  |
| h05-tools-act | 3 | todo | Cursor Grok 4.7 (high) | h03-mcp-server, f03-fake-bridge | – | – |  |
| h06-mana | 3 | todo | Cursor Grok 4.7 (high) | h03-mcp-server | – | – |  |
| h07-time-control | 2 | todo | Mistral Vibe DeepSeek Flash (high, low-context) | h03-mcp-server | – | – |  |
| h08-event-bus | 3 | todo | Cursor Grok 4.7 (high) | h01-hub-skeleton, f03-fake-bridge | – | – |  |
| h09-subscriptions | 3 | todo | Cursor DeepSeek Flash (max) | h08-event-bus, h03-mcp-server | – | – |  |
| h10-decision-log | 2 | todo | Mistral Vibe GLM 5.3 (high, low-context) | h03-mcp-server | – | – |  |
| h11-snapshots | 3 | todo | Cursor Grok 4.7 (high) | h05-tools-act, h08-event-bus | – | – |  |
| h12-stats-reader | 3 | running | Mistral Vibe GLM 5.3 (max) | h01-hub-skeleton | wp/h12-stats-reader | – | Part 1 (stats package) pipelined from 1537d7d + h01. tools/history.py deferred until h03 builds the registry |
| h15-persona-prompts | 2 | todo | Antigravity Hydrogen (medium) | h04-tools-observe, h05-tools-act | – | – |  |

## Phase 2

| WP | Depth | State | Target | Depends on | Branch | PR | Notes |
|---|---|---|---|---|---|---|---|
| g10-camera-director | 4 | todo | Codex sol (high) | f04-bridge-core | – | – | C#: needs live check. Needs f04's live "root alive" check first |
| g11-ui-layers | 3 | todo | Codex astra (high) | f04-bridge-core | – | – | C#: needs live check |
| g12-markers | 4 | todo | Codex sol (high) | f04-bridge-core | – | – | C#: needs live check. Needs f04's live "root alive" check first |
| h13-highlights | 3 | todo | Cursor Grok 4.7 (high) | h08-event-bus, h12-stats-reader | – | – |  |
| c01-character-sheets | 3 | todo | Antigravity Hydrogen (high) | h02-god-registry | – | – |  |
| c02-image-engine | 3 | todo | Antigravity Hydrogen (high) | c01-character-sheets | – | – |  |
| c03-tts-engine | 3 | review | Antigravity Hydrogen (high) | f02-contracts | wp/c03-tts-engine | – | Launched from 1c7478d; steered for D-17 device auto/cpu/cuda. Builder done at b34b36d (267 passed, 4 skipped without the tts extra). Gate 1 (Kiro) PASS. Gate 2 (Sonnet): changes (blocker: cache/engine thread safety). Decisions in CONTRACTS 5.1/7 and c04 spec. Fix round 1 done at c23d436 (284 passed, 4 skipped); mechanical check by the parent PASS. Gate 2 re-review (Sonnet, medium) running |
| c04-speech-queue | 3 | todo | Antigravity Hydrogen (high) | c03-tts-engine, p01-cue-clock, o01-overlay-server | – | – |  |
| p01-cue-clock | 3 | running | Mistral Vibe GLM 5.3 (max) | h01-hub-skeleton | wp/p01-cue-clock | – | Pipelined from 1537d7d + h01; chapters via the EventBus protocol, tested with an in-memory fake (h08 not built). First Mistral Vibe run |
| p02-obs | 3 | todo | Cursor Grok 4.7 (high) | p01-cue-clock | – | – |  |
| p12-director | 3 | todo | Cursor Grok 4.7 (high) | g10-camera-director, g11-ui-layers, h08-event-bus, p01-cue-clock | – | – |  |
| o01-overlay-server | 3 | todo | Cursor Grok 4.7 (high) | h01-hub-skeleton | – | – |  |
| o02-talking-heads | 3 | todo | Antigravity Hydrogen (high) | o01-overlay-server, c02-image-engine | – | – |  |
| o03-captions-titles | 2 | todo | Antigravity Hydrogen (medium) | o01-overlay-server | – | – |  |

## Phase 3

| WP | Depth | State | Target | Depends on | Branch | PR | Notes |
|---|---|---|---|---|---|---|---|
| p03-subtitles | 2 | needs-refine | Mistral Vibe Mistral Large 4 (high) | p01 | – | – |  |
| p04-timeline-export | 4 | needs-refine | Codex sol (high) | p01, h13, p03 | – | – |  |
| p05-timelapse | 3 | needs-refine | Cursor Grok 4.7 (high) | g10, g11 | – | – |  |
| p06-shorts | 3 | needs-refine | Antigravity Hydrogen (high) | h13, p03 | – | – |  |
| p07-thumbnails | 2 | needs-refine | Antigravity Hydrogen (medium) | g10, g11, c02 | – | – |  |
| p08-music-sfx | 3 | needs-refine | Mistral Vibe Mistral Large 4 (high) | p01, h08 | – | – |  |
| o04-charts | 3 | needs-refine | Antigravity Hydrogen (high) | o01, h12 | – | – |  |
| o05-ticker | 2 | needs-refine | Antigravity Hydrogen (medium) | o01, h08 | – | – |  |

## Phase 4

| WP | Depth | State | Target | Depends on | Branch | PR | Notes |
|---|---|---|---|---|---|---|---|
| g03-actor-equipment | 3 | todo | Cursor DeepSeek Flash (max) | g02-actor-editor | – | – | C#: needs live check |
| g04-actor-orders | 3 | todo | Cursor Grok 4.7 (high) | g02-actor-editor | – | – | C#: needs live check |
| g07-plots | 3 | todo | Cursor DeepSeek Flash (max) | f04-bridge-core | – | – | C#: needs live check |
| g08-meta-reads | 3 | todo | Cursor Grok 4.7 (high) | f04-bridge-core | – | – | C#: needs live check |
| g09-books | 2 | todo | Cursor DeepSeek Flash (high) | f04-bridge-core | – | – | C#: needs live check |
| g14-kingdom-mutators | 2 | todo | Cursor DeepSeek Flash (high) | f04-bridge-core | – | – | C#: needs live check |
| h14-runner | 4 | todo | Codex sol (high) | h03-mcp-server, h09-subscriptions | – | – |  |
| h16-tools-act-extra | 2 | todo | Cursor DeepSeek Flash (high) | h05-tools-act, g03-actor-equipment, g04-actor-orders, g07-plots, g14-kingdom-mutators | – | – |  |
| r01-triggers | 3 | todo | Cursor Grok 4.7 (high) | h08-event-bus, h06-mana, h05-tools-act, h12-stats-reader | – | – |  |
| r02-prophecies | 3 | needs-refine | Mistral Vibe Mistral Large 4 (high) | r01 | – | – |  |
| r03-prayers | 3 | needs-refine | Cursor Grok 4.7 (high) | h12, h06, r01 | – | – |  |
| r04-bets | 2 | needs-refine | Mistral Vibe GLM 5.3 (high) | r01 | – | – |  |
| r05-scenarios | 3 | needs-refine | Cursor Grok 4.7 (high) | r01, h11 | – | – |  |
| r06-champions | 3 | needs-refine | Cursor Grok 4.7 (high) | g02, g04, g12, h05 | – | – |  |
| c05-memory | 3 | needs-refine | Antigravity Hydrogen (high) | h03 | – | – |  |
| c06-world-bible | 2 | needs-refine | Mistral Vibe Mistral Large 4 (high) | h03 | – | – |  |
| l01-books-authoring | 2 | needs-refine | Antigravity Hydrogen (medium) | g09, c06 | – | – |  |
| l02-naming | 2 | needs-refine | Mistral Vibe GLM 5.3 (high, low-context) | g08, g14 | – | – |  |

## Phase 5

| WP | Depth | State | Target | Depends on | Branch | PR | Notes |
|---|---|---|---|---|---|---|---|
| r07-human-god | 2 | needs-refine | Mistral Vibe GLM 5.3 (high) | o06 | – | – |  |
| p09-recaps | 2 | needs-refine | Antigravity Hydrogen (medium) | h13, c05 | – | – |  |
| p10-news | 2 | needs-refine | Antigravity Hydrogen (medium) | h08, o05 | – | – |  |
| p11-interviews | 2 | needs-refine | Antigravity Hydrogen (medium) | g02, c03, g12 | – | – |  |
| o06-dashboard | 3 | needs-refine | Antigravity Hydrogen (high) | o01, h10, h06, h02 | – | – |  |
| o07-family-tree | 3 | needs-refine | Antigravity Hydrogen (high) | g08, o01 | – | – |  |
| a01-twitch | 3 | needs-refine | Antigravity Hydrogen (high) | h08 | – | – | uv.lock resolved twitchio 3.3.2 (API rewrite) from >=2.10; pin or adapt during refine |
| a02-youtube | 3 | needs-refine | Antigravity Hydrogen (high) | h08 | – | – |  |
| a03-voting | 3 | needs-refine | Antigravity Hydrogen (high) | a01 or a02, o01, h05 | – | – |  |
| a04-voice-commands | 3 | needs-refine | Antigravity Hydrogen (high) | c04 | – | – |  |
| l03-wiki-export | 3 | needs-refine | Antigravity Hydrogen (high) | g08, l01, h12, c06 | – | – |  |
| v01-benchmark | 4 | needs-refine | Codex sol (high) | h14, r05 | – | – |  |

## Open decisions that block work

See DECISIONS.md §Open. None blocks Wave 1. O-01/O-02 (art style, image model) block c02 portraits beyond the `solid_color` and `local_file` backends. O-03 (LLMs and cost caps) blocks h14. O-08 is resolved: web research goes to Antigravity Hydrogen.
