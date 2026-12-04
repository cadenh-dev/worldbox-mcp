# Status

Owned by the orchestrating agent. Delegated agents never edit this file. Update it after every launch, gate and merge (HANDOFF.md §5).

States: `todo` (dependencies not accepted) · `ready` (can launch) · `needs-refine` (run a design unit first, HANDOFF.md §6) · `running` · `review` · `accepted-build` (C#: built and tested without the game) · `accepted-live` (C#: live checks passed) · `accepted` (Python/web) · `blocked`.

Last update: 2026-12-04 16:05 (Sonnet re-reviews running: r01, g04, c05; p02 fix round on Codex sol (overflow; Mistral full); h15 approved, merges after h04-r2; Mistral 4 of 4: h04 fix, g03 fix, h13, h09; Codex 1 of 2; Antigravity 0 of 2). Merged today: x02, h01, h12 parts 1 and 2, p01, f03, g01, g02, g06, g08, g11, g13, h02, h03, c01, h07, g09, g14, g10, g12, g07, h08, h05, h06 (make check 1876 py, 517 C#; deployed incl. g07, g09, g10, g12, g14); Codex limited until 15:25; AiGodBridge deployed with g01, g02, g06, g08, g11, g13 for live checks. Routing (10:40, user rule): Cursor is out for weeks and Grok is not used; every Cursor-targeted WP builds on Mistral Vibe DeepSeek V4.1 Flash (thinking max), Mistral cap 4 (HANDOFF 2). Claude and Codex limits reset at 10:00/10:03. User rule (11:00): never use Claude Caden for subtasks (HANDOFF 2.2).

## Phase 0

| WP | Depth | State | Target | Depends on | Branch | PR | Notes |
|---|---|---|---|---|---|---|---|
| f01-scaffold | 2 | accepted-build | Cursor DeepSeek Flash (high) | – | wp/f01-scaffold-r2 (cd1106f) | – | Merged into ai-god-plan. Gates: Kiro PASS x2, Sonnet approve after 1 fix round. Contract fix b05f782. Open nits for a Kiro test-hardening unit: pin the CHOOSE_MODEL placeholder in a test; Iterator[str] on probe_package |
| f02-contracts | 3 | accepted | Cursor Grok 4.7 (high) | f01-scaffold | wp/f02-contracts-r2 (7dd6e96) | – | Merged. Kiro K3 override (EventMatch open keys, approved by Sonnet), Sonnet approve after 1 fix round, Opus sign-off (shared interface). Contract decisions fc19c58, fea4372, 6.1 typing. Follow-up x02: EventMatch strict types (no bool/str coercion), finite params values and LlmResponse.usd, schema minimum for patron int, sharper fixture pins |
| f03-fake-bridge | 3 | accepted | Cursor DeepSeek Flash (max) | f02-contracts | wp/f03-fake-bridge-r3 (03c7a95) | – | Merged after fix round 2 (Mistral Vibe GLM 5.3 overflow). Sonnet approve; downstream branches all pass on r3. Follow-up: load_world bytes branch should report path null like upstream |
| f04-bridge-core | 4 | accepted-build | Codex sol (high) | f01-scaffold | wp/f04-bridge-core-r2 (8c61402) | – | Merged. Kiro PASS x2, Sonnet approve after 1 fix round, Opus sign-off (plugin core). Live check queued (LIVE_TESTS.md f04: registration line, ping at menu, GAME_REJECTED at menu, year, root alive). Follow-up nits: add RootProbe only after CommandLoader.Load succeeds; log each LoaderExceptions entry; read age id once in WorldTimeCommand |
| f05-live-baseline | 1 | ready | Human | – | – | – | human; LIVE_TESTS.md. WorldBox 0.51.2 + BepInEx + WorldBoxBridge 0.6.0 + UnlockEverything installed, game not started yet |
| x01-foundation-hardening | 3 | accepted-build | Codex sol (high) | f01-scaffold, f04-bridge-core | wp/x01-foundation-hardening (1d8e3ea) | – | Merged. Kiro PASS, Sonnet approve (17/17), Opus sign-off. Follow-up x01b: canary at AiGodBridge root, Suggest input cap, f04_ping retry BUSY/MAIN_THREAD_TIMEOUT, schema clone, RootProbe disable after log |
| x01b-hardening-followup | 2 | accepted-build | Codex sol (high) | x01 | wp/x01b-hardening-followup (756a54d) | – | Merged and deployed. Parent mechanical check, Sonnet approve (canary proven to fail CS0234 in a command namespace). Optional nits: a clone-isolation test; extend the canary list (Building, WorldTile, Clan, Culture) when a WP starts using those types; document the 64-char cap on Suggest.Top |
| x02-platform-and-contracts | 3 | accepted | Cursor Grok 4.7 (high) | x01-foundation-hardening, f02-contracts | wp/x02-platform-and-contracts-r2 (2723930) | – | Merged into ai-god-plan after fix round 1 (non-finite times and camera, bound tests, age_id, patron_kingdom_id, EventMatch message). Sonnet approve, Opus sign-off; make check on ai-god-plan 356 py, 74 C#. Follow-up nit: allow_inf_nan=False on the remaining floats (chart points, usd, budget, score, plot progress, discounts, StatCheck.value) in a later contract unit |
| x04-pipeline-ports | 4 | accepted | Sonnet (Claude Caden, escalation fixer) | h03-mcp-server | wp/x04-pipeline-ports-b (b81d991) | – | Merged (Sonnet approve, Opus sign-off). Decisions in CONTRACTS 3.2 and 7 (f718ac2): unknown world time is 0; settled only after check. Follow-ups: validate ActionRecord.year; log the commit exception on cancel; optional last-known world-time cache |
| x03-gpu-packaging | 2 | todo | (route at launch) | c03-tts-engine | – | – | A tts-cuda extra for GPU PCs (D-17) |
| c03-tts-engine | 3 | accepted | Antigravity Hydrogen (high) | f02-contracts | wp/c03-tts-engine-r2 (c23d436) | – | Merged. Kiro PASS, Sonnet changes then approve after 1 fix round (thread-safe cache, speed/pitch bounds, warmup, CUDA fallback). Real Kokoro/Piper and GPU unverified (extra not installed; x03 adds a CUDA extra). Nits for the next touch: get_tts_cache max_entries mismatch warning, no index rewrite on cache hit, in-flight dedupe across engine instances, Piper SynthesisConfig ImportError path drops speed, deterministic sleep in the concurrency test |
| h01-hub-skeleton | 3 | accepted | Cursor Grok 4.7 (high) | f02-contracts | wp/h01-hub-skeleton-r2 (9e18597) | – | Merged after fix round 1 (config_dir, add_shutdown_hook, Episode.save, lazy token, make_test_config_dir). Follow-ups: walk_packages onerror; catch ValueError on non-UTF-8 bodies; document hook vs aclose; inspect.isawaitable for aclose; join a relative game.dir to the repo root |

## Phase 1

| WP | Depth | State | Target | Depends on | Branch | PR | Notes |
|---|---|---|---|---|---|---|---|
| g01-chronicle | 3 | accepted-build | Codex astra (high) | f04-bridge-core, f03-fake-bridge | wp/g01-chronicle-r3 (07125e7) | – | Merged (integration fix: global::MapBox in WorldLogPatch for the canary). Deployed. C#: needs live check |
| g02-actor-editor | 3 | accepted-build | Cursor DeepSeek Flash (max) | f04-bridge-core, f03-fake-bridge | wp/g02-actor-editor-r3 (0c1f6a4) | – | Merged and deployed. At the next GAME_API touch: Sonnet's actor APIs into §5. C#: needs live check |
| g05-laws-ages | 2 | accepted-build | Cursor DeepSeek Flash (high) | f04-bridge-core, f03-fake-bridge | wp/g05-laws-ages-r2 (48f0e48) | – | Merged and deployed (Sonnet approve on Claude Caden after fix round 1). Follow-ups: LawSwitches unchanged-value comment wording; live check when=next could queue a different age. At the next GAME_API touch: §6 law and age APIs incl. getNextSlotIndex wrap. C#: needs live check |
| g06-diplomacy | 3 | accepted-build | Cursor Grok 4.7 (high) | f04-bridge-core, f03-fake-bridge | wp/g06-diplomacy-r3 (d704235) | – | Merged and deployed. At the next GAME_API touch: §7 and §8 additions. C#: needs live check |
| g13-map-grid | 3 | accepted-build | Cursor Grok 4.7 (high) | f04-bridge-core, f03-fake-bridge | wp/g13-map-grid-r2 (c3263c6) | – | Merged and deployed. Live timing tunes FullScanMaxTiles. C#: needs live check |
| h02-god-registry | 3 | accepted | Cursor Grok 4.7 (high) | h01-hub-skeleton | wp/h02-god-registry-r2 (a8ae368) | – | Merged. x04 adds human_identity() |
| h03-mcp-server | 4 | accepted | Codex sol (high) | h02-god-registry | wp/h03-mcp-server-r2 (0254c7f) | – | Merged after fix round 1. Follow-ups in x04 (running on Sonnet): ports into contracts/ports.py, bounded post-commit tail, cancellation re-raise, settled only after check, human_identity, god_action fields |
| h04-tools-observe | 3 | running | Mistral Vibe DeepSeek V4.1 Flash (max) | h03-mcp-server, f03-fake-bridge | wp/h04-tools-observe (3148b6e) | – | Kiro K1/K2 PASS (K3 test gaps); Sonnet Gate 2 changes. 15:05 fix round 1 sent to the builder thread (Mistral DeepSeek; off-peak gate clear) on wp/h04-tools-observe-r2 with the HANDOFF 8 fix list |
| h05-tools-act | 3 | accepted | Sonnet overflow (Claude Zach; Codex limited) | h03-mcp-server, f03-fake-bridge | wp/h05-tools-act-s (50312c3) | – | Merged (Sonnet overflow build; Sonnet approve incl. the stopped pass-through fix). Integration fix: test config folder writes importance.toml. Kiro K3 extra-keys override. Follow-ups: real-ledger end-to-end test; edit_actor two-step partial failure; a first-segment stop with 0 accepted pulses keeps the mana; pipeline refund on cancel mid-sweep |
| h06-mana | 3 | accepted | Mistral Vibe DeepSeek V4.1 Flash (max; was Cursor Grok) | h03-mcp-server | wp/h06-mana-r2 (5df9fce) | – | Merged after fix round 1 (Mistral DeepSeek). Sonnet approve. Integration fix: mana service test config folder writes importance.toml. make check 1876 py, 517 C#. Follow-ups: refund should settle before the _record await (cancel window); tier FIFO can swap tiers between concurrent same-amount calls (cosmetic) |
| h07-time-control | 2 | accepted | Mistral Vibe Mistral Large 4 (high) | h03-mcp-server | wp/h07-time-control-r2 (edcb727) | – | Merged after fix round 1 (Codex sol): god-only rotation, resolve/TTL 300 s/cap 20/one per god/superseded, in-flight flag, auto-apply claim. Sonnet approve. Follow-ups: a handler hung after check keeps the turn busy (grace reclaim); resolve deletes the request before apply (keep it open on bridge failure?); expired requests publish no terminal time_changed |
| h08-event-bus | 3 | accepted | Mistral Vibe DeepSeek V4.1 Flash (max; was Cursor Grok) | h01-hub-skeleton, f03-fake-bridge | wp/h08-event-bus-r3 (d7c4d32) | – | Merged after fix round 2 (Mistral DeepSeek). Sonnet approve. Integration fix 15a9f09: config folders need importance.toml (write_test_importance; E2 tests rule). make check 1633 py, 517 C#. Follow-up: a failed cursor save is not retried until the cursor advances (dirty flag). power_categories needs the live catalog check |
| h09-subscriptions | 3 | running | Cursor DeepSeek Flash (max) | h08-event-bus, h03-mcp-server | – | – | 15:05 launched on Mistral Vibe DeepSeek V4.1 Flash (max; Cursor target out; off-peak gate clear), wp/h09-subscriptions from 03c5ce8. Critical path for h14 |
| h10-decision-log | 2 | accepted | Mistral Vibe GLM 5.3 (high, low-context) | h03-mcp-server | wp/h10-decision-log-r3 (63fe508) | – | Merged (Sonnet approve after fix round 1 by Codex astra): next_seq reserves, torn tail truncated, pipeline always publishes god_action. make check on ai-god-plan 1166 py, 241 C# |
| h11-snapshots | 3 | todo | Cursor Grok 4.7 (high) | h05-tools-act, h08-event-bus | – | – |  |
| h12-stats-reader | 3 | accepted | Mistral Vibe GLM 5.3 (max) | h01-hub-skeleton | wp/h12-history-tools-r2 (ca98889) | – | Part 1 and part 2 merged (part 2 after fix round 1 on Mistral GLM: StatsReader.count_log, world wars from the log, honest descriptions; Sonnet approve). Follow-ups: close() keeps unlinkable copies; deleted cache_dir is INTERNAL; count_log([]) is BAD_ARGS. Live checks in LIVE_TESTS (ec63c33) |
| h15-persona-prompts | 2 | review | Antigravity Hydrogen (medium) | h04-tools-observe, h05-tools-act | wp/h15-persona-prompts-r2 (794b142) | – | Sonnet approve after fix round 1 (antigravity_zach). Merge waits for h04-r2: the branch contains unreviewed h04 r1 (pipelined), so it merges right after h04-r2 is accepted (a premature merge was undone locally before any push). Integration fix ready: test_server.py list_prompts expects the 4 god packs; gods.example.toml persona ids benevolent_gardener, disaster_director. Nit: unused god.patron_kingdom context key |

## Phase 2

| WP | Depth | State | Target | Depends on | Branch | PR | Notes |
|---|---|---|---|---|---|---|---|
| g10-camera-director | 4 | accepted-build | Codex sol (high) | f04-bridge-core | wp/g10-camera-director-r2 (47686f7) | – | Merged after fix round 1 (Codex sol). Sonnet re-review: changes for one line (expected Harmony target count 9 -> 8, verified in the 0.51.2 decompile); fixed by the orchestrator (47686f7). make check on ai-god-plan 1482 py, 344 C#. GAME_API 10 updated (1526db3). C#: deployed 11:16; needs live check |
| g11-ui-layers | 3 | accepted-build | Codex astra (high) | f04-bridge-core | wp/g11-ui-layers-r2 (1ce7018) | – | Merged and deployed. Follow-ups in the earlier note. At the next GAME_API touch: §11 table. C#: needs live check |
| g12-markers | 4 | accepted-build | Codex sol (high) | f04-bridge-core | wp/g12-markers-r2 (ebb0662) | – | Merged after fix round 2 (Codex astra). Final Sonnet approve; the cleanup prompt follow-up (select Life Eraser so click_started_at refreshes) fixed by the orchestrator (ebb0662). Integration fix: the no-g02 test simulates UNKNOWN_COMMAND. make check 1530 py, 453 C#. GAME_API 12 updated. Follow-up: bubble horizontal culling uses the anchor before the box slides inward. C#: deployed 11:16; needs live check |
| h13-highlights | 3 | running | Cursor Grok 4.7 (high) | h08-event-bus, h12-stats-reader | – | – | 15:05 launched on Mistral Vibe DeepSeek V4.1 Flash (max; Cursor Grok target out; off-peak gate clear), wp/h13-highlights from 2cce00a |
| c01-character-sheets | 3 | review | Antigravity Hydrogen (high) | h02-god-registry | wp/c01-character-sheets-r2 (cc85365) | – | Fix round 1 done (enabled gods only; corrupt sheets skipped; per-god lock, mkstemp + os.replace retry; color separation best-candidate; archive and show fixes). Parent mechanical PASS (1161 py). Sonnet re-review running |
| c02-image-engine | 2 | accepted | Antigravity Hydrogen (high) | c01-character-sheets | wp/c02-image-engine-r2 (132d9a7) | – | Merged after fix round 1 (Mistral DeepSeek). Sonnet approve. make check 1915 py, 517 C#. Nits: no regression test for a path-like prompt in LocalFileImages; small get-then-save race in ensure_portraits (version covers it); image_call_error keeps the SDK exception as __cause__ (do not log full tracebacks). Scope: 2196937 adds ImagesConfig.model per CONTRACTS 9.1 (accepted) |
| c04-speech-queue | 3 | accepted | Antigravity Hydrogen (high, antigravity_zach) | c03-tts-engine, p01-cue-clock, o01-overlay-server | wp/c04-speech-queue-r2 (1ac131e) | – | Merged (Sonnet approve after fix round 1). Integration fix: speech tests write importance.toml; bubble test simulates a bridge without aigod_marker_show. make check 2067 py, 517 C#. Follow-ups: clear() should refund rate-limit slots; h01 startup-hook registry for warmup failure (CONTRACTS 7). Needs real TTS, speakers and OBS |
| p01-cue-clock | 3 | accepted | Mistral Vibe GLM 5.3 (max) | h01-hub-skeleton | wp/p01-cue-clock-r2 (ea8e10c) | – | Merged after fix round 1 (integration fix: service tests use make_test_config_dir). Follow-ups: tighten torn-line index; closed file on reload (p02 decides); Clock Protocol final_rec_time; p02 may switch to Episode.save |
| p02-obs | 3 | running | Mistral Vibe DeepSeek V4.1 Flash (max) | p01-cue-clock | wp/p02-obs (d817316) | – | Sonnet Gate 2 changes (H1 clock re-anchor, M1 reconnect, M2 empty scene names, M3 600 -> NOT_FOUND, M4 chapter disable codes; L2, L4, L6 included; L1, L3 follow-ups). Fix round 1 on Codex sol (pre-approved fix overflow; Mistral full), wp/p02-obs-r2 |
| p12-director | 3 | todo | Cursor Grok 4.7 (high) | g10-camera-director, g11-ui-layers, h08-event-bus, p01-cue-clock | – | – |  |
| o01-overlay-server | 3 | accepted | Cursor Grok 4.7 (high; now Antigravity for the fix) | h01-hub-skeleton | wp/o01-overlay-server-r2 (62c7b2d) | – | Merged after c02 (Sonnet approve after fix round 1). make check 2030 py. Nits: ws.js resets backoff on the first message; no test that writer tasks are gone after detach. Needs a browser or OBS look |
| o02-talking-heads | 3 | accepted | Antigravity Hydrogen (high) | o01-overlay-server, c02-image-engine | wp/o02-talking-heads-r2 (f99dce9) | – | Merged (Sonnet approve after fix round 1, Codex astra). make check 2031 py. Nits: stale 'websocket omits role' comment; failed URL stays failed for the card's life; speaking glow may touch the caption zone; heads dock (bottom 52px) overlaps the o05 ticker band by 4 px. Needs a browser or OBS look |
| o03-captions-titles | 2 | accepted | Antigravity Hydrogen (medium) | o01-overlay-server | wp/o03-captions-titles-r2 (77aacfc) | – | Merged (Sonnet approve after fix round 1). make check 2037 py. Nits: per-style title queue has no cap; blank title with no age_id fails validation. Needs a browser or OBS look |

## Phase 3

| WP | Depth | State | Target | Depends on | Branch | PR | Notes |
|---|---|---|---|---|---|---|---|
| p03-subtitles | 2 | needs-refine | Mistral Vibe Mistral Large 4 (high) | p01 | – | – |  |
| p04-timeline-export | 4 | needs-refine | Codex sol (high) | p01, h13, p03 | – | – |  |
| p05-timelapse | 3 | needs-refine | Cursor Grok 4.7 (high) | g10, g11 | – | – |  |
| p06-shorts | 3 | needs-refine | Antigravity Hydrogen (high) | h13, p03 | – | – |  |
| p07-thumbnails | 2 | needs-refine | Antigravity Hydrogen (medium) | g10, g11, c02 | – | – |  |
| p08-music-sfx | 3 | needs-refine | Mistral Vibe Mistral Large 4 (high) | p01, h08 | – | – |  |
| o04-charts | 3 | accepted | Antigravity Hydrogen (high) | o01, h12 | wp/o04-charts (c46bf16) | – | Merged (Sonnet approve). make check 2093 py, 517 C#. Expanded by Opus with dataviz rules. Nits: resolve names after the reader (wasted bridge calls on bad field); cue_log.add failure after the chart was sent; long end labels may spill; legend wrap at 5 series. Needs a browser or OBS look |
| o05-ticker | 2 | accepted | Antigravity Hydrogen (medium) | o01, h08 | wp/o05-ticker-r2 (39fdd7b) | – | Merged after Sonnet changes, fixed by the orchestrator (48 px band clears the heads dock; episode_started sends an empty ticker; flush logs send errors); Sonnet said no re-review needed. make check 2109 py, 517 C#. Nits: default 1 s interval untested; provide test does not check run_ticker. Needs a browser or OBS look |

## Phase 4

| WP | Depth | State | Target | Depends on | Branch | PR | Notes |
|---|---|---|---|---|---|---|---|
| g03-actor-equipment | 3 | running | Mistral Vibe DeepSeek V4.1 Flash (max) | g02-actor-editor | wp/g03-actor-equipment (9e51b12) | – | Built on Mistral DeepSeek (32 fake tests). 15:05 decision sent to the builder thread: one-line g02 fake equipment change allowed, drop the faking wrappers, merge ai-god-plan. Then Kiro and Sonnet. material is not supported in 0.51.2 |
| g04-actor-orders | 3 | review | Mistral Vibe DeepSeek V4.1 Flash (max) | g02-actor-editor | wp/g04-actor-orders-r2 (8fcc4f9) | – | Fix round 1 (Codex astra) done: live check spawns and verifies its own units; go_to mirrors the game move order (stopSleeping, cancelAllBeh, stopMovement, goTo); attack = cancelAllBeh, addAggro, startFightingWith; walk retries and displacement; fake unreachable tiles; int32 schema. Parent mechanical PASS (2115 py, 546 C#). Sonnet re-review running. At merge: CONTRACTS 2.3 strict-args sentence; GAME_API 5 entries |
| g07-plots | 3 | accepted-build | Mistral Vibe DeepSeek V4.1 Flash (max; was Cursor DeepSeek) | f04-bridge-core | wp/g07-plots-r3 (8b56ed6) | – | Merged after fix round 1 (Mistral DeepSeek). Sonnet approve. make check 1586 py, 517 C#. GAME_API 8 updated. Nits: 'plot could not start: plot could not start' for types without a no-target reason; no PlotMessages.NoTarget test; garbled test name; non-numeric AIGOD_PLOT_AUTHOR_ID ignored silently. C#: deployed; needs live check |
| g08-meta-reads | 3 | accepted-build | Cursor Grok 4.7 (high) | f04-bridge-core | wp/g08-meta-reads-r2 (db2113d) | – | Merged and deployed after fix round 1 (Sonnet overflow). Follow-ups: live check EXTRA_KEYS alliance founder_id; alliance founder may be dead. C#: needs live check |
| g09-books | 2 | accepted-build | Cursor DeepSeek Flash (high) | f04-bridge-core | wp/g09-books-r2 (f29bc0c) | – | Merged after fix round 1 (Sonnet, Claude Zach): live check iterates leaders, language/culture shelf prompt, no-cleanup note; fake world-first order and type rules. Sonnet approve. GAME_API 9 updated (bce76b5). C#: deployed 11:16; needs live check |
| g14-kingdom-mutators | 2 | accepted-build | Cursor DeepSeek Flash (high) | f04-bridge-core | wp/g14-kingdom-mutators-r2 (77f5247) | – | Merged after fix round 1 (Codex astra): full palette walk with nearest-swatch restore, long-range color_index, army.getKingdom. Sonnet approve. GAME_API 9 updated (bce76b5). Nits: blank line in _restore; approximate restore passes with a note. Follow-up: g08 MetaAdapters.cs:295 repeats the wrong getKingdom comment. C#: deployed 11:16; needs live check |
| h14-runner | 4 | todo | Codex sol (high) | h03-mcp-server, h09-subscriptions | – | – |  |
| h16-tools-act-extra | 2 | todo | Cursor DeepSeek Flash (high) | h05-tools-act, g03-actor-equipment, g04-actor-orders, g07-plots, g14-kingdom-mutators | – | – |  |
| r01-triggers | 3 | review | Sonnet overflow (Claude Zach) | h08-event-bus, h06-mana, h05-tools-act, h12-stats-reader | wp/r01-triggers-r2 (3339c4e) | – | Fix round 1 (Codex sol) done: null-preserving persistence helper in rules/state.py, NOT_YOUR_TURN/COOLDOWN keep the trigger armed, every-warning, creation seq cutoff (reads bus _seq: under review), warn-once logging. Parent mechanical PASS (2213 py, 517 C#; 146 rules tests x3). Sonnet re-review running; then Opus sign-off; CONTRACTS 3.2 trigger_fired params and 6.2 max_fires 10 at merge |
| r02-prophecies | 3 | needs-refine | Mistral Vibe Mistral Large 4 (high) | r01 | – | – |  |
| r03-prayers | 3 | needs-refine | Cursor Grok 4.7 (high) | h12, h06, r01 | – | – |  |
| r04-bets | 2 | needs-refine | Mistral Vibe GLM 5.3 (high) | r01 | – | – |  |
| r05-scenarios | 3 | needs-refine | Cursor Grok 4.7 (high) | r01, h11 | – | – |  |
| r06-champions | 3 | needs-refine | Cursor Grok 4.7 (high) | g02, g04, g12, h05 | – | – |  |
| c05-memory | 3 | review | Antigravity Hydrogen (high) | h03-mcp-server | wp/c05-memory-r2 (560532d) | – | Fix round 1 (antigravity) done: split on 
 only, real shutdown-cap test, boundary accepts, atomic retry test, read bounds, tail read of events.jsonl, '#' escape, CLI skips disabled gods (25 tests x3). Parent mechanical PASS (2118 py, 517 C#). Sonnet re-review running |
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
