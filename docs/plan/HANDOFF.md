# Handoff guide (for the orchestrating agent)

How to route work packages (WPs) across the agent fleet, and how to accept their work. Follows the `subagent-orchestrator` skill; this file adds the project-specific parts.

## 0. Who does what

| Role | Harness · model | Owns |
|---|---|---|
| Orchestrator | Claude Code · Opus 5.5 (the parent thread; Claude Zach preferred, §2.2) | Expands the 29 `needs-refine` WPs before their wave (§6). Launches and tracks waves in worktrees (§7). Resolves edge cases in CONTRACTS.md and GAME_API.md. Merges. Signs off architecture only when a WP changes a shared interface or fails Sonnet's review (§4.3). Does not build WPs or do routine reviews. |
| Builders | tiers A–F (§2) | One WP each, in its own worktree. |
| Gate 1: mechanical QA | Kiro · Haiku 5.5 | The 3 mechanical checks (§4.1). Test hardening (§4.4). STATUS.md upkeep, file-ownership checks and drift checks against ROADMAP.md (§5). |
| Gate 2: code and contract review | Claude Code · Sonnet 5.5 (Claude Zach preferred) | Review of every WP after Gate 1 (§4.2). Escalation fixer when a WP fails integration tests or breaks a shared contract (§4.3). Overflow builder for E1, E2, E3 and E5 (§2.1). |
| Live checks | Human | f05 and every C# live check (LIVE_TESTS.md). |

Review pipeline, in order: **Kiro Haiku 5.5 (mechanical) → Claude Code Sonnet 5.5 (code and contract) → Opus 5.5 (merge, architecture escalation)**.

## 1. Before launching anything

1. Read live targets with `orchestrator_capabilities`. The ids below were read on 2026-12-03 on DESKTOP-BQN5VN2; re-check them.
2. **DeepSeek units (any harness):** run the `offpeak-scheduler` gate before each launch (user rule). If it says defer, defer.
3. **Pipeline, do not wait for reviews.** A WP may launch as soon as every `depends_on` is either merged or **built** (its builder finished with `make check` green), even while that dependency is still in Gate 1, Gate 2 or a fix round. The brief then tells the builder to create its branch and merge the unreviewed dependency branches into it first (`git merge --no-ff --no-edit wp/<dep>`). Rules:
   - Only the dependency's **public interface** may be relied on. If a review later changes that interface, the dependent gets a small fix round.
   - Merge order into the integration branch stays dependency-first: a dependent is merged only after every dependency is accepted and merged, and it is re-checked (`make check`) on top of the accepted version.
   - A dependency that fails its gates twice blocks its dependents again; cancel or pause them.
   - Cap per harness, not overall: Codex 2, Mistral Vibe 4, Antigravity 2 (Cursor: 0, see below). Reviews (Kiro, Sonnet) do not count. A unit on the critical path may exceed its harness cap by one; note it in STATUS.md.
4. Commit everything the WP needs to the integration branch (§7) first. Worktrees start from the parent's checked-out commit; uncommitted files stay out.
5. Tier F (low-context) WPs: write the brief under the context budget in §3.1.
6. Check the machine prerequisites in §1.1 for the WP's language.

### 1.1 Machine prerequisites (DESKTOP-BQN5VN2, Windows 11, checked 2026-12-03)

Delegated agents run on this machine, in Git Bash.

| Need | State | Affects |
|---|---|---|
| Python 3.12 + uv | present (uv 0.13.9) | all Python WPs |
| .NET in `~/.dotnet` | SDK 10.0.404; runtimes 10.0.15 and 8.0.34 (8.0 added 2026-12-03 for the `net8.0` test project) | every C# WP |
| GNU make | 4.4.1 (`winget` package `ezwinports.make`), reached through the wrapper `~/bin/make` so shells started before the install find it. Recipes run in bash with `SHELL := bash` | `make check` in every WP |
| WorldBox | **0.51.2**, experimental mode on (from `Player.log`), Unity 2022.3.60f1, at `C:\Program Files (x86)\Steam\steamapps\common\worldbox`. `worldbox_Data/Managed/Assembly-CSharp.dll` is present | C# builds, f05, live checks |
| BepInEx 5 + WorldBoxBridge 0.6.0 | installed 2026-12-03: BepInEx 5.4.23.6 (win x64), `BepInEx/plugins/WorldBoxBridge.dll` 0.6.0 (release SHA-256 checked), `BepInEx/config/WorldBoxBridge.cfg` with a fresh token, and `UnlockEverything.dll` built from this repo. The game has not been started since, so nothing is live-verified | C# references, f05, live checks |
| stats database | `~/AppData/LocalLow/mkarpenko/WorldBox/stats.s3db` | h12 |
| Game paths in the plan | Windows paths in AGENTS.md, CONTRACTS.md §9.1, GAME_API.md, LIVE_TESTS.md and the f01 spec. `mods/UnlockEverything/UnlockEverything.csproj` still defaults to the Linux path; build it with `-p:WorldBoxDir=...` | – |
| Game version vs plan | GAME_API.md was researched on 0.50.0. This machine runs 0.51.2, the version upstream tested | C# WPs: recheck names in a fresh decompile |

All prerequisites for Wave 1 are in place. `dotnet build mods/UnlockEverything -c Release -p:WorldBoxDir="C:/Program Files (x86)/Steam/steamapps/common/worldbox"` succeeds against the game DLLs.

## 2. Routing matrix

Pass only option ids the target declares. Options not listed here use the defaults in the skill's `references/routing.md`.

| Tier | Use for | Harness · model | Route id | WPs |
|---|---|---|---|---|
| A | Hardest systems: concurrency, deep game or protocol integration, bugs that cascade | Codex · gpt-6.2-sol | `codex:gpt-6.2-sol#reasoningEffort=high,serviceTier=default` | the 7 hardest: f04, g10, g12, h03, h14, p04, v01 |
| A | Tricky BepInEx, Harmony or Unity-reflection work in E1 | Codex · gpt-6.2-astra | `codex:gpt-6.2-astra#reasoningEffort=high,serviceTier=default` | g01, g11 |
| B | Medium-hard: state-heavy backend, multi-file integration, tricky debugging, complex C# commands (E1), hub services (E2), rules (E3), OBS and snapshots (E5) | Cursor · Grok 4.7 | `cursor:grok-4.7#reasoning_effort=high` | f02, g04, g06, g08, g13, h01, h02, h05, h06, h08, h11, h13, r01, r03, r05, r06, p02, p05, p12, o01 |
| C | Standard: well-specified, self-contained, clear CONTRACTS.md schemas (scaffold, standard C# commands, standard tool wrappers, routine handlers) | Cursor · DeepSeek V4.1 Flash | `cursor:deepseek-v41-flash-1017#reasoning_effort=max` (depth 3) or `=high` (depth ≤ 2) | f01, f03, g02, g03, g05, g07, g09, g14, h04, h09, h16 |
| D | Overlay frontend (E6), characters and voice (E4), persona, narrative, lore and audience work (E7), multimodal, large context | Antigravity · Gemini 4 Hydrogen | `antigravity:gemini-4-hydrogen#thought_level=high` (depth 3) or `=medium` (depth ≤ 2) | h15, c01–c05, p06, p07, p09–p11, o02–o07, a01–a04, l01, l03 |
| E | Medium, self-contained modules: text and file formats, cue and lore logs | Mistral Vibe · Mistral Large 4 | `acpRegistry_mistral_vibe:mistral-large-4-0#thinking=high,mode=auto-approve` | p03, p08, r02, c06 |
| E | Medium, self-contained modules: readers, clocks, single rule evaluators, small endpoints | Mistral Vibe · GLM 5.3 | `acpRegistry_mistral_vibe:zai-glm-5-3#thinking=max,mode=auto-approve` (depth 3) or `thinking=high` (depth ≤ 2) | h12, p01, r04, r07 |
| F | Small, single-module, low context (§3.1) | Mistral Vibe · GLM 5.3; Mistral Vibe · DeepSeek V4.1 Flash | `acpRegistry_mistral_vibe:zai-glm-5-3#thinking=high,mode=auto-approve`; `acpRegistry_mistral_vibe:deepseek-v4-1-flash-1017#thinking=high,mode=auto-approve` | GLM 5.3: h10, l02. DeepSeek Flash: h07. Both get the §3.1 brief |
| QA | Gate 1, tests, hygiene | Kiro · Haiku 5.5 | `kiro:claude-haiku-5.5#effortLevel=medium` | – |
| Review | Gate 2, escalation fixer, overflow builder | Claude Code · Sonnet 5.5 | `claudePersonal:claude-sonnet-5-5#effort=high` | – |
| Research | Delegated web research | Antigravity · Gemini 4 Hydrogen | `antigravity:gemini-4-hydrogen#thought_level=medium` | – (none planned) |
| – | Not delegable | Human | – | f05 |

Each WP's `Target` row in `tasks/*.md` and the Target column in STATUS.md name the same target. Change both together.

Notes on the live catalog (2026-12-03, DESKTOP-BQN5VN2):
- **Claude:** two instances. `claudePersonal` is Claude Zach, `claudeAgent` is Claude Caden. Every Claude role uses Claude Zach (§2.2).
- **Kiro:** the `kiro` instance offers `claude-haiku-5.5` directly (note the dot), so no in-app default is needed. The old id `acpRegistry_kiro_cli:default` no longer exists.
- **Mistral Vibe:** use `acpRegistry_mistral_vibe`; the second instance `mistralVibe` is disabled. It offers `mistral-large-4-0`, `zai-glm-5-3` and `deepseek-v4-1-flash-1017`. Its `mode` defaults to `accept-edits`, which would stall an unattended unit on the first shell command, so every route passes `mode=auto-approve`. Confirm that on the first Mistral launch.
- **DeepSeek V4.1 Flash** has four live ids: `cursor:deepseek-v41-flash-1017` (tier C), `acpRegistry_mistral_vibe:deepseek-v4-1-flash-1017` (tier F), `opencode:opencode-go/deepseek-v4.1-flash` (paid Go tier, overflow, off-peak gated) and `opencode:opencode/deepseek-v4.1-flash-free` (overflow).
- **Antigravity:** two instances with the same model, `antigravity` (Caden) and `antigravity_zach`. The reasoning option is `thought_level`, not `thinking_level`. `gemini-3.8-flash` is not offered; Hydrogen replaces it, also for web research (DECISIONS O-08).
- **Codex runs only `gpt-6.2-astra` and `gpt-6.2-sol`** (user rule, 2026-12-03). The other Codex models in the catalog (`gpt-6.1-sol`, `gpt-6.1-terra`, `gpt-6-astra`, `gpt-6-luna`) are never used, also not as overflow. Every Codex WP pins its model explicitly. The routing policy marks the others off-limits in a note but does not block them, because the toolkit's test fixtures still select `gpt-6.1-sol`.
- **Cursor runs only Grok and DeepSeek** (user rule, 2026-12-03). GLM 5.3 runs only on Mistral Vibe (`zai-glm-5-3`), never on Cursor (`cursor:glm-5p3`, `cursor:glm-5p3-flash`). Mistral Vibe has no GLM 5.3 Flash, so the GLM slot in tier F uses GLM 5.3 with the low-context brief. The routing policy blocks Cursor's other models with a `role_restrictions` rule.

**User rule (2026-12-04): Cursor is out of quota for weeks and Grok is not used.** Every WP whose target says Cursor (Grok 4.7 or DeepSeek V4.1 Flash) builds on `acpRegistry_mistral_vibe:deepseek-v4-1-flash-1017#thinking=max,mode=auto-approve` (off-peak gate first). Tier A stays on Codex (Sonnet overflow); the other targets are unchanged.

### 2.1 Overflow and fallback

On a 429 or a deferral, mark the target cooling down and report. Do not hammer it. Use only the pre-approved overflow below, and write the swap in the STATUS.md Notes column. Any other swap: ask the user first.

| Primary | Pre-approved overflow, in order | Otherwise |
|---|---|---|
| A · Codex | Sonnet 5.5 builds it (E1, E2, E3, E5 WPs only) | ask |
| B · Grok 4.7 | Sonnet 5.5 builds it (E0, E1, E2, E3, E5 WPs). o01 (E6): ask | ask |
| C · Cursor DeepSeek Flash | `opencode:opencode-go/deepseek-v4.1-flash` (same model, other quota; off-peak gate), then `opencode:opencode/deepseek-v4.1-flash-free`, then Mistral Vibe GLM 5.3 | ask |
| D · Hydrogen (`antigravity`) | `antigravity_zach:gemini-4-hydrogen` (same model, other account) | ask; Grok 4.7 suits the backend-only D WPs (c03, c05, a01, a02) |
| E · Mistral Large 4 | Mistral Vibe GLM 5.3, then Cursor DeepSeek Flash | ask |
| E · Mistral Vibe GLM 5.3 | Mistral Large 4, then Cursor DeepSeek Flash | ask |
| F · low-context | the other tier F target, then `opencode:opencode/deepseek-v4.1-flash-free` with the same tier F brief | ask |
| QA · Kiro Haiku 5.5 | `claudePersonal:claude-haiku-5-5#effort=medium`, then `claudeAgent:claude-haiku-5-5` | ask |
| Review · Sonnet 5.5 | `claudeAgent:claude-sonnet-5-5` (Claude Caden). If both are limited, Opus reviews only depth-4 or shared-interface WPs; others wait | – |

Rules:
- Never route a WP down to tier F unless it meets §3.1. Routing up a tier is allowed as overflow.
- Opus never builds or tests. Sonnet builds only as the overflow above or as the escalation fixer (§4.3). Haiku builds nothing; it writes tests only in test-hardening units (§4.4).

### 2.2 Claude account preference

Every Claude subtask (Sonnet 5.5, Haiku 5.5) runs on **Claude Zach** (`claudePersonal`). **User rule (2026-12-04): never use Claude Caden (`claudeAgent`) for subtasks**, also not as a fallback. When Claude Zach is rate-limited, Claude work waits or goes to the non-Claude overflow in §2.1 (Codex for fixes; Kiro for mechanical checks); reviews wait for the reset. The parent thread's own account is set in T3, not here: if the orchestrator thread runs on Claude Caden, say so to the user once.

## 3. The brief

Every WP is self-contained in its task file. The brief only points the agent to it, so the plan stays the single source of truth. Fill `<…>` and send this as `task`:

```text
ROLE: <implementation | test>
OBJECTIVE: Complete work package <wp-id> ("<title>") exactly as its section specifies.

CONTEXT
- Repository: C:\Users\minisforum-zach\worldbox-mcp (use the worktree you are given)
- Base branch: ai-god-plan at <sha>. Create and work on branch wp/<wp-id>.
- Read first, in this order, and nothing else unless the WP says so:
  1. AGENTS.md
  2. docs/plan/tasks/<epic-file>.md: the "Epic context" section, then the "<wp-id>" section
  3. The CONTRACTS.md and GAME_API.md sections that your WP section lists
- Environment: Windows 11, run commands in Git Bash. .NET SDK in ~/.dotnet: run `export DOTNET_ROOT=$HOME/.dotnet PATH=$HOME/.dotnet:$PATH` first. uv for Python 3.12. <game line: copy the current one from plan.wave1.json> You must not start the game.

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

Never route a multi-file or large-context WP to tier F. If the agent asks for more context, do not grow the brief. Re-route the WP to tier E or C with the normal brief. Expected usage is about 12k tokens (depth 2 in the routing policy).

Tier E WPs get the normal brief, but keep it to the WP section and the contract sections it lists: Mistral Large 4 and GLM 5.3 do best on one module with a clear contract.

## 4. Accepting a WP (review pipeline)

A WP is **accepted** only after stage 1 and stage 2 pass and the parent merges it (stage 3). Review each WP as it lands; do not batch.

### 4.1 Stage 1: Kiro (Haiku 5.5), 3 mechanical checks

Kiro runs a `review` unit in shared isolation, read-only, on the WP branch. It reports pass or fail with evidence. It does not judge design and does not edit code.

1. **K1 Build and tests.** At the head of `wp/<id>`: `make check` and every line of the WP's Commands pass. Paste the last lines of output.
2. **K2 Scope and hygiene.** `git diff --name-only <base>...wp/<id>` lists only write-scope paths. For a pipelined WP that merged other unreviewed branches, check only the WP's own commits: `git log --no-merges --name-only --format= <base>..wp/<id> --not <each merged dependency branch>`; `<base>` is the commit the WP was cut from, never an older dependency tip (the skill's `scripts/verify_unit.py --base <base sha>` checks this and K1 together). No change to `hub/pyproject.toml`, `hub/uv.lock` or `*.csproj` unless they are in scope. Nothing under `docs/plan/**` or `mods/UnlockEverything/**`. No secrets (key-like strings, `.env` files).
3. **K3 Acceptance evidence.** One line per acceptance item, each naming the test (`file::test`) or command output that proves it. Items that need the live game are marked `live`. The builder's report has the 4 sections from AGENTS.md. An item with no evidence fails K3.

On a fail, start a fix round with the builder (§4.3). Sonnet does not see the WP until stage 1 passes.

### 4.2 Stage 2: Sonnet 5.5, code and contract review

A fresh `review` unit on `claudePersonal:claude-sonnet-5-5` (shared isolation, read-only; it reads `git diff <base>...wp/<id>`). The brief contains the WP section, the diff range, the acceptance list, Kiro's report, and the CONTRACTS.md and GAME_API.md sections the WP lists. Sonnet checks:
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
- Gates for a fix round: the parent runs the mechanical check itself (`make check` in the fix worktree, the scope diff, a clean tree; about two minutes) instead of a Kiro unit, then a Sonnet re-review of the fix diff only, at medium effort. First attempts keep the full Kiro then Sonnet pipeline.
- After 2 failed builder fix rounds, or when a merged WP breaks integration tests or a shared contract: one Sonnet escalation-fixer unit. If that fails, stop and ask the user.

**C# WPs are accepted "build-verified".** Their behavior needs the live game. Add them to the LIVE_TESTS.md queue. They become "live-verified" when a human runs the checks. Phase milestones need live-verified WPs.

### 4.4 Test-hardening units (Kiro)

After a WP is accepted, the parent may launch a Kiro `test` unit with write scope `hub/tests/<area>/**` or `mods/AiGodBridge/tests/**` to add unit tests, contract-validation tests and mock fixtures. It passes K1 and K2, then the parent reads the diff. Shared fixtures (`hub/tests/fakes/**`, `hub/tests/fixtures/contracts/**`) also need a Sonnet review.

## 5. Status tracking

Keep `docs/plan/STATUS.md` as a table: `wp | depth | state | target | depends on | branch | PR | notes`. Update it after every launch, gate and merge.

Only the parent or a Kiro hygiene unit the parent launched may edit STATUS.md. Builders never edit it. A Kiro hygiene unit (write scope `docs/plan/STATUS.md` only) also checks:
- every WP's Target row in `tasks/*.md` matches STATUS.md, and dependencies match ROADMAP.md;
- file ownership: no two WPs in the same wave share a write-scope path, and merged branches touched only their own scope.

It reports drift in task files and ROADMAP.md; the parent fixes those.

## 6. WPs marked `needs-refine`

Later-phase WPs (Phase 3+) have shorter sections. Before their wave launches, Opus (the parent) expands each one itself into the full format (exact write scope, contract details, acceptance tests), edits only that WP section, and commits. If the expanded scope changes the tier (for example, it becomes a single module that fits §3.1, or grows past one module for a tier E or F target), update the Target row and STATUS.md.

## 7. Branch strategy

- **Integration branch: `ai-god-plan`** (on `origin`, github.com/cadenh-dev/worldbox-mcp). Every WP branches from it and merges back into it.
- **Do not base work on `main`.** On this machine local `main` tracks `origin/main`, which is the upstream worldbox-mcp history, and it shares no commit with `ai-god-plan`. "Syncing local main" does not produce a usable base. Do not use it until the user decides how the project relates to the fork.
- The parent stays checked out on `ai-god-plan` with everything committed. `delegate_task` worktrees start from that commit.
- Each WP works on `wp/<id>`. The parent merges it into `ai-god-plan` with a merge commit and pushes `ai-god-plan` to `origin` when the user asks. Never push to `main`.
- When the user picks a final branch, replace `ai-god-plan` here, in the brief, and in `plan.wave*.json`.

## 8. Live state at handoff (2026-12-04, about 12:10 Arizona time)

This section is a snapshot for the next orchestrator. STATUS.md stays the tracker; delete this section once its queue is done.

**Repository.** The parent checkout is on `ai-god-plan`, clean. make check passes there (1876 py, 517 C#). Nothing is pushed (the user has not asked). The plugin was deployed into the game with g01, g02, g06, g07, g08, g09, g10, g11, g12, g13 and g14 (the game was not running). Run `make deploy` again only after checking WorldBox is not running (`Get-Process` matching `worldbox`).

**Nothing is running.** Every delegated unit had finished at handoff. Completions of units launched by the old orchestrator do not wake a new thread, so start fresh units for everything below.

**Provider state.** Codex (gpt-6.2-sol/astra) hit its usage limit; it returns at 15:25. Claude Zach (`claudePersonal`) is fine; never use Claude Caden (§2.2). Cursor and Grok are out (§2, user rule): Cursor-targeted WPs build on Mistral Vibe DeepSeek V4.1 Flash; run the off-peak gate before each DeepSeek launch (`python ~/.config/opencode/skills/offpeak-scheduler/scripts/offpeak.py gate --target acpRegistry_mistral_vibe:deepseek-v4-1-flash-1017`). Antigravity (`antigravity_zach`) is free. Caps: Codex 2, Mistral 4, Antigravity 2.

**Lesson from today (E2 tests rule, added).** Since h08 the hub needs `importance.toml` in every config folder. Branches cut before 15a9f09 have tests that build their own config folder with only `gods.toml`; at merge, add `write_test_importance(folder)` from `aigod.core.testing` next to the `gods.toml` write (an orchestrator integration fix, as done for h05, h06, timectl and characters). Always run make check on `ai-god-plan` after each merge.

**Queue, in order (all branches are built; worktree paths via `git worktree list`):**

1. **c02-image-engine** `wp/c02-image-engine-r2` 132d9a7. Fix round 1 done (Mistral DeepSeek); parent mechanical check PASS (1915 py, 517 C#, scope clean, merges cleanly). Next: Sonnet re-review (medium) of `git log --no-merges -p c1ef4f0..wp/c02-image-engine-r2 --not ai-god-plan` against the c02 fix list in STATUS (episode guard with ACTIVE_EPISODE_WINDOW_S 15 min and newest-folder rule, --force skips it, stale-sheet re-read, sanitized OpenAI errors RATE_LIMITED/INTERNAL, ImagesConfig.model, --seed, DecompressionBombError, fake keys, no prompt-as-path). Builder notes: ImagesConfig overrides reject_empty_strings so model = "" becomes None; --seed not range-checked.
2. **Overlay group, merge after c02 in this order:** `wp/o01-overlay-server-r2` 62c7b2d, `wp/o02-talking-heads-r2` f99dce9, `wp/o03-captions-titles-r2` 77aacfc, then `wp/c04-speech-queue-r2` 1ac131e. All four are Sonnet-approved. o01-r2 contains the round-1 o02 and c02 code, which is why c02 must merge first. make check after each merge; expect the importance.toml integration fix.
3. **r01-triggers** `wp/r01-triggers` 175770c (Sonnet overflow build; shared rules engine for r02-r07). Kiro Gate 1 PASS (2016 py; 140 rules tests stable). Next: Sonnet Gate 2 (high), then Opus sign-off (shared interface: predicate, state, engine APIs; see the builder report in the r01 thread). At merge add the trigger_fired params to CONTRACTS 3.2: `rule_id, god_id, tool, ok, fires, max_fires, state, error_code?, event_seq?`. Answers already decided: trigger_list visibility as built (gods and human see their own; director, narrator, observer see all); then.tool may be any acting tool the god may use.
4. **h04-tools-observe** `wp/h04-tools-observe` 3148b6e (Mistral DeepSeek). Kiro K1/K2 PASS; Sonnet Gate 2: changes. Send fix round 1 to its builder thread `thread:delegated-task:command%3Amcp%3A7b465850-01d8-49ee-a1b2-73ec8a8c6d9d%3Adelegate-task%3Adc1114ac-0701-4b56-a46b-1346a997ba06` (new branch `wp/h04-tools-observe-r2` from 3148b6e, merge ai-god-plan first) with:
   - M1 look: camera move with duration_s=0, then sleep LOOK_SETTLE_S (~0.25 s) before the screenshot; test the call order and args.
   - M2 find_actors: with kingdom_id read only that kingdom and its cities (list_cities); build candidates lazily and stop at limit; skip candidates whose aigod_actor_get raises BAD_ARGS (died); test bridge call counts with CountingBridge.
   - M3 do not cache the laws catalog (enabled changes during an episode); test with aigod_law_set between two reads.
   - M4 drop `spite` from war_types and `age_unknown` from ages (h05 and the bridge reject them); update tests.
   - L1 map_summary: static keys `~` water, `.` none/unclaimed, `?` other; say row 0 is north; terrain and biome legends id-only (keep name for kingdoms).
   - L2 world_overview: measure the budget with the server's serialization (ensure_ascii=False, separators (",",":")) in code and test; build at_war_with from up to 500 wars, show 10.
   - L3 cap observe page limits at 100. L4 family_tree keeps an edge when either end is on the page. L5 find_actors near: post-filter by distance. L6 missing-command error keeps detail {bridge_code, command} like act.py. L7 parametrize look over all five roles.
   - Kiro gaps: test actor_detail calls aigod_actor_get; test look sends screenshot max_dimension=1024; test a second episode gets a fresh catalog cache.
   Builder notes kept: notable = kings and city leaders (favorites and top killers need a future bridge command); hub-side ages/war_types lists; overview trim with more_* flags; cell rule; jpg.
5. **g03-actor-equipment** `wp/g03-actor-equipment` 9e51b12 (Mistral DeepSeek). Built, make check green. Decision for its open question: allow the one-line g02 fake change (`hub/tests/fakes/handlers/aigod_actors.py`: `"equipment": aigod_equipment.equipment_of(actor)`) and remove the live-check test wrappers that faked it; send that to its builder thread `thread:delegated-task:command%3Amcp%3A7b465850-01d8-49ee-a1b2-73ec8a8c6d9d%3Adelegate-task%3Abe578040-c691-430f-a3dd-f16bd977d212`, then Kiro Gate 1, Sonnet Gate 2. material is BAD_ARGS "material not supported" (no variants in 0.51.2). GAME_API 5 additions are in its report (getSlot, takeAwayItem, setStatsDirty, items.getSimple, show_in_meta_editor, EquipmentType order).
6. **g04-actor-orders** `wp/g04-actor-orders` e6d962c (Mistral DeepSeek). Built (546 C#). Next: Kiro Gate 1, Sonnet Gate 2. Decision for its open question: the live check may only kill a unit it spawned itself; otherwise drop the kill step. GAME_API 5 additions: Actor.cancelAllBeh, stopMovement, ai.ExecuteEvent (True/False/Continue).
7. **p02-obs** `wp/p02-obs` d817316 (Mistral DeepSeek). Built (60 obs tests). Next: Kiro Gate 1, Sonnet Gate 2. Decisions: keep `aigod record recover`; p12 provides the obs_port service and wires ChapterMarkers; `record status` exit 1 when OBS is unreachable is fine.
8. **Ready to launch:** h13-highlights (deps h08, h12 accepted; Cursor Grok target, so Mistral DeepSeek). After g03, g04, g07, g14 and h05 are all merged: h16-tools-act-extra. x03-gpu-packaging (adds a tts-cuda extra: a dependency change, so confirm with the user first). After r01: expand the needs-refine E3 WPs (§6).
9. **After C# merges (g03, g04):** add their GAME_API 5 entries, then deploy if the game is not running.

**Open follow-ups** are in the STATUS notes of each accepted WP (for example: h01 startup-hook registry so a TTS warmup failure exits serve, CONTRACTS 7; h08 cursor-save dirty flag; h06 refund settle-before-await; g07 double "plot could not start" prefix; power_categories and h12 live checks). Collect them into small follow-up units when the queue is empty.
