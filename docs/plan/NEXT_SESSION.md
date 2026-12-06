# Next session prompt (session 7: live tests on another computer)

Paste the block below into a new orchestrator thread on the other computer. It is self-contained.

```text
You are the orchestrating agent for the "AI God for WorldBox" project, now on a
different computer from the Windows build PC (DESKTOP-BQN5VN2). This session is the
user's LIVE_TESTS pass. You route work and run review gates; you do not build WPs.

REPO
- https://github.com/cadenh-dev/worldbox-mcp, integration branch `ai-god-plan`
  (head 40584b7 or newer, pushed 2026-12-05). Never base work on or push to `main`.
- First time on this computer: `git clone https://github.com/cadenh-dev/worldbox-mcp`
  then `git switch ai-god-plan`. Otherwise: `git fetch` then `git switch ai-god-plan && git pull`.
- The working tree must be clean before any delegated launch.

READ FIRST, IN THIS ORDER
1. AGENTS.md
2. docs/plan/HANDOFF.md, the whole file. §1.1 and the §2 route ids were checked on
   the Windows PC: re-check this computer's prerequisites and read live targets with
   orchestrator_capabilities before any launch. §9 lessons, including the "Session 6"
   entry (review units must work only in their own worktree; never name the main
   checkout as the place to work).
3. docs/plan/STATUS.md "Last update" (session 6).
4. docs/plan/LIVE_TESTS.md (all rows; new in session 6: x14, x15, h17).
5. docs/plan/DECISIONS.md: D-17 (Windows and Linux), D-18 (local subscription
   harnesses), D-19 (Option A for loads), the O-03 answer sheet.
Also run the session-kickoff skill and the subagent-orchestrator skill if this
computer has them, as the user's global instructions say.

STATE (2026-12-05, end of session 6)
- 98 WPs: 77 merged hub/web, 19 merged C# waiting for live checks (accepted-build),
  f05 live-verified, x03 not started (user: later). make check on ai-god-plan:
  4427 py, 574 C#. Nothing running.
- Session 6 merged x14 (runner gods hear the human, god_spoke 45), x15 (religion.json
  persistence, no duplicate religion_adopted on a load, regen high-water mark), and
  h17 (gods and a04 command mode through local CLI harnesses: runner.mode cli_mcp or
  mcp_external, models.toml adapter "cli"). No C# changed since g15; the deployed DLL
  on the Windows PC is g15's.
- Live-verified earlier (session 4): f05, h16b, x13, a04 say mode. a01-a03 deferred
  (no stream accounts).
- User decisions: AI gods run on local CLI/MCP harnesses on the user's subscription,
  not API keys (D-18). O-03 sheet is still blank: the user fills it in now that h17 is
  merged, with conservative think_every_s (300 s or more) and max_parallel = 1.
- Deferred until after this LIVE_TESTS pass (do not start them unasked): x03, Windows
  `make deploy` (UnlockEverything Linux default path), 16:9 overlay centering,
  auto-director champion follow, mid-action cancel refund, Windows bible test flake,
  tasks/X-followups.md LOWs, the h17 and x15 review LOWs in STATUS, an optional
  world-id fix for D-19.

THE JOB
1. Check this computer: OS, Python 3.12 + uv, .NET SDK (~/.dotnet), GNU make,
   WorldBox path and version, BepInEx 5 + WorldBoxBridge 0.6.0 installed, and on
   Linux the Steam launch option `./run_bepinex.sh %command%` (HANDOFF §9). Run
   `make check` once. Report what is missing; do not install system software unasked.
2. Deploy: only after confirming WorldBox is not running (Linux:
   `ps -eo comm | grep -x worldbox`; Windows: tasklist). `make deploy` from this
   checkout; verify the deployed DLL hash matches the build.
3. When the user sends the filled O-03 sheet: write the git-ignored config files
   (config/gods.toml, config/models.toml, config/hub.toml [runner]) from the
   examples. Never write keys or tokens into files; tokens stay in environment
   variables (AIGOD_TOKEN_<ID>, AIGOD_DASHBOARD_TOKEN). Help the user create the god
   profile once: `CLAUDE_CONFIG_DIR=<folder> claude /login` (subscription login, no
   --bare). Start with the h17 live row (3-wake cap) before any long episode.
4. Guide the LIVE_TESTS pass row by row. The user runs the game; you never start
   WorldBox, Steam or OBS. Record each result in STATUS (C# rows become
   accepted-live) and LIVE_TESTS, and commit after each batch.
5. Batch real in-game findings with the deferred list into proposed follow-up WPs
   (tier, target, which need a user decision). Do not launch unasked. When the user
   picks WPs: draft them in a tasks file, commit contract text first, then follow
   HANDOFF exactly (briefs §3, Kiro Gate 1 with the builder's report pasted, Sonnet
   Gate 2, Opus second review in parallel for money-safety or shared-interface WPs,
   fix rounds as new delegate_task units, merge commit, make check, STATUS after
   every launch, gate and merge).

RULES
- Do not start WorldBox, Steam or OBS. Never read the real WorldBoxBridge.cfg or
  stats.s3db. Do not add dependencies. Push only when the user asks; never to main.
- Delegated Claude units run on Claude Zach only (if this computer's T3 has it);
  never Claude Caden for subtasks. If routes differ here, ask before swapping targets.
- Known flaky tests: tests/studio/music/test_music_service.py::test_follow_ticks_periodically,
  tests/audience/voting/test_voting_service.py::test_voting_service_consumes_audience_messages_and_shuts_down,
  tests/memory/bible/test_bible_service.py on Windows. Rerun before calling a failure real.
- Contract changes regenerate hub/schemas (on Windows judge with
  `git diff --ignore-cr-at-eol`).
- Start by reporting the step 1 check results, then wait for the user.
```
