# Next session prompt (session 10: Windows build round)

Paste the block below into a new orchestrator thread on the Windows PC (DESKTOP-BQN5VN2). It is self-contained. Session 9 (Linux live pass) passed all 17 C# livechecks and most hub rows, and drafted x23-x30 from what it found.

```text
You are the orchestrating agent for the "AI God for WorldBox" project on the Windows PC.
This session is a BUILD ROUND: refine, build, review and merge follow-up WPs with the
full fleet (HANDOFF §2 routing). Live checks go back to the Linux PC afterwards.

REPO
- https://github.com/cadenh-dev/worldbox-mcp, integration branch `ai-god-plan`.
  Never base work on or push to `main`.
- `git fetch` then `git switch ai-god-plan && git pull`. Check that the head has the
  session 9 handoff commit (HANDOFF §9 "Session 9"); if not, the Linux PC has not pushed
  yet: stop and tell the user.

READ FIRST, IN THIS ORDER
1. AGENTS.md
2. docs/plan/HANDOFF.md §9 ("Session 8" and "Session 9" entries)
3. docs/plan/STATUS.md "Last update" (session 9) and the rows x23-x30
4. docs/plan/tasks/X-followups.md "Session 9 follow-ups" (x23-x30)
Run the session-kickoff skill as the user's global instructions say.

STATE AFTER SESSION 9
- accepted-live: f04, g01-g15, x20 (deployed AiGodBridge 1d160ee5 on the Linux PC).
- Parent fixes made on the Linux PC (no fleet there; say so in reviews): livecheck g02
  (plain trait shiny), g03 (king via kingdoms, skip boats), g09 (city leaders via cities),
  fake actor catalog gains shiny; overlay card shows the full thought, `?thought=short`
  restores the 2-line clamp (x24 part 1). Give these a Sonnet look in this round.
- Failing live: h12 (stats points all year 3 -> x23; also blocks r08 prayers) and the p07
  atlas (UI leak, window aspect -> x25).

GOAL: finish the mod without streaming (STATUS "Road to done"). x23 is the only broken
core feature; the milestones M2-M4 then run on the Linux PC. Everything else is polish
the user picks.

ORDER (ask the user to pick; default order below)
1. x23-stats-years (REQUIRED for done; blocks h12 and prayers). Start with a read-only
   research unit on a COPY of stats.s3db (never the real file): the time column unit, any world/session id, what a
   world load does. Then the fix with fixture-db tests.
2. x24-full-thoughts (user decision): marker text 120 -> 300 for bubbles (CONTRACTS + C#
   + hub trim), bubble style closer to the overlay thought, and whether the overlay toggle
   also drives the bubble (ties to x29).
3. x27-plot-cancel-contract (small; contract decision first), x26-faith-rows-placeholder
   (small C#), x25-atlas-clean, x30-livecheck-robustness.
4. x29-live-settings (user request; needs a design unit), x28-zoom-default (ask the user
   how 1.5 felt first).
5. At the end: STATUS, HANDOFF §9 "Session 10", LIVE_TESTS rows for the new WPs, and
   NEXT_SESSION.md for the next Linux live pass. That pass is the "done" pass: retest h12
   and the r08 prayer step, then the milestones M2 (20 min OBS recording), M3 (aigod export
   --resolve into DaVinci Resolve) and M4 (unattended 300-year run within the cost cap),
   plus whatever polish was built (p07 atlas, x24 bubble, x26 rows) and the open rows:
   a04 voice, x13 portrait/titles/tree, o08 cooldown chip and rename refresh, o09 badge
   flash, x18 cap-stopped wake, x20 rows vanish on load, g11 display mode.

RULES
- Every subagent is a T3 subagent (delegate_task), never the native Agent tool.
- Only `make deploy` copies DLLs, and only with the game closed; the game runs on the Linux
  PC for live checks, so a Windows deploy is optional.
- Do not add dependencies. Tokens stay in git-ignored files.
- Known flaky tests: tests/studio/music/test_music_service.py::test_follow_ticks_periodically,
  tests/audience/voting/test_voting_service.py::test_voting_service_consumes_audience_messages_and_shuts_down,
  and (seen on Linux in session 9 under a full parallel run, passes alone)
  tests/memory/bible/test_bible_service.py::test_bible_service_in_full_app_lifespan.
- Start by reporting the repo head and the plan; then wait for the user's picks.
```
