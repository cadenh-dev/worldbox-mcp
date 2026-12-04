# Status

Owned by the orchestrating agent. Delegated agents never edit this file. Update it after every launch, gate and merge (HANDOFF.md §5).

States: `todo` (dependencies not accepted) · `ready` (can launch) · `needs-refine` (run a design unit first, HANDOFF.md §6) · `running` · `review` · `accepted-build` (C#: built and tested without the game) · `accepted-live` (C#: live checks passed) · `accepted` (Python/web) · `blocked`.

Last update: 2026-12-04. Pipelined waves: Phase 0 done except f03 (in re-review); Phase 1 and 2 units building or in review. Targets follow the fleet routing matrix in HANDOFF.md §2 (re-read on DESKTOP-BQN5VN2: Claude roles on Claude Zach, Kiro on Haiku 5.5, tier E and the DeepSeek low-context slot on Mistral Vibe). The plan is committed on branch `ai-god-plan`, not on `main`. `origin` has it up to c5c33ed; later commits are local until the user asks for a push.

## Phase 0

| WP | Depth | State | Target | Depends on | Branch | PR | Notes |
|---|---|---|---|---|---|---|---|
| f01-scaffold | 2 | accepted-build | Cursor DeepSeek Flash (high) | – | wp/f01-scaffold-r2 (cd1106f) | – | Merged into ai-god-plan. Gates: Kiro PASS x2, Sonnet approve after 1 fix round. Contract fix b05f782. Open nits for a Kiro test-hardening unit: pin the CHOOSE_MODEL placeholder in a test; Iterator[str] on probe_package |
| f02-contracts | 3 | accepted | Cursor Grok 4.7 (high) | f01-scaffold | wp/f02-contracts-r2 (7dd6e96) | – | Merged. Kiro K3 override (EventMatch open keys, approved by Sonnet), Sonnet approve after 1 fix round, Opus sign-off (shared interface). Contract decisions fc19c58, fea4372, 6.1 typing. Follow-up x02: EventMatch strict types (no bool/str coercion), finite params values and LlmResponse.usd, schema minimum for patron int, sharper fixture pins |
| f03-fake-bridge | 3 | review | Cursor DeepSeek Flash (max) | f02-contracts | wp/f03-fake-bridge-r3 | – | Fix round 1 done at 7087ac1 (B1, B2 and the should-fixes). Sonnet re-review: changes (M1 ping never settles a pending load; M2 world_loading at the main menu; M3 stale ext keys after a load; M4 render_save on sets and bytes; lows L1-L8). M5 settled by h01-r2 (health returns the inner result); L1 adopted: world_loaded precedes a playable world. Fix round 2 (last) running on Mistral Vibe GLM 5.3 (overflow swap: Cursor over cap, OpenCode instance disabled). Critical path: g01, g02, g05, g06, g13, h02 merge after it |
| f04-bridge-core | 4 | accepted-build | Codex sol (high) | f01-scaffold | wp/f04-bridge-core-r2 (8c61402) | – | Merged. Kiro PASS x2, Sonnet approve after 1 fix round, Opus sign-off (plugin core). Live check queued (LIVE_TESTS.md f04: registration line, ping at menu, GAME_REJECTED at menu, year, root alive). Follow-up nits: add RootProbe only after CommandLoader.Load succeeds; log each LoaderExceptions entry; read age id once in WorldTimeCommand |
| f05-live-baseline | 1 | ready | Human | – | – | – | human; LIVE_TESTS.md. WorldBox 0.51.2 + BepInEx + WorldBoxBridge 0.6.0 + UnlockEverything installed, game not started yet |
| x01-foundation-hardening | 3 | accepted-build | Codex sol (high) | f01-scaffold, f04-bridge-core | wp/x01-foundation-hardening (1d8e3ea) | – | Merged. Kiro PASS, Sonnet approve (17/17), Opus sign-off. Follow-up x01b: canary at AiGodBridge root, Suggest input cap, f04_ping retry BUSY/MAIN_THREAD_TIMEOUT, schema clone, RootProbe disable after log |
| x01b-hardening-followup | 2 | accepted-build | Codex sol (high) | x01 | wp/x01b-hardening-followup (756a54d) | – | Merged and deployed. Parent mechanical check, Sonnet approve (canary proven to fail CS0234 in a command namespace). Optional nits: a clone-isolation test; extend the canary list (Building, WorldTile, Clan, Culture) when a WP starts using those types; document the 64-char cap on Suggest.Top |
| x02-platform-and-contracts | 3 | accepted | Cursor Grok 4.7 (high) | x01-foundation-hardening, f02-contracts | wp/x02-platform-and-contracts-r2 (2723930) | – | Merged into ai-god-plan after fix round 1 (non-finite times and camera, bound tests, age_id, patron_kingdom_id, EventMatch message). Sonnet approve, Opus sign-off; make check on ai-god-plan 356 py, 74 C#. Follow-up nit: allow_inf_nan=False on the remaining floats (chart points, usd, budget, score, plot progress, discounts, StatCheck.value) in a later contract unit |
| x03-gpu-packaging | 2 | todo | (route at launch) | c03-tts-engine | 3 | accepted | Antigravity Hydrogen (high) | f02-contracts | wp/c03-tts-engine-r2 (c23d436) | – | Merged. Kiro PASS, Sonnet changes then approve after 1 fix round (thread-safe cache, speed/pitch bounds, warmup, CUDA fallback). Real Kokoro/Piper and GPU unverified (extra not installed; x03 adds a CUDA extra). Nits for the next touch: get_tts_cache max_entries mismatch warning, no index rewrite on cache hit, in-flight dedupe across engine instances, Piper SynthesisConfig ImportError path drops speed, deterministic sleep in the concurrency test |
| h01-hub-skeleton | 3 | review | Cursor Grok 4.7 (high) | f02-contracts | wp/h01-hub-skeleton-r2 | – | Kiro PASS. Sonnet: changes (remove the not-found sentinel; rebase on x02; health() returns the inner result; lazy token; lifespan closes ports; task crash logging; livecheck robustness; transport error detail; strict service discovery). Decisions D1-D3 in the fix brief, D4 noted in GAME_API 1. Fix round 1 running (6th Cursor builder: critical path); steered to add container.config_dir and add_shutdown_hook (E2 epic context, b51afe5 and 4296e7e) |

## Phase 1

| WP | Depth | State | Target | Depends on | Branch | PR | Notes |
|---|---|---|---|---|---|---|---|
| g01-chronicle | 3 | review | Codex astra (high) | f04-bridge-core, f03-fake-bridge | wp/g01-chronicle-r3 (07125e7) | – | Approved after fix round 2 (load-poll retries, own wait helper, Interlocked count). Merges right after f03. C#: needs live check |
| g02-actor-editor | 3 | review | Cursor DeepSeek Flash (max) | f04-bridge-core, f03-fake-bridge | wp/g02-actor-editor-r3 | – | Built at e9acda5. Kiro PASS. Fix round 1 (Codex astra) done at 0ed75b7: all 12 findings; parent mechanical PASS (113 C#, 467 py). Sonnet re-review: changes (Require must reject dead but undisposed actors; document the stun and repeated ids; live check event paging). Decisions in CONTRACTS 2.3 (0a00729): the editor stun is intended, repeated ids count once, dead actors are not found. Fix round 2 (last) running on Sonnet as escalation fixer (Codex at cap). At merge: add Sonnet's actor APIs to GAME_API 5. C#: needs live check |
| g05-laws-ages | 2 | review | Cursor DeepSeek Flash (high) | f04-bridge-core, f03-fake-bridge | wp/g05-laws-ages (a9ae79b) | – | Kiro PASS. Sonnet: changes (fake when default must go; wheel slot tracking; wheel opts into saved_ext_keys; premium cursed law in the fake; live check close-and-reopen prompts, when=next step, error probes, restore). C# side approved. Fix round queued until f03-r2 is accepted (needs saved_ext_keys). At merge: add Sonnet's law and age APIs to GAME_API 6. C#: needs live check |
| g06-diplomacy | 3 | review | Cursor Grok 4.7 (high) | f04-bridge-core, f03-fake-bridge | wp/g06-diplomacy-r2 | – | Built at baec3ef (85 C#, 331 py). Kiro PASS. Sonnet: changes (high: city_rebel preconditions; total-war types; live check cleanup and verification; fake parity). Decisions in CONTRACTS 2.5 (b51afe5): reject total wars, plot_id in the rebel result, alliance join without force. Fix round 1 running on Codex sol (overflow: Cursor over cap, routed up). At merge: add Sonnet's diplomacy and plot APIs to GAME_API 7 and 8. C#: needs live check |
| g13-map-grid | 3 | review | Cursor Grok 4.7 (high) | f04-bridge-core, f03-fake-bridge | wp/g13-map-grid-r2 | – | Built at a7b2597 (89 C#). Kiro PASS (ValueTuple flag overridden: tests are net8.0). Sonnet: changes (neutral kingdoms leak into the legend; sampling never chosen; ~ only on terrain; geometry undocumented; fake ownership drift; test and live check gaps). Decisions in CONTRACTS 2.12 (97b1253): tiles, ~ on every layer, . means no value, size-based full or sampled scan. Fix round 1 running on Codex astra (overflow: Cursor over cap, routed up). Follow-up for a later f03 cleanup: fixture water ids are not the game's (deep_ocean, close_ocean, shallow_waters). At merge: add Sonnet's map APIs to GAME_API 2. C#: needs live check |
| h02-god-registry | 3 | review | Cursor Grok 4.7 (high) | h01-hub-skeleton | wp/h02-god-registry-r2 | – | Built at be5dfff (87 god tests). Kiro PASS. Sonnet: changes (ROLE_GROUPS human rules and lore; duplicate tokens; reserved id human; strip tokens; identities(); patron warnings). Decisions in E2 (b51afe5): container.config_dir from h01-r2; missing gods.toml stops serve; h02's service resolves patrons in a background task and after each aigod_world_loaded; ToolSpec.roles None means the group table. Fix round 1 done (140 god tests; every finding and the patron task). Follow-up in the same round running: match the hub world_loaded type (CONTRACTS 3.2, 0dce193) and retry patrons for up to 60 s after a load. Only failure: h01's test_app builds the app without gods.toml; h01-r2 steered to give it a tmp config dir. Then mechanical check and Sonnet re-review |
| h03-mcp-server | 4 | review | Codex sol (high) | h02-god-registry | wp/h03-mcp-server (c90a768) | – | Built (12 MCP tests; make check 606 passed, the 1 expected h01 route-count failure). Kiro PASS except a missing load_all test (folded into Gate 2). Sonnet running. Gate 2 notes: by_token is a snapshot (check is_enabled per call), reject empty roles sets at registration, re-check on top of h02-r2. Critical path for every tool WP |
| h04-tools-observe | 3 | todo | Cursor DeepSeek Flash (max) | h03-mcp-server, f03-fake-bridge | – | – |  |
| h05-tools-act | 3 | todo | Cursor Grok 4.7 (high) | h03-mcp-server, f03-fake-bridge | – | – |  |
| h06-mana | 3 | todo | Cursor Grok 4.7 (high) | h03-mcp-server | – | – |  |
| h07-time-control | 2 | todo | Mistral Vibe DeepSeek Flash (high, low-context) | h03-mcp-server | – | – |  |
| h08-event-bus | 3 | running | Cursor Grok 4.7 (high) | h01-hub-skeleton, f03-fake-bridge | wp/h08-event-bus | – | Pipelined from 10e09f9 + h01 + f03-r2 + g01-r3; persisted cursor with game-restart detection (CONTRACTS 2.2); steered: read the clock lazily, subscribe(callable), raw aigod_world_loaded becomes hub world_loaded |
| h09-subscriptions | 3 | todo | Cursor DeepSeek Flash (max) | h08-event-bus, h03-mcp-server | – | – |  |
| h10-decision-log | 2 | todo | Mistral Vibe GLM 5.3 (high, low-context) | h03-mcp-server | – | – |  |
| h11-snapshots | 3 | todo | Cursor Grok 4.7 (high) | h05-tools-act, h08-event-bus | – | – |  |
| h12-stats-reader | 3 | review | Mistral Vibe GLM 5.3 (max) | h01-hub-skeleton | wp/h12-stats-reader-r3 | – | Part 1 built (e9177a4). Fix round 1 done at c14b84a (rowid cursor, deferred copy sweep, lock scope, series cap, alive_only, error paths); parent mechanical PASS (421 py). Sonnet re-review: changes (a re-copy between snapshot_copy and connect; docs and tests for vacuum and stale grace; shutdown hook). Fix round 2 (last) running on Sonnet as escalation fixer (Mistral Vibe at cap). Part 2 (tools/history.py via asyncio.to_thread) after h03 |
| h15-persona-prompts | 2 | todo | Antigravity Hydrogen (medium) | h04-tools-observe, h05-tools-act | – | – |  |

## Phase 2

| WP | Depth | State | Target | Depends on | Branch | PR | Notes |
|---|---|---|---|---|---|---|---|
| g10-camera-director | 4 | todo | Codex sol (high) | f04-bridge-core | – | – | C#: needs live check. Needs f04's live "root alive" check first |
| g11-ui-layers | 3 | review | Codex astra (high) | f04-bridge-core | wp/g11-ui-layers (4ee6e69) | – | Built (81 C#, 475 py). Ten layers via PlayerConfig map_*_layer settings and the matching GodPower toggles; display mode kept when switching off. Kiro PASS. Sonnet running. At merge: add the layer table and APIs to GAME_API 11. C#: needs live check |
| g12-markers | 4 | todo | Codex sol (high) | f04-bridge-core | – | – | C#: needs live check. Needs f04's live "root alive" check first |
| h13-highlights | 3 | todo | Cursor Grok 4.7 (high) | h08-event-bus, h12-stats-reader | – | – |  |
| c01-character-sheets | 3 | todo | Antigravity Hydrogen (high) | h02-god-registry | – | – | Deferred until h03 is built: its create_character tool needs the registry, and the character_needed hub event must be added to CONTRACTS 3.2 first |
| c02-image-engine | 3 | todo | Antigravity Hydrogen (high) | c01-character-sheets | – | – |  |
| c03-tts-engine | 3 | review | Antigravity Hydrogen (high) | f02-contracts | wp/c03-tts-engine | – | Launched from 1c7478d; steered for D-17 device auto/cpu/cuda. Builder done at b34b36d (267 passed, 4 skipped without the tts extra). Gate 1 (Kiro) PASS. Gate 2 (Sonnet): changes (blocker: cache/engine thread safety). Decisions in CONTRACTS 5.1/7 and c04 spec. Fix round 1 done at c23d436 (284 passed, 4 skipped); mechanical check by the parent PASS. Gate 2 re-review (Sonnet, medium) running |
| c04-speech-queue | 3 | todo | Antigravity Hydrogen (high) | c03-tts-engine, p01-cue-clock, o01-overlay-server | – | – |  |
| p01-cue-clock | 3 | review | Mistral Vibe GLM 5.3 (max) | h01-hub-skeleton | wp/p01-cue-clock-r2 | – | Built at a7a5197 (38 cue tests). Kiro PASS. Sonnet: changes (add and close race finish; chapter task dies on one error; start_recording not atomic and Windows os.replace sharing; no resume of an existing cues.jsonl; the stop-then-finish trap). Decisions in E5 (25fab16): PRIORITY 1, one recording per episode, stop returns the final time, unique temp names; notes for p02, p03, p04. h08 steered to read the clock lazily and keep subscribe(callable). Fix round 1 running on Mistral Vibe |
| p02-obs | 3 | todo | Cursor Grok 4.7 (high) | p01-cue-clock | – | – |  |
| p12-director | 3 | todo | Cursor Grok 4.7 (high) | g10-camera-director, g11-ui-layers, h08-event-bus, p01-cue-clock | – | – |  |
| o01-overlay-server | 3 | running | Cursor Grok 4.7 (high) | h01-hub-skeleton | wp/o01-overlay-server | – | Pipelined from 10e09f9 + h01 |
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
| g07-plots | 3 | running | Cursor DeepSeek Flash (max) | f04-bridge-core | wp/g07-plots | – | Pipelined from 10e09f9 + f03-r2. C#: needs live check |
| g08-meta-reads | 3 | running | Cursor Grok 4.7 (high) | f04-bridge-core | wp/g08-meta-reads | – | Area MetaObjects. Pipelined from 10e09f9 + f03-r2. C#: needs live check |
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
