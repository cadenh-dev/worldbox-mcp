# Next session prompt (session 8: Windows build round)

Paste the block below into a new orchestrator thread on the Windows build PC (DESKTOP-BQN5VN2). It is self-contained. After this round, the merged results go back to the Linux PC (CadenCachy) for live checks.

```text
You are the orchestrating agent for the "AI God for WorldBox" project on the Windows
build PC (DESKTOP-BQN5VN2). This session is a BUILD ROUND: refine, build, review and
merge the follow-up work packages from the session 7 live pass, with the full model
fleet. You route work and run review gates; you do not build WPs.

REPO
- https://github.com/cadenh-dev/worldbox-mcp, integration branch `ai-god-plan`
  (pushed 2026-12-06 from the Linux PC; includes the session 7 STATUS, HANDOFF §9 and
  tasks/X-followups.md changes). Never base work on or push to `main`.
- `git fetch` then `git switch ai-god-plan && git pull`. The working tree must be
  clean before any delegated launch.

READ FIRST, IN THIS ORDER
1. AGENTS.md
2. docs/plan/HANDOFF.md, the whole file, especially §2 routes and §9 lessons including
   the new "Session 7" entries (T3 subagents only; tokens are local labels; the TTS
   extra and `uv run`; Antigravity MCP; fixture write scope).
3. docs/plan/STATUS.md "Last update" (session 7) and the x16-x21 rows.
4. docs/plan/tasks/X-followups.md: "x16", "x17" (merged) and "Session 7 follow-ups".
5. docs/plan/DECISIONS.md: D-17, D-18, D-19, the O-03 answer sheet.
Run the session-kickoff skill and the subagent-orchestrator skill, as the user's
global instructions say. Read live targets with orchestrator_capabilities before any
launch; on this PC Claude Zach and Kiro should be available again (re-check).

STATE (2026-12-06, end of session 7 on the Linux PC)
- make check on ai-god-plan: 4451 py, 574 C#. No C# changed since g15.
- Merged in session 7: x16-overlay-fit (overlay clipped on windows larger than
  1920x1080; now centered and fitted) and x17-camera-zoom-scale ([director]
  zoom_scale, default 1.25). Both were reviewed by the parent only (no Kiro or Claude
  Zach on the Linux PC). Optional: a Sonnet re-review of both diffs here
  (git diff 43d386d..0f3542b and 5fe05d3..d035b8e).
- Live results so far are in STATUS (h17, h16b, r08, x14 rows). The C# livechecks
  (f04, g01-g15) and several hub rows are still open; they run on the Linux PC.
- The user picked these models for gods: ignis = local Claude CLI (Haiku 5.5,
  cli_mcp); mira = on-demand (mcp_external) driven from a chat thread.

THE JOB
1. Ask the user which of the drafted follow-ups to build now (all are needs-refine):
   - x18-cli-token-usage (USER REQUEST, do first): the dashboard must show token usage
     for subscription (cli_mcp) gods too. Parse the `claude -p --output-format json`
     result (usage, total_cost_usd as a notional "not billed" value, num_turns,
     modelUsage) per wake; extend /api/costs and the dashboard cost panel.
   - x19-god-thoughts: show the gods' `intent` text (overlay card thought; optional
     in-game bubble through the existing g12 marker). User picks the variant.
   - x20-ingame-god-faith-ui (C#, tier A): patron god and worshipping gods in
     WorldBox's own kingdom/religion windows. Needs a scope decision and GAME_API
     research.
   - x21-nml-listing: decision only (BepInEx plugins do not show in WorldBox "Manage
     Mods"; expected). Ask before any work.
   - The older deferred list in STATUS (x03, mid-action cancel refund, Windows bible
     flake, X-followups LOWs, the h17/x15 review LOWs, optional D-19 world-id fix,
     UnlockEverything Linux default path for Windows `make deploy`).
2. For each picked WP: expand it (HANDOFF §6), commit contract text first, then
   follow HANDOFF exactly: brief (§3), Kiro Gate 1 with the builder's report pasted,
   Sonnet Gate 2, Opus second review in parallel for money-safety or shared-interface
   WPs (x18 touches the shared ApiCost contract), fix rounds as new delegate_task
   units, merge commit, make check, STATUS after every launch, gate and merge.
   Contract-model WPs put hub/schemas/** and hub/tests/fixtures/contracts/** in scope.
3. When the round is done: update STATUS "Last update", add LIVE_TESTS rows for every
   merged WP that needs the game or a browser, and write docs/plan/NEXT_SESSION.md for
   the next Linux live pass. Push ai-god-plan only when the user asks.

RULES
- Every subagent is a T3 subagent (delegate_task), never the native Agent tool.
- Do not start WorldBox, Steam or OBS. Never read the real WorldBoxBridge.cfg or
  stats.s3db. Do not add dependencies. Push only when the user asks; never to main.
- Claude subtasks run on Claude Zach only; never Claude Caden. If routes differ from
  HANDOFF §2, ask before swapping targets.
- Known flaky tests: tests/studio/music/test_music_service.py::test_follow_ticks_periodically,
  tests/audience/voting/test_voting_service.py::test_voting_service_consumes_audience_messages_and_shuts_down,
  tests/memory/bible/test_bible_service.py on Windows. Rerun before calling a failure real.
- Contract changes regenerate hub/schemas (on Windows judge with
  `git diff --ignore-cr-at-eol`).
- Start by reporting the live targets and asking which WPs to build.
```

## Back on the Linux PC (session 9, live pass continued)

Things that exist only on the Linux PC and are not in git:
- `config/gods.toml`, `config/models.toml` (O-03 answers) and the session config copy `data/s7/config/` with episodes under `data/s7/episodes/`.
- Hub tokens in `data/s7/tokens.env` (0600). The Claude Code local-scope MCP entry `aigod-mira` holds mira's token from that file; start the hub with `. data/s7/tokens.env` so it matches.
- God portraits (Antigravity test images) in `data/s7/data/gods/{ignis,mira}/portraits*`.
- The hub's venv has the `tts` extra; start the hub with `uv run --locked --extra tts aigod serve --config-dir ../data/s7/config [--episode …]`.
- Portrait generator bake-off (ComfyUI on ROCm, `~/AI/ComfyUI`): research unit started 2026-12-06; the setup and bake-off are not started. Keep the best 1–2 models, delete the rest.

Live pass order there: pull, `make deploy` (game closed), C# livechecks (f04 first, with the game closed; then g01-g15 in a fresh larger world with several kingdoms and religions), then the hub rows in STATUS "Open live parts", then the new rows from the Windows round.
