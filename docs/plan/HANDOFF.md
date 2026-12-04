# Handoff guide (for the orchestrating agent)

How to route work packages (WPs) across the agent fleet, and how to accept their work. Follows the `subagent-orchestrator` skill; this file adds the project-specific parts.

## 0. Who does what

| Role | Harness · model | Owns |
|---|---|---|
| Orchestrator | Claude Code · Opus 5.5 (the parent thread) | Expands `needs-refine` WPs (§6). Launches and tracks waves in worktrees (§7). Resolves edge cases in CONTRACTS.md and GAME_API.md. Merges. Signs off architecture only on escalation (§4). Does not build WPs or do routine reviews. |
| Builders | tiers A–F (§2) | One WP each, in its own worktree. |
| Gate 1: mechanical QA | Kiro · Haiku 5.5 | The 3 mechanical checks (§4.1). Test hardening and repo hygiene units (§4.4, §5). |
| Gate 2: code and contract review | Claude Code · Sonnet 5.5 | Review of every WP after Gate 1 (§4.2). Escalation fixer. Overflow builder (§2.1). |
| Live checks | Human | f05 and every C# live check (LIVE_TESTS.md). |

## 1. Before launching anything

1. Read live targets with `orchestrator_capabilities`. The ids below were read on 2026-12-03; re-check them.
2. **DeepSeek units (any harness):** run the `offpeak-scheduler` gate before each launch (user rule). If it says defer, defer.
3. Check that the WP's `depends_on` are all **accepted** (§4), not just "done".
4. Commit everything the WP needs to the integration branch (§7) first. Worktrees start from the parent's checked-out commit; uncommitted files stay out.
5. Tier F (low-context) WPs: write the brief under the context budget in §3.1.

## 2. Routing matrix

Pass only option ids the target declares. Options not listed here use the defaults in the skill's `references/routing.md`.

| Tier | Use for | Harness · model | Route id | WPs |
|---|---|---|---|---|
| A | Hardest systems: concurrency, deep game or protocol integration, bugs that cascade | Codex · gpt-6.2-sol | `codex:gpt-6.2-sol#reasoningEffort=high,serviceTier=default` | the 7 hardest: f04, g10, g12, h03, h14, p04, v01 |
| A | Tricky BepInEx, Harmony or Unity-internals work in E1 | Codex · gpt-6.2-astra | `codex:gpt-6.2-astra#reasoningEffort=high,serviceTier=default` | g01, g11 |
| B | Medium-hard: state-heavy backend, multi-file integration, complex C# commands | Cursor · Grok 4.7 | `cursor:grok-4.7#reasoning_effort=high` | f02, g04, g06, g08, g13, h01, h02, h05, h06, h08, h11, h13, r01, r03, r05, r06, p02, p05, p12, o01 |
| C | Standard: well-specified, self-contained, clear contract schemas | Cursor · DeepSeek V4.1 Flash | `cursor:deepseek-v41-flash-1017#reasoning_effort=max` (depth 3) or `=high` (depth ≤ 2) | f01, f03, g02, g03, g05, g07, g09, g14, h04, h09, h16 |
| D | UI and overlay, multimodal, prompts and narrative, large context | Antigravity · Gemini 4 Hydrogen | `antigravity:gemini-4-hydrogen#thinking_level=high` (depth 3) or `=medium` (depth ≤ 2) | h15, c01–c05, p06, p07, p09–p11, o02–o07, a01–a04, l01, l03 |
| E | Medium, self-contained overflow modules | Cursor · GLM 5.3 | `cursor:glm-5p3#reasoning=max` (depth 3) or `=high` (depth ≤ 2) | h12, p01, p03, p08, r02, r04, r07, c06 |
| F | Small, single-module, low context (§3.1) | Cursor · GLM 5.3 Flash; OpenCode · DeepSeek V4.1 Flash Free | `cursor:glm-5p3-flash#reasoning=high`; `opencode:opencode/deepseek-v4.1-flash-free#variant=high` | GLM 5.3 Flash: h10, l02. DeepSeek Free: h07 |
| QA | Gate 1, tests, hygiene | Kiro CLI | `acpRegistry_kiro_cli:default` | – |
| Review | Gate 2, escalation fixer, overflow | Claude Code · Sonnet 5.5 | `claudeAgent:claude-sonnet-5-5#effort=high` | – |
| Research | Delegated web research | Antigravity · Gemini 4 Hydrogen | `antigravity:gemini-4-hydrogen#thinking_level=medium` | – (none planned) |
| – | Not delegable | Human | – | f05 |

Each WP's `Target` row in `tasks/*.md` and the Target column in STATUS.md name the same target. Change both together.

Notes on the live catalog (2026-12-03):
- **Kiro:** T3 exposes only the `default` model for Kiro CLI, and `~/.kiro/settings/cli.json` sets no default model. Set Haiku 5.5 inside Kiro before relying on it. If it cannot be pinned, use `claudeAgent:claude-haiku-5-5#effort=medium` (same model).
- **Mistral:** there is no Mistral or Vibe harness on this machine. Mistral Large 4 exists only as `opencode/mistral-large-4`, which is hidden in T3 and not callable. It gets no WPs. Tier E runs on GLM 5.3 through Cursor.
- **DeepSeek:** the old policy id `opencode-go/deepseek-v4.1-flash` is not offered. Use `cursor:deepseek-v41-flash-1017` (tier C) or `opencode:opencode/deepseek-v4.1-flash-free` (tier F and overflow).
- **Gemini:** `gemini-3.8-flash` is not offered. Hydrogen replaces it, also for web research (DECISIONS O-08).

### 2.1 Overflow and fallback

On a 429 or a deferral, mark the target cooling down and report. Do not hammer it. Use only the pre-approved overflow below, and write the swap in the STATUS.md Notes column. Any other swap: ask the user first.

| Primary | Pre-approved overflow | Otherwise |
|---|---|---|
| A · Codex | Sonnet 5.5 builds it (E1, E2, E3, E5 WPs only) | ask |
| B · Grok 4.7 | Sonnet 5.5 builds it (E0, E1, E2, E3, E5 WPs). o01 (E6): ask | ask |
| C · Cursor DeepSeek Flash | OpenCode DeepSeek Free (same model, other quota), then GLM 5.3 | ask |
| D · Hydrogen | none | ask; Grok 4.7 suits the backend-only D WPs (c03, c05, a01, a02) |
| E · GLM 5.3 | Cursor DeepSeek Flash | ask |
| F · low-context | the other tier F target | ask |
| QA · Kiro | `claudeAgent:claude-haiku-5-5` | ask |
| Review · Sonnet | Opus reviews only depth-4 or shared-interface WPs; others wait | – |

Rules:
- Never route a WP down to tier F unless it meets §3.1. Routing up a tier is allowed as overflow.
- Opus never builds or tests. Sonnet builds only as the overflow above or as the escalation fixer (§4.3). Haiku builds nothing; it writes tests only in test-hardening units (§4.4).

## 3. The brief

Every WP is self-contained in its task file. The brief only points the agent to it, so the plan stays the single source of truth. Fill `<…>` and send this as `task`:

```text
ROLE: <implementation | test>
OBJECTIVE: Complete work package <wp-id> ("<title>") exactly as its section specifies.

CONTEXT
- Repository: /home/cadenh/Documents/T3Code/projects/worldbox-mod-ai-god (use the worktree you are given)
- Base branch: ai-god-plan at <sha>. Create and work on branch wp/<wp-id>.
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
- Commits on wp/<wp-id> in your worktree. Do not push and do not open a PR; the orchestrator merges.

REPORT
- Changed files; commands and results (last lines of test output); what needs the live game; any game API you used that is not in GAME_API.md; open questions.

RULES
- Do the work yourself. Do not start subagents.
- Use the checkout you are given; do not create a worktree.
- Do not modify files outside the write scope. Do not touch secrets.
- If the WP is unclear or conflicts with CONTRACTS.md, stop and ask one specific question with the options you considered.
```

Use `isolation: "worktree"`, `mode: "async"`.

### 3.1 Context budget for tier F (low-context)

A WP goes to tier F only if all of these are true:
- Depth ≤ 2. Not C#.
- One package or module: at most 2 source files plus their tests.
- It needs at most one CONTRACTS.md section.

The brief for a tier F WP:
- Pastes the WP section and the one contract excerpt inline. Together they stay under about 150 lines.
- Tells the agent to read AGENTS.md only. It does not point to ARCHITECTURE.md, CONTRACTS.md, GAME_API.md, the epic file or the upstream docs.
- Says: "If you need any other file, stop and ask."

If the agent asks for more context, do not grow the brief. Re-route the WP to tier E or C with the normal brief. Expected usage is about 12k tokens (depth 2 in the routing policy).

## 4. Accepting a WP (review pipeline)

A WP is **accepted** only after stage 1 and stage 2 pass and the parent merges it (stage 3). Review each WP as it lands; do not batch.

### 4.1 Stage 1: Kiro (Haiku 5.5), 3 mechanical checks

Kiro runs a `review` unit in shared isolation, read-only, on the WP branch. It reports pass or fail with evidence. It does not judge design and does not edit code.

1. **K1 Build and tests.** At the head of `wp/<id>`: `make check` and every line of the WP's Commands pass. Paste the last lines of output.
2. **K2 Scope and hygiene.** `git diff --name-only <base>...wp/<id>` lists only write-scope paths (the skill's `scripts/verify_unit.py --base <base sha>` checks this and K1 together). No change to `hub/pyproject.toml`, `hub/uv.lock` or `*.csproj` unless they are in scope. Nothing under `docs/plan/**` or `mods/UnlockEverything/**`. No secrets (key-like strings, `.env` files).
3. **K3 Acceptance evidence.** One line per acceptance item, each naming the test (`file::test`) or command output that proves it. Items that need the live game are marked `live`. The builder's report has the 4 sections from AGENTS.md. An item with no evidence fails K3.

On a fail, start a fix round with the builder (§4.3). Sonnet does not see the WP until stage 1 passes.

### 4.2 Stage 2: Sonnet 5.5, code and contract review

A fresh `review` unit (shared isolation, read-only; it reads `git diff <base>...wp/<id>`). The brief contains the WP section, the diff range, the acceptance list, Kiro's report, and the CONTRACTS.md and GAME_API.md sections the WP lists. Sonnet checks:
- Spec and contract match: names, types, units, defaults, error codes.
- Integration: ports, drop-in registration, events, no edits to shared registration files.
- C#: main-thread rule, upstream error codes, no edits to the plugin core outside f04.
- Tests prove behavior, not only that code runs.

Verdict: **approve**, **changes** (fix round with the findings in the brief) or **escalate** to Opus. Sonnet escalates when:
- the WP changes a shared interface (`hub/src/aigod/contracts/**`, ports, the tool loader, the overlay component loader, the AiGodBridge plugin core), or CONTRACTS.md or GAME_API.md needs an edit; or
- Sonnet finds a contract ambiguity; or
- the WP fails stage 2 twice.

### 4.3 Stage 3: Opus (parent), merge and sign-off

- Escalated WPs: Opus decides. A contract change is a separate parent commit to CONTRACTS.md or GAME_API.md, made before the next fix round.
- Merge: merge commit into the integration branch (no squash), then `make check` on it. Update STATUS.md.
- Fix rounds: a new `delegate_task` (never a message to the finished child), same builder target or its pre-approved overflow, based on the branch head. Use the skill's `scripts/fix_brief.py`.
- After 2 failed builder fix rounds, or when a merged WP breaks integration tests or a shared contract: one Sonnet escalation-fixer unit. If that fails, stop and ask the user.

**C# WPs are accepted "build-verified".** Their behavior needs the live game. Add them to the LIVE_TESTS.md queue. They become "live-verified" when a human runs the checks. Phase milestones need live-verified WPs.

### 4.4 Test-hardening units (Kiro)

After a WP is accepted, the parent may launch a Kiro `test` unit with write scope `hub/tests/<area>/**` or `mods/AiGodBridge/tests/**` to add contract-validation tests and fixtures. It passes K1 and K2, then the parent reads the diff. Shared fixtures (`hub/tests/fakes/**`, `hub/tests/fixtures/contracts/**`) also need a Sonnet review.

## 5. Status tracking

Keep `docs/plan/STATUS.md` as a table: `wp | depth | state | target | depends on | branch | PR | notes`. Update it after every launch, gate and merge.

Only the parent or a Kiro hygiene unit the parent launched may edit STATUS.md. Builders never edit it. A Kiro hygiene unit (write scope `docs/plan/STATUS.md` only) may also check for drift: every WP's Target row in `tasks/*.md` matches STATUS.md, and dependencies match ROADMAP.md. It reports drift in task files and ROADMAP.md; the parent fixes those.

## 6. WPs marked `needs-refine`

Later-phase WPs (Phase 3+) have shorter sections. Before their wave launches, Opus (the parent) expands each one itself into the full format (exact write scope, contract details, acceptance tests), edits only that WP section, and commits. If the expanded scope changes the tier (for example, it becomes a single module), update the Target row and STATUS.md.

## 7. Branch strategy

- **Integration branch: `ai-god-plan`.** Local `main` (ef15e4b) is an ancestor of it but does not contain the plan, and the fork's `main` has unrelated upstream history. Do not use either as a base until the user decides how the project relates to the fork.
- The parent stays checked out on `ai-god-plan` with everything committed. `delegate_task` worktrees start from that commit.
- Each WP works on `wp/<id>`. The parent merges it into `ai-god-plan` with a merge commit and pushes `ai-god-plan` to `fork` when the user asks. Never push to `main`.
- When the user picks a final branch, replace `ai-god-plan` here, in the brief, and in `plan.wave*.json`.
