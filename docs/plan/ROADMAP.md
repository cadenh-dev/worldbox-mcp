# Roadmap

Six phases. Each phase ends with a milestone a human can check in the live game (LIVE_TESTS.md). Work packages (WPs) are in `tasks/`. A WP can start when all its `depends_on` WPs are accepted (HANDOFF.md §4).

## Phase 0 — Foundation
Goal: a repo where parallel agents can work without conflicts, and a proven connection to the game.

| WP | Title | Depends on |
|---|---|---|
| f01-scaffold | Repo skeleton, projects, configs, `make check` | – |
| f02-contracts | Pydantic contracts + JSON schemas + fixtures | f01 |
| f03-fake-bridge | Fake bridge for tests (drop-in handlers) | f02 |
| f04-bridge-core | AiGodBridge plugin core + registry hook + `aigod_ping` | f01 |
| f05-live-baseline | Human: verify upstream 0.6.0 + unlock plugin on this game build | – |
| h01-hub-skeleton | Hub config, bridge client, episode folders, clock, CLI | f02 |

**Milestone M0:** `aigod_ping` answers through port 8723 in the live game; `make check` passes.

## Phase 1 — Playable pantheon (MVP)
Goal: two AI gods play in one world through the hub, with mana, roles, an event feed and a decision log.

| WP | Title | Depends on |
|---|---|---|
| g01-chronicle | Chronicle hook + `aigod_events_since` | f04, f03 |
| g02-actor-editor | Actor get/set/traits + trait/item catalogs | f04, f03 |
| g05-laws-ages | World laws and ages | f04, f03 |
| g06-diplomacy | Wars, alliances, rebellion | f04, f03 |
| g13-map-grid | Compact map grid | f04, f03 |
| h02-god-registry | Gods, tokens, roles, permissions | h01 |
| h03-mcp-server | Multi-tenant MCP server + call pipeline | h02 |
| h04-tools-observe | Observation tools | h03, f03 |
| h05-tools-act | Acting tools + path/area macros | h03, f03 |
| h06-mana | Mana ledger and balance | h03 |
| h07-time-control | Time arbitration | h03 |
| h08-event-bus | Chronicle poller, normalizer, attribution, bus | h01, f03 |
| h09-subscriptions | subscribe / wait_events tools | h08, h03 |
| h10-decision-log | Action records | h03 |
| h12-stats-reader | stats.s3db reader + history tools | h01 |
| h11-snapshots | Periodic + pre-destructive saves | h05, h08 |
| h15-persona-prompts | Persona prompt packs | h04, h05 |

**Milestone M1:** Two external MCP clients (for example Gemini CLI and Claude Code) join as gods, spend mana, see each other's actions in `recent_events`, and every action is in `decisions.jsonl`.

## Phase 2 — Watchable
Goal: a recording that a viewer can follow: smooth camera, clean UI, god portraits that talk, subtitles.

| WP | Title | Depends on |
|---|---|---|
| g10-camera-director | Camera tweens, follow, shake, fit | f04 |
| g11-ui-layers | Clean plate + map layers | f04 |
| g12-markers | Sigils, labels, speech bubbles on the map | f04 |
| c01-character-sheets | God writes its sheet; storage | h02 |
| c02-image-engine | Portrait generation + cache | c01 |
| c03-tts-engine | TTS adapters | f02 |
| p01-cue-clock | Episode clock + cues.jsonl | h01 |
| c04-speech-queue | `speak` tool, FIFO, playback, cues, overlay | c03, p01, o01 |
| o01-overlay-server | `/ws` fan-out, static pages | h01 |
| o02-talking-heads | Portrait overlay | o01, c02 |
| o03-captions-titles | Subtitles, lower thirds, era cards | o01 |
| p02-obs | OBS control | p01 |
| p12-director | Director behaviors + camera tools | g10, g11, h08, p01 |
| h13-highlights | Highlight scoring | h08, h12 |

**Milestone M2:** A 20-minute recorded episode with smooth camera moves to major events, a clean UI, talking portraits with voice, and subtitles.

## Phase 3 — Editable video
| WP | Title | Depends on |
|---|---|---|
| p03-subtitles | SRT/VTT export | p01 |
| p04-timeline-export | OTIO/FCPXML + Resolve import | p01, h13, p03 |
| p05-timelapse | Political map timelapse | g10, g11 |
| p06-shorts | Vertical highlight clips | h13, p03 |
| p07-thumbnails | Thumbnail + map atlas | g10, g11, c02 |
| p08-music-sfx | Mood music + stingers | p01, h08 |
| o04-charts | Stat chart overlay | o01, h12 |
| o05-ticker | News ticker overlay | o01, h08 |

**Milestone M3:** One command turns an episode folder into a Resolve timeline with video, voice, music and subtitle tracks, plus 3 Shorts.

## Phase 4 — Deep gameplay and lore
| WP | Title | Depends on |
|---|---|---|
| g03-actor-equipment | Equip items | g02 |
| g04-actor-orders | Move/attack orders | g02 |
| g07-plots | Plots | f04 |
| g08-meta-reads | Religions, cultures, families, trees | f04 |
| g09-books | Books | f04 |
| g14-kingdom-mutators | Rename/recolor | f04 |
| r01-triggers | Triggers and delayed effects | h08, h06, h05, h12 |
| r02-prophecies | Prophecies | r01 |
| r03-prayers | Prayers | h12, h06, r01 |
| r04-bets | Bets | r01 |
| r05-scenarios | Scenarios and objectives | r01, h11 |
| r06-champions | Champions | g02, g04, g12, h05 |
| c05-memory | God journals | h03 |
| c06-world-bible | Shared lore bible | h03 |
| h14-runner | In-process LLM god loops | h03, h09 |
| h16-tools-act-extra | Acting tools for equipment, orders, plots, kingdom edits | h05, g03, g04, g07, g14 |
| h16b-tools-act-gaps | `unequip`, `recolor_kingdom`, `list_plots` (follow-up, 2026-12-05) | h16, g03, g07, g14 |
| l01-books-authoring | Gods write book texts | g09, c06 |
| l02-naming | Language-consistent names | g08, g14 |

**Milestone M4:** A 300-year scenario runs unattended with 3 runner gods, prophecies and prayers, inside its cost cap.

## Phase 5 — Audience, formats, evaluation
| WP | Title | Depends on |
|---|---|---|
| o06-dashboard | Control dashboard | o01, h10, h06, h02 |
| r07-human-god | Human god panel | o06 |
| o07-family-tree | Dynasty tree page | g08, o01 |
| a01-twitch | Twitch chat adapter | h08 |
| a02-youtube | YouTube chat adapter | h08, a01 |
| a05-audience-role | The `audience` identity, permissions and mana pool | h02, h03, h06 |
| a03-voting | Votes and polls | a05, a01, o01, h05 |
| a04-voice-commands | Mic → speech-to-text → hub | c04, r07 |
| p09-recaps | "Previously on" recaps | h13, c05 |
| p10-news | News segment writer | h08, o05 |
| p11-interviews | Unit interviews | g02, c03, g12 |
| l03-wiki-export | World wiki site | g08, l01, h12, c06 |
| v01-benchmark | Model benchmark harness | h14, r05 |

**Milestone M5:** A live stream where chat votes on a disaster, plus a benchmark report comparing 3 models on one scenario.

## Phase 6 — Pantheon depth (`tasks/E8-pantheon-depth.md`; added 2026-12-05 after the first live session)
| WP | Title | Depends on |
|---|---|---|
| g15-religion-reads | Religion followers, cities and temples (bridge read) | g08, f03 |
| r08-patron-religion | Gods follow a religion and gain mana from it | g15, h02, h06, r03 |
| o08-overlay-upgrade | More facts on the god cards, pixel-art look | o02, x13 |
| o09-religion-badge | Religion badge and frame tint on god cards | o08, r08 |

Not planned (user, 2026-12-05): an in-game Unity UI overlay (would reopen D-06), and a "Supreme God" role (CONTRACTS.md §8). Revisit the role after a full episode test with the current `director` and god roles.

**Milestone M6:** In a live episode, a god's mana grows with its religion's followers and temples, and the OBS overlay shows each god's kingdom, last actions, cooldowns and religion badge in the pixel-art look.

## Follow-ups (cross-cutting; `tasks/X-followups.md`)
| WP | Title | Depends on |
|---|---|---|
| x03-gpu-packaging | `tts-cuda` extra for GPU PCs (user: later) | c03 |
| x08-money-cleanup | Cancel windows and refunds in the money paths | a05 |
| x09-runner-bench-cleanup | Runner and benchmark accounting LOWs | h14, v01 |
| x10-hub-core-cleanup | Time requests, event cursor, subscriptions, decision log | h07, h08, h09, x07 |
| x11-state-cleanup | Snapshots, stats reader, triggers, scenarios | h11, h12, r01, r05 |
| x12-studio-cleanup | Speech queue, news, interviews, director, export CLIs, naming | c04, p04, p06, p09, p10, p11, p12, l02 |
| x13-overlay-cleanup | Overlay pages and overlay services | o01, o02, o03, o04, o05, o07 |

## Waves (what can run in parallel)

Within a phase, WPs with no edge between them run in parallel (each in its own worktree). Suggested first waves:

| Wave | WPs | Max parallel |
|---|---|---|
| 1 | f01 | 1 (everything depends on it) |
| 2 | f02, f04 | 2 |
| 3 | f03, h01 | 2 |
| 4 | g01, g02, g05, g06, g13, h02, h08, h12 | 4 at a time (review capacity) |
| 5 | h03 | 1 (the pipeline is central) |
| 6 | h04, h05, h06, h07, h09, h10 | 4 at a time |
| 7 | h11, h15 | 2 → milestone M1 |
| 8 | Phase 2: g10, g11, g12, c01, c03, h13, o01, p01 | 4 at a time |
| 9 | c02, c04, o03, p02, p12 | 4 at a time |
| 10 | o02 | 1 → milestone M2 |

Phase 3+ WPs are `needs-refine`. Plan their waves after M2, from the "Depends on" columns, and run each design unit (HANDOFF.md §6) one wave ahead of its implementation unit.

The task files are the source of truth for dependencies. If this table and a WP header disagree, the WP header wins; fix this table.

f05 (human) runs any time before M0.
