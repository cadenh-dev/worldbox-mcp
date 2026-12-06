# Next session prompt (session 9: Linux live pass)

Paste the block below into a new orchestrator thread on the Linux PC (CadenCachy). It is self-contained. Session 8 (Windows build round) built, reviewed and merged x18, x19 and x20; this session checks them, and the open session 7 rows, in the real game.

```text
You are the orchestrating agent for the "AI God for WorldBox" project on the Linux PC
(CadenCachy). This session is a LIVE PASS: the user plays WorldBox and runs the hub;
you prepare configs, run the hub and livecheck commands, read logs and episode files,
record results, and fix small things. Builds and reviews of new WPs go back to the
Windows PC; HANDOFF §9 "Session 7" lists what works on this PC (Claude Zach is disabled
here, Kiro only as acpRegistry_kiro_cli).

REPO
- https://github.com/cadenh-dev/worldbox-mcp, integration branch `ai-god-plan`.
  Never base work on or push to `main`.
- `git fetch` then `git switch ai-god-plan && git pull`. Check that the head includes
  the session 8 merges (x20 c1577c1, x18 707e3e7, x19 921147c) and the session 8 handoff
  commit; if not, the Windows PC has not pushed yet: stop and tell the user.

READ FIRST, IN THIS ORDER
1. AGENTS.md
2. docs/plan/HANDOFF.md §9 (all "Session 7" and "Session 8" entries)
3. docs/plan/STATUS.md "Last update" (session 8) and the rows x14-x20, h17, r08, x15
4. docs/plan/LIVE_TESTS.md: "Per C# WP" (f04, g01-g15, x20) and the hub/overlay rows
   (x13, o08, o09, r08, x14, x15, h17, x18, x19, x16, x17)
5. docs/plan/tasks/X-followups.md sections x18, x19, x20 (what each does; their
   "Live check" paragraphs)
Run the session-kickoff skill as the user's global instructions say.

LOCAL STATE (only on this PC, not in git)
- config/gods.toml, config/models.toml (O-03: ignis cli_mcp on claude-cli:haiku,
  mira mcp_external, director off, episode_budget_usd 0).
- Session config copy data/s7/config/ (copy of config/ plus the gods/models files),
  episodes under data/s7/episodes/, portraits under data/s7/data/gods/*/portraits*.
- Hub tokens in data/s7/tokens.env (0600); the Claude Code local-scope MCP entry
  `aigod-mira` holds mira's token. Start the hub after `. data/s7/tokens.env`.
- Start the hub with the TTS extra:
  cd hub && uv run --locked --extra tts aigod serve --config-dir ../data/s7/config [--episode <folder>]
  A plain `uv run`/`make check` drops the extra; run make check in a separate worktree
  while the live hub runs.
- New optional hub.toml sections since session 7: [director] zoom_scale (x17, default
  1.25) and [thoughts] (x19: overlay = true, bubbles = true, bubble_duration_s = 6,
  min_interval_s = 8). Absent sections use the defaults, so data/s7/config/hub.toml
  needs no edit; copy the commented blocks from config/hub.toml only to change them.

ORDER
1. Pull; `command make check` (zsh aliases make to make -j32) in a separate worktree.
2. `make deploy` with the game CLOSED (check: `ps -eo comm | grep -x worldbox` prints
   nothing). x20 changed the C# plugin, so the deploy is needed. Compare the deployed
   AiGodBridge.dll hash with the build output.
3. C# livechecks, LIVE_TESTS "Per C# WP": f04 first (start `aigod livecheck f04` before
   the game), then g01-g15 in a fresh, larger world with several kingdoms and religions,
   then x20 (`uv run aigod livecheck x20`, then the hub part of its row).
4. Hub rows still open from session 7 (STATUS "Open live parts"): x14 reaction, h16b
   list_plots during a plot, r08 second religion / conversion / prayer, x15 all,
   o08/o09/x13 overlay, p07, a04 voice, h12.
5. New rows from session 8: x18 (dashboard cost panel for ignis and mira; compare one
   harness_usage.jsonl row with the CLI's JSON; note modelUsage vs usage), x19 (card
   thought ~30 s, in-game bubble at the action tile, reload and reconnect show no old
   thought, bubbles = false stops only the bubble, mira passes intents), x20 (above),
   x16 (overlay full screen on a 1440p/4K window), x17 (auto camera framing).
6. Record each result in the STATUS row (PASS/FAIL, episode folder, what you saw) and
   promote C# WPs to accepted-live when their rows pass. Small fixes: follow HANDOFF
   (parent may fix and review on this PC, say so in STATUS); larger findings become
   follow-up drafts in tasks/X-followups.md for the next Windows round.
7. At the end: STATUS "Last update", a short HANDOFF §9 entry for session 9, and
   docs/plan/NEXT_SESSION.md for the next Windows build round. Push only when the user
   asks.

RULES
- Every subagent is a T3 subagent (delegate_task), never the native Agent tool.
- Never start WorldBox, Steam or OBS yourself; the user does. Never read the real
  WorldBoxBridge.cfg or stats.s3db (h12 uses a copy). Do not add dependencies.
- Tokens are local identity labels: keep them in git-ignored files, never commit them.
- Known flaky tests: tests/studio/music/test_music_service.py::test_follow_ticks_periodically,
  tests/audience/voting/test_voting_service.py::test_voting_service_consumes_audience_messages_and_shuts_down.
  Rerun before calling a failure real.
- Start by reporting the repo head, whether the session 8 merges are present, and the
  plan for the pass; then wait for the user to be at the game.
```

## Follow-up candidates after session 8 (for the next Windows round)

- r08: `ReligionManager` re-resolves by clearing `_resolved` first, so religion rows and `religion_status` are briefly empty (first year, new world, replayed years). Build the new map, then swap it in (x20 Sonnet and Opus reviews).
- gods / r08: drop world-scoped patron and religion state on `world_loaded`, so labels never point at an old-world id after a load (x20 Opus review).
- runner: kill a harness's orphaned descendants after a wake (Windows Job Object, POSIX `start_new_session` + `killpg`); today a descendant that keeps stdout open holds one daemon reader thread and fd until it exits (x18 reviews).
- tests: `hub/tests/contracts/samples.py` crashes as a script on `PollMessage` and its sample-vs-fixture check is never collected (x18 builder).
- tests: `pytest tests/studio tests/mcp_server` in one run fails on a conftest name clash (pre-existing; x19 Kiro).
- overlay: `overlay/tree/tree.css` has the x16 clip bug (only matters outside OBS); x16 has no centering regression test; x17 has no load-level bad-`zoom_scale` test.
- Older deferred list in STATUS: x03, mid-action cancel refund, Windows bible flake, X-followups LOWs, h17/x15 review LOWs, optional D-19 world-id fix, UnlockEverything Linux default path for Windows `make deploy`.

Codex (gpt-6.2-sol/astra) hit its usage limit on 2026-12-06; it resets on 2026-12-10. Until then tier A work goes to the pre-approved overflow (HANDOFF §2.1).
