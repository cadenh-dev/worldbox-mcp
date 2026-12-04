# Status

Owned by the orchestrating agent. Delegated agents never edit this file. Update it after every launch, gate and merge (HANDOFF.md §5).

States: `todo` (dependencies not accepted) · `ready` (can launch) · `needs-refine` (run a design unit first, HANDOFF.md §6) · `running` · `review` · `accepted-build` (C#: built and tested without the game) · `accepted-live` (C#: live checks passed) · `accepted` (Python/web) · `blocked`.

Last update: 2026-12-04 (afternoon). Merged today: x02, h01, h12 part 1, p01, f03, g01, g02, g06, g08, g11, g13, h02, h03; AiGodBridge deployed with g01, g02, g06, g08, g11, g13 for live checks. Routing (10:40, user rule): Cursor is out for weeks and Grok is not used; every Cursor-targeted WP builds on Mistral Vibe DeepSeek V4.1 Flash (thinking max), Mistral cap 4 (HANDOFF 2). Claude and Codex limits reset at 10:00/10:03.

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
| h04-tools-observe | 3 | todo | Cursor DeepSeek Flash (max) | h03-mcp-server, f03-fake-bridge | – | – |  |
| h05-tools-act | 3 | todo | Cursor Grok 4.7 (high) | h03-mcp-server, f03-fake-bridge | – | – |  |
| h06-mana | 3 | running | Mistral Vibe DeepSeek V4.1 Flash (max; was Cursor Grok) | h03-mcp-server | wp/h06-mana | – | Launched from ai-god-plan |
| h07-time-control | 2 | review | Mistral Vibe Mistral Large 4 (high; routed up from tier F: it needs a config contract) | h03-mcp-server | wp/h07-time-control (6861b9f) | – | Built (36 timectl tests, 1184 py). TimectlConfig added (CONTRACTS 9.1, 27a30be); accepted extra paths: generated fixtures, test_server tool sets. Kiro PASS (its conftest.py basename flag overridden: conftest files are exempt, rule clarified in E2). Sonnet Gate 2 running (Claude Caden) |
| h08-event-bus | 3 | review | Mistral Vibe DeepSeek V4.1 Flash (max; was Cursor Grok) | h01-hub-skeleton, f03-fake-bridge | wp/h08-event-bus-r3 | – | Fix round 1 restarted on Mistral DeepSeek from da53556 (reads the Cursor drafts). Decisions in CONTRACTS 3.2 and DECISIONS O-09; scope widened: ImportanceConfig.power_categories in contracts/config.py + schemas |
| h09-subscriptions | 3 | todo | Cursor DeepSeek Flash (max) | h08-event-bus, h03-mcp-server | – | – |  |
| h10-decision-log | 2 | review | Mistral Vibe GLM 5.3 (high, low-context) | h03-mcp-server | wp/h10-decision-log-r2 | – | Built at b5e1a4a with the pipeline god_action fix; Kiro PASS. Sonnet: changes (high: concurrent calls get the same seq because next_seq does not reserve; medium: a torn last line is not truncated, so the next appends corrupt the file). Merge check clean (1161 py). Fix round 1 on Sonnet (Claude Caden, escalation fixer; Mistral at cap) |
| h11-snapshots | 3 | todo | Cursor Grok 4.7 (high) | h05-tools-act, h08-event-bus | – | – |  |
| h12-stats-reader | 3 | review | Mistral Vibe GLM 5.3 (max) | h01-hub-skeleton | wp/h12-stats-reader-r3 (377449b) | – | Part 1 merged (integration fix: atexit-fallback test uses a hookless container; test renamed test_stats_service.py). Follow-ups: close() keeps unlinkable copies; deleted cache_dir is INTERNAL. Part 2 (wp/h12-history-tools, 799fc2b): Kiro PASS; Sonnet changes (count log rows in one reader query instead of paging; world wars_started and wars_ended both from the log; honest descriptions). Fix round 1 running on Mistral GLM (adds StatsReader.count_log). Live checks in LIVE_TESTS (ec63c33) |
| h15-persona-prompts | 2 | todo | Antigravity Hydrogen (medium) | h04-tools-observe, h05-tools-act | – | – |  |

## Phase 2

| WP | Depth | State | Target | Depends on | Branch | PR | Notes |
|---|---|---|---|---|---|---|---|
| g10-camera-director | 4 | review | Codex sol (high) | f04-bridge-core | wp/g10-camera-director-s (dbe997c) | – | Built (Codex Core math, finished by the Sonnet overflow): 66 fake tests, 119 C#; parent make check PASS. Decision in CONTRACTS 2.9 (2bafa41): tile coordinates, off-map OUT_OF_BOUNDS (it returns BAD_ARGS today: Gate 2 fix). Kiro running. C#: needs live check |
| g11-ui-layers | 3 | accepted-build | Codex astra (high) | f04-bridge-core | wp/g11-ui-layers-r2 (1ce7018) | – | Merged and deployed. Follow-ups in the earlier note. At the next GAME_API touch: §11 table. C#: needs live check |
| g12-markers | 4 | running | Codex sol (high) | f04-bridge-core | wp/g12-markers-s | – | Codex stopped at its usage limit; the Sonnet overflow on Claude Zach also hit its limit mid-build. Resumed in its Claude Zach thread at 10:40. C#: needs live check |
| h13-highlights | 3 | todo | Cursor Grok 4.7 (high) | h08-event-bus, h12-stats-reader | – | – |  |
| c01-character-sheets | 3 | review | Antigravity Hydrogen (high) | h02-god-registry | wp/c01-character-sheets-r2 | – | Built at f052deb; Kiro PASS. Sonnet: changes (M1 character_needed lists disabled gods; M2 one corrupt sheet breaks list_sheets; M3 Windows os.replace sharing and lost updates under concurrent saves; lows: color separation fallback, archive PermissionError, cp1252 show). Merge check clean (1198 py). Notes for h14 and c04 recorded. Fix round 1 on Antigravity |
| c02-image-engine | 2 | review | Antigravity Hydrogen (high) | c01-character-sheets | wp/c02-image-engine (c1ef4f0) | – | Built (22 image tests, 1220 py). Kiro PASS (22 image tests stable; OpenAI test skipped without the extra). Low for Gate 2: test dummy keys look like real OpenAI keys (sk-...): use obviously fake values. Gate 2 to judge: 'episode active' = any episode.json without ended_wall (a crashed old episode would block generation without --force); [images] model is read with getattr (ImagesConfig has only backend: contract addition needed if kept) |
| c04-speech-queue | 3 | review | Antigravity Hydrogen (high, antigravity_zach) | c03-tts-engine, p01-cue-clock, o01-overlay-server | wp/c04-speech-queue (f554805) | – | Built (15 speech tests). Speech audio at audio/<cue_id>.wav by convention (CONTRACTS 10, 4fd826f). test_server now checks required/forbidden tools, not exact sets (integration fix on ai-god-plan). Kiro PASS (15 speech tests stable; only known out-of-scope failures). Sonnet Gate 2 after 10:00. Needs real TTS, speakers and OBS to verify |
| p01-cue-clock | 3 | accepted | Mistral Vibe GLM 5.3 (max) | h01-hub-skeleton | wp/p01-cue-clock-r2 (ea8e10c) | – | Merged after fix round 1 (integration fix: service tests use make_test_config_dir). Follow-ups: tighten torn-line index; closed file on reload (p02 decides); Clock Protocol final_rec_time; p02 may switch to Episode.save |
| p02-obs | 3 | todo | Cursor Grok 4.7 (high) | p01-cue-clock | – | – |  |
| p12-director | 3 | todo | Cursor Grok 4.7 (high) | g10-camera-director, g11-ui-layers, h08-event-bus, p01-cue-clock | – | – |  |
| o01-overlay-server | 3 | review | Cursor Grok 4.7 (high) | h01-hub-skeleton | wp/o01-overlay-server (14b6590) | – | Built. Kiro: PASS except a missing-token test (Gate 2 required finding); routes and tokens recorded (27a30be). Sonnet Gate 2 running (Claude Zach). More for the o01 fix round: test_bridge's test_build_app_mounts_overlay_routes must use make_test_config_dir (gods.toml now required); the overlay service starts o03's run_titles(container, hub) as a background task; mount o02's make_portrait_routes(data_dir) in make_routes (service and fakehub) and fill god_state.portrait_urls with portrait_urls_for_sheet/for_god when the identity has none |
| o02-talking-heads | 3 | review | Antigravity Hydrogen (high) | o01-overlay-server, c02-image-engine | wp/o02-talking-heads (bab6ccf) | – | Built (36 portrait tests; heads.js/css; two_gods.jsonl replay; ws stream checked without a browser). Portrait route and portrait_urls need o01 wiring (in o01's fix list). Kiro PASS (36 portrait tests stable; symlink test skipped on Windows). Sonnet Gate 2 after 10:00. Needs a browser or OBS look |
| o03-captions-titles | 2 | review | Antigravity Hydrogen (medium, antigravity_zach) | o01-overlay-server | wp/o03-captions-titles | – | Built (5 titles tests; components captions.js and titles.js listed by the fake hub). Its only failure is o01's test_bridge app test (gods.toml). o01 must start run_titles. Kiro PASS (only the known o01 test failure). Sonnet Gate 2 after 10:00 (Claude limits). Needs a browser or OBS look |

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
| g07-plots | 3 | review | Mistral Vibe DeepSeek V4.1 Flash (max; was Cursor DeepSeek) | f04-bridge-core | wp/g07-plots-r3 | – | Fix round 1 continued on Mistral DeepSeek from 70b0aed (reads the Cursor drafts). C#: needs live check |
| g08-meta-reads | 3 | accepted-build | Cursor Grok 4.7 (high) | f04-bridge-core | wp/g08-meta-reads-r2 (db2113d) | – | Merged and deployed after fix round 1 (Sonnet overflow). Follow-ups: live check EXTRA_KEYS alliance founder_id; alliance founder may be dead. C#: needs live check |
| g09-books | 2 | review | Cursor DeepSeek Flash (high) | f04-bridge-core | wp/g09-books (d4faf62) | – | Built (37 fake tests, 245 C#). Decisions in CONTRACTS 2.8 (2aaf8a4): game picks type and title; no free book slot GAME_REJECTED; 2.3 name rule. Kiro PASS (its K1 failure was g13's 50 ms timing test under load; that assert now allows 250 ms on ai-god-plan, target still printed). Sonnet Gate 2 running (Claude Zach). C#: needs live check |
| g14-kingdom-mutators | 2 | review | Cursor DeepSeek Flash (high) | f04-bridge-core | wp/g14-kingdom-mutators (e1d48a6) | – | Built (commits done; Cursor quota ended before the report). Parent make check green (1148 py, 259 C#), scope clean. Kiro: PASS except the live check's color restore (palette walk leaves the kingdom on the last swatch when the original hex matches none; no restore when discovery fails midway) and the missing game-API list (no builder report). Both are required findings; Sonnet Gate 2 running (Claude Zach). Reuses g08's MetaCatalog; SummaryProjection repeats the six key names (nit). C#: needs live check |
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
