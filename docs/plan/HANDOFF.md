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

## 8. Live state at handoff (refreshed 2026-12-05; first written 2026-12-04 23:20 Arizona time)

Snapshot for the next orchestrator. STATUS.md stays the tracker. Delete this section (keep §9) once its queue is done.

**Repository.** `ai-god-plan` at or after `9b446a7` (r05 merge), clean. Nothing pushed (the user has not asked). Last green `make check`: 3521 py, 557 C# (after the r05 merge). AiGodBridge last deployed 21:02 with g03; no C# merged since. Before `make deploy`, check WorldBox is not running. Known flaky test: a World Bible history test (`hub/tests/memory/bible/test_bible_service.py`) failed once under load and passed on rerun; and WinError 10055 (socket buffers) can hit `test_images_backends.py` when several suites run at once; rerun alone.

**Progress.** 83 WPs: 71 merged (53 Python/web accepted, 18 C# accepted-build), 4 built and in review (below), 8 not started. About 86% merged; with the 4 in review, about 90%. Nothing is live-verified: the game has never been started with our mods; f05 and every LIVE_TESTS row are open.

**User rules (standing).** Max parallelism with pipelining. Cursor and Grok are out: Cursor-targeted WPs build on `acpRegistry_mistral_vibe:deepseek-v4-1-flash-1017` (thinking max, mode auto-approve) after the off-peak gate (`python ~/.config/opencode/skills/offpeak-scheduler/scripts/offpeak.py gate --target acpRegistry_mistral_vibe:deepseek-v4-1-flash-1017`). GLM 5.3 only on Mistral Vibe. Codex only gpt-6.2-sol/astra, for fix rounds and tier A only (ask before other builds). Claude subtasks only on `claudePersonal` (Claude Zach), never `claudeAgent`. Caps: Codex 2, Mistral 4, Antigravity 2 (Kiro and Sonnet reviews do not count). Never push or open PRs unless asked; never push to main. Never start WorldBox, Steam or OBS; never read the real WorldBoxBridge.cfg or stats.s3db. Never touch Parsec, RustDesk, Tailscale. Leave worktree `t3/89ae1c73` alone. At handoff time the user asked to **wind down: no new builds** until they say otherwise.

**Queue: nothing is running.** All four units below finished and were reviewed by the orchestrator on 2026-12-05; their next steps are not launched (wind-down). Old unit threads, if you need the full reports, are `thread:delegated-task:command%3Amcp%3Accec8100-389b-4847-84f1-d4cb8235d84d%3Adelegate-task%3A<id>`. WP worktrees live under `~/.t3/worktrees/worldbox-mcp/`; find each with `git worktree list | grep <branch>`.

| WP | State | Last unit id | Branch (head, base) | Next step |
|---|---|---|---|---|
| r03-prayers | Kiro PASS; Sonnet **changes** (money-safety holds line by line) | `9daae875-1529-47d1-8dd1-21aa822ce3ce` (Kiro) | wp/r03-prayers (a060d54) | Codex sol fix round on `wp/r03-prayers-r2` (merge ai-god-plan first): **MEDIUM** `answer_prayer` must be `acting=False` (`hub/src/aigod/tools/rules_prayers.py:91`), update the assertion at `hub/tests/rules/prayers/test_prayers.py:60`, add a test through `RoundRobinGate`. **LOW** wrap `manager.py` lines ~465-483 in try/finally with `self._answering.discard(args.prayer_id)`. **Optional LOW** use `ledger.quote` not `ledger.price` (`manager.py:521`; then patch `quote` in `test_the_rebate_uses_the_price_taken_just_before_the_action`). Small enough for the orchestrator to apply itself (precedent §9). Then mechanical check, Sonnet re-review (medium), merge. Accepted builder calls: inner via = mcp; disaster events in memory only; the rebate is lost on a crash between the answered save and the grant |
| l01-books-authoring | Kiro **PASS** (9 tests cover all acceptance items) | `6baf685d-aea4-4eaf-8e30-6801f7d31877` (Kiro) | wp/l01-books-authoring (d582bc3, base d9deb98) | Sonnet Gate 2 on `d9deb98...d582bc3`. Tell Sonnet the Kiro gaps: text edge values 200/4000 not asserted; narrator/director reads tested only via `can_use`; atomic-write retry untested. Then merge |
| p05-timelapse | **built** (50 tests, real ffmpeg ran, make check green) | `5ac93bb3-496b-4c3b-9976-b50d605ff788` (build) | wp/p05-timelapse (10b4f02, base e916098) | Kiro Gate 1, Sonnet, merge. Builder notes for review: an OBS `record_status` failure is reported as skip reason `scene_switch_failed`; `frames.jsonl` paths are episode-relative POSIX; duplicate-year lines keep the first PNG that exists |
| r06-champions | **built** (56 tests, make check green) | `7044c665-5682-4314-a62d-0779966fc24b` (build) | wp/r06-champions (828e676, base e91fb97) | Kiro Gate 1, then Sonnet with the money-safety check (pipeline pricing only), merge. Builder notes: `champion_fell` is published by name (HubEventType has no member; consider adding one); refusals are GAME_REJECTED; `champion_named.traits` = traits_added; a refused first order still starts the re-issue task; `champions()` includes a state "none" row |

These are reviews and fix rounds, not new builds, so they may run during the wind-down. Codex caps: 2; Kiro and Sonnet do not count.

**Not started (needs-refine unless noted).** r07 human-god panel (o06 merged: ready to spec; Mistral GLM). l03 wiki export (needs l01). v01 benchmark (r05 merged: ready to spec; tier A Codex; also needs O-03 models). a01-a04 audience: a design unit finished; its full proposal is in thread `thread:delegated-task:command%3Amcp%3Accec8100-389b-4847-84f1-d4cb8235d84d%3Adelegate-task%3Ab5a17115-5ebe-4435-a64e-e4e405b817ae` (WP sections, CONTRACTS additions, dependency findings) and is blocked on the user decisions below. x03 GPU packaging (dependency change: user). f05 (human).

**Waiting on the user.**
1. Audience (from the design unit): (a) Twitch login with twitchio 3.3.2: add TWITCH_CLIENT_ID/SECRET/REFRESH_TOKEN (rec.), raw IRC over websockets, or pin twitchio<3 (dependency change); (b) YouTube: official Data API via httpx when YOUTUBE_API_KEY is set, pytchat fallback (rec.), or pytchat default; (c) `!favor <god>`: event only (rec.) or mana grants; (d) voice: say + confirmation-gated command mode (rec.) or say only; (e) a03 needs a new `audience` role touching registry, permissions, pipeline and ledger: recommended as its own small WP with a money-safety review before a03.
2. h16 builder's gaps: a recolor tool (`color_index`, §2.13), an unequip tool, a `list_plots` tool for cancel_plot ids.
3. x03 (`tts-cuda` extra), whether Codex may take non-tier-A builds when Mistral is full, O-03 (real models and caps for h14; copy `config/models.example.toml` to `config/models.toml`).

**Follow-ups.** Each merged WP's STATUS row lists its LOW nits and live-check needs; collect them into small follow-up WPs when the queue is empty (e.g. p11 seed the event buffer from disk; o06 bounded JSONL paging; o07 keep the last tree on refresh errors; p10 public SpeechQueue rate limit; p04 snap --fps 29.97 to /1001).

**Prompt for the next orchestrator** (paste as the first message of a new Claude Code thread on Claude Zach):

```text
You are the orchestrator for the AI God for WorldBox project in C:\Users\minisforum-zach\worldbox-mcp (branch ai-god-plan). You never build work packages yourself; you route, review, merge and sign off.

Read, in order: AGENTS.md; docs/plan/HANDOFF.md (all of it, especially §2 routing, §2.2, §4 review pipeline, §8 "Live state at handoff", which is your queue, and §9 standing lessons); docs/plan/STATUS.md. Then call orchestrator_capabilities once, and run `make check` on ai-god-plan.

Standing user rules are in HANDOFF §8 (models, caps, off-peak gate, Claude Zach only, no pushes, no game/Steam/OBS, wind-down state). Follow them.

Start with the §8 queue:
- Nothing is running. The §8 table gives each WP's exact next step:
  - r03: apply Sonnet's MEDIUM (answer_prayer acting=False + a RoundRobinGate test) and the try/finally LOW, yourself or via a Codex sol fix round on wp/r03-prayers-r2; Sonnet re-review; merge.
  - l01: Sonnet Gate 2 (pass on the Kiro gaps listed in §8); merge.
  - p05, r06: Kiro Gate 1, Sonnet Gate 2 (r06 with the money-safety check), merge. Launch these gates in parallel.
- After each merge run make check (background, then t3_background_wait).
- Do not start new builds unless the user lifts the wind-down. If they do: spec r07 and v01 (ready), then the audience WPs once the user answers the decisions in §8.
- Leave the t3/89ae1c73 worktree alone.

Update STATUS.md after every launch, gate and merge. Delete HANDOFF §8 (keep §9) once its queue is done. End with a short status for the user: what merged, what is waiting on them.
```

## 9. Standing lessons (from the 2026-12-04 run; apply them)

STATUS.md is the live tracker. Running units are listed there with their target; their threads hold the reports.

- Money safety (r04, r02, h14): any WP that reserves, grants or spends mana or USD needs, in its brief and its Sonnet review, the checklist: one manager lock around check, escrow and insert with re-checks after awaits; escrow shielded (`_finish_shielded`) with refund on failure or cancellation; payouts only after a successful save, retried exactly once; a failed grant caught, logged and the tick continued; no condition that pays by time alone. Point the reviewer at `hub/src/aigod/rules/bets/manager.py` as the reference.
- JSONL: never `str.splitlines()` on JSON lines (U+2028/2029/0085 split records); split on "\n" and treat only a torn FINAL line as recoverable (x05, x06).
- Pipelined branches carry unreviewed dependency code: check ancestry before merging a dependent.
- E2 tests rule: test config folders with gods.toml also need `write_test_importance(folder)` (integration fixes at merge).
- Kiro: tell it never to write logs into a worktree (a stray `r04_check.log` blocked cleanup).
- A Sonnet "LOW only, approve" verdict that names one small concrete fix: the orchestrator may apply it and merge without another round (o05, x05, x06, r01 precedents); say so in STATUS.
