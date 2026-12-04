# Handoff guide (for the orchestrating agent)

How to give work packages (WPs) to DeepSeek V4.1 Flash and other agents, and how to accept their work. Follows the `subagent-orchestrator` skill; this file adds the project-specific parts.

## 1. Before launching anything

1. Read the current routing targets with `orchestrator_capabilities`. The ids below were read on 2026-12-03; re-check them.
2. **DeepSeek units:** run the `offpeak-scheduler` gate before each launch (user rule). If it says defer, defer.
3. Check the WP's `depends_on` are all **accepted** (§4), not just "done".
4. Commit everything the WP needs to `main` first. Worktrees do not copy uncommitted files.

## 2. Routing

Local policy: Claude models never get `implementation` or `test` units. Coding goes to non-Claude targets.

| Unit kind | Depth (WP header) | Target | Options |
|---|---|---|---|
| implementation / test | 1–2 | `opencode` · `opencode/deepseek-v4.1-flash-free` | `variant=high` |
| implementation / test | 3 | `opencode` · `opencode/deepseek-v4.1-flash-free` | `variant=max` |
| implementation | 4 | `codex` · `gpt-6.2-sol` | `reasoningEffort=high` |
| implementation fallback (DeepSeek rate-limited or deferred and the user wants progress) | 1–3 | `cursor` · `composer-2.5` | – (ask the user first; never switch silently) |
| review (Gate 3) | any | `claudeAgent` · `claude-sonnet-5-5` | `effort=high` |
| design refinement (later-phase WPs marked `needs-refine`) | – | `claudeAgent` · `claude-opus-5-5` | `effort=high` |
| web research | – | policy says `antigravity:gemini-3.8-flash`, which is **not available** (DECISIONS O-08). Ask the user. | – |

Notes:
- The DeepSeek target is a free tier. Expect rate limits. On a 429: mark it cooling down, report, ask. Do not hammer it.
- The local policy file names `opencode-go/deepseek-v4.1-flash`; the live id is `opencode/deepseek-v4.1-flash-free`. Use the live id. Tell the user the policy file is out of date.

## 3. The brief

Every WP is self-contained in its task file. The brief only points the agent to it, so the plan stays the single source of truth. Fill `<…>` and send this as `task`:

```text
ROLE: <implementation | test>
OBJECTIVE: Complete work package <wp-id> ("<title>") exactly as its section specifies.

CONTEXT
- Repository: /home/cadenh/Documents/T3Code/projects/worldbox-mod-ai-god (use the worktree you are given)
- Base branch: main at <sha>. Create and work on branch wp/<wp-id>.
- Read first, in this order, and nothing else unless the WP says so:
  1. AGENTS.md
  2. docs/plan/tasks/<epic-file>.md: the "Epic context" section, then the "<wp-id>" section
  3. The CONTRACTS.md and GAME_API.md sections that your WP section lists
- Environment: Linux. .NET SDK in ~/.dotnet (see AGENTS.md). uv for Python. The game is installed but you must not start it.

WRITE SCOPE
- <paste the WP "Write scope" list>

DO NOT TOUCH
- Any path outside the write scope, including docs/plan/** and mods/UnlockEverything/**.
- Do not add dependencies. Do not reformat unrelated code.

ACCEPTANCE
- <paste the WP "Acceptance" list>
- `make check` passes.

COMMANDS
- <paste the WP "Commands" list>
- make check

DELIVERABLE
- Commits on wp/<wp-id>, pushed. A PR against main titled "<wp-id>: <title>" if a remote exists; otherwise leave the branch and say so.

REPORT
- Changed files; commands and results (last lines of test output); what needs the live game; any game API you used that is not in GAME_API.md; open questions.

RULES
- Do the work yourself. Do not start subagents.
- Use the checkout you are given; do not create a worktree.
- Do not modify files outside the write scope. Do not touch secrets.
- If the WP is unclear or conflicts with CONTRACTS.md, stop and ask one specific question with the options you considered.
- If you create or update a PR, make your last line: `PR <full URL>, head <SHA>, checks and reviews <state>.`
```

Use `isolation: "worktree"`, `mode: "async"`.

## 4. Accepting a WP (gates)

A WP is **accepted** only after all three gates pass. Review each WP as it lands; do not batch.

1. **Gate 1 — machine check.** On the WP branch: `make check`, the WP's own commands, and the scope check:
   `git diff --name-only main...wp/<id>` must list only paths inside the write scope. The skill's `scripts/verify_unit.py` does both if you pass a plan file (`plan.wave<N>.json`).
2. **Gate 2 — spec check.** Read the diff against each acceptance line and the CONTRACTS.md sections. Missing fields, renamed fields, or untested behavior fail the gate.
3. **Gate 3 — review.** Depth ≥ 3: a fresh review unit (Claude Sonnet) with the WP section, the diff, and the acceptance list in its brief. Depth ≤ 2: the parent reads the diff.

Fix rounds: a new `delegate_task` (never a message to the finished child), same target, based on the branch head. Use `scripts/fix_brief.py`. After 2 failed fix rounds, stop and ask the user.

Merge: merge commit into `main` (no squash), then run `make check` on `main`.

**C# WPs are accepted "build-verified".** Their behavior needs the live game. Add them to the LIVE_TESTS.md queue. They become "live-verified" when a human runs the checks. Phase milestones need live-verified WPs.

## 5. Status tracking

Keep `docs/plan/STATUS.md` (parent-owned; agents never edit it) as a table: `wp | state (todo, ready, running, review, accepted-build, accepted-live, blocked) | target | branch | PR | notes`. Update it after every launch, gate and merge.

## 6. WPs marked `needs-refine`

Later-phase WPs (Phase 3+) have shorter sections. Before launching one, run a `design` unit that expands it into the full format (exact write scope, contract details, acceptance tests) and edits only that WP section. The parent reviews and commits it, then launches the implementation unit.
