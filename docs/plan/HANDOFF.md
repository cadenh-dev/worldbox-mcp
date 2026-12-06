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

Every Claude subtask (Sonnet 5.5, Haiku 5.5) runs on **Claude Zach** (`claudePersonal`). **User rule (2026-12-04): never use Claude Caden (`claudeAgent`) for subtasks**, also not as a fallback. When Claude Zach is rate-limited, Claude work waits or goes to the non-Claude overflow in §2.1 (Codex for fixes; Kiro for mechanical checks); reviews wait for the reset. **User rule (2026-12-05, session 5): Claude Zach capacity is plentiful.** Use Sonnet 5.5 and Haiku 5.5 on Claude Zach freely (reviews and re-reviews never wait to save usage), and Opus 5.5 on Claude Zach at effort medium, high or xhigh (`claudePersonal:claude-opus-5-5#effort=high`) for second reviews of money-safety or shared-interface WPs and for escalations. Later the same day (extra usage, temporary): **Opus 5.5 on Claude Zach may also build** (`claudePersonal:claude-opus-5-5#effort=high`, or xhigh for depth 4). Use it as overflow for any tier when the routed builder is full, limited or failed twice, and for fix rounds; the routed builders in §2 stay first choice so the Claude reviewers stay independent. This overrides the subagent-orchestrator rule that Claude never builds, while the extra usage lasts. The parent thread's own account is set in T3, not here: if the orchestrator thread runs on Claude Caden, say so to the user once.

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

## 9. Standing lessons (from the 2026-12-04 run; apply them)

Standing user rules (kept from the old §8, which was deleted on 2026-12-05 when its queue was done): max parallelism with pipelining. Cursor and Grok are out: Cursor-targeted WPs build on `acpRegistry_mistral_vibe:deepseek-v4-1-flash-1017` (thinking max, mode auto-approve) after the off-peak gate (`python ~/.config/opencode/skills/offpeak-scheduler/scripts/offpeak.py gate --target <route>`). GLM 5.3 only on Mistral Vibe. Codex only gpt-6.2-sol/astra, for fix rounds and tier A; since 2026-12-05 also non-tier-A builds when Mistral is full (fix rounds keep priority; a fix round that finds Codex full goes to the builder's own target). Claude subtasks only on Claude Zach. Caps: Codex 2, Mistral 4 (may go higher as needed, user 2026-12-05), Antigravity 2. Never push or open PRs unless asked; never push to main. Never start WorldBox, Steam or OBS; never read the real WorldBoxBridge.cfg or stats.s3db. Never touch Parsec, RustDesk, Tailscale. Leave worktree `t3/89ae1c73` alone. The wind-down was lifted on 2026-12-05. Before `make deploy`, check WorldBox is not running (no C# merged since the g03 deploy).

User decisions (2026-12-05, second session; the design proposal is in thread `thread:delegated-task:command%3Amcp%3Accec8100-389b-4847-84f1-d4cb8235d84d%3Adelegate-task%3Ab5a17115-5ebe-4435-a64e-e4e405b817ae`): a01 uses twitchio 3.3.2 EventSub with `TWITCH_CLIENT_ID`, `TWITCH_CLIENT_SECRET`, optional `TWITCH_REFRESH_TOKEN`; a02 uses the official YouTube Data API when `YOUTUBE_API_KEY` is set, pytchat as the fallback; `!favor` is an event only (no mana); a04 ships say mode plus a confirmation-gated command mode; the `audience` identity is its own WP (a05) before a03, built on Codex sol as tier A with the money-safety review; x03 waits ("later"); cleanup WPs from the correctness LOWs (x08-x13, `tasks/X-followups.md`) and h16's missing tools (h16b) are approved; Codex and Mistral caps as above. Still open: O-03 (real models and keys) blocks live use of h14 and v01, and of a04's command mode. All twelve WPs of this session (a01-a05, h16b, x08-x13) were built, reviewed and merged on 2026-12-05 (89 of 91; make check 4302 py, 557 C#); left: x03 (user: later), f05 and the live checks (human). Done (session 3, user): hub/pyproject.toml now says `twitchio>=3.3.2,<4`; the lock still pins 3.3.2. User hold (session 3): x03 and the follow-up candidates below wait until the user has run f05 and the new LIVE_TESTS rows, so real in-game findings batch with them. Follow-up candidates: a cancellation mid-handler refunds a world that already changed (multi-step cast, edit_actor between calls, write_book after create; needs a shared-pipeline decision); the Windows flake in tests/memory/bible/test_bible_service.py (PermissionError on a temp file; passes alone); the shared-contract and C# LOWs listed in tasks/X-followups.md.
- Merging pipelined branches built before a shared-interface WP (a05 added Role.audience): run make check after each merge; tests that loop over every Role can break (h16b, integration fix 57e22f6).
- Claude Zach can hit its 5-hour limit mid-run (2026-12-05 at about 06:00, reset 06:30): reviews fail with "rate limit reached"; relaunch them after the reset, never on Claude Caden. r07, v01 and l03 were specced, built and merged on 2026-12-05. Follow-up nits are in each merged WP's STATUS row; C# LOWs and shared-contract LOWs stay open (see `tasks/X-followups.md`).

- Session 4 (2026-12-05, Linux PC, user at the game): f05, h16b, x13, a04 live-checked (results in STATUS). Fixes merged and deployed: age_changed chronicle hook and earned plot progress (89e8d81), av<19 for stt, disabled runner needs no model fields, README Linux note (0bcebdc). Phase 6 drafted: `tasks/E8-pantheon-depth.md` (g15, r08, o08, o09). Next: g15 and o08 in parallel, r08 pipelined on built g15, o09 last.
- Brief lesson: point the builder at every spec that already decides the behavior it touches. A hub-small-fixes builder unmuted overlay speech because its brief did not cite o02 ("play it muted"; live playback is `[tts] live_playback`, D-08); the parent reverted it.
- Native Linux WorldBox needs Steam launch options `./run_bepinex.sh %command%`, else no plugin loads. `make deploy` now deploys AiGodBridge and UnlockEverything; check that no `worldbox` process runs first (`ps -eo comm | grep -x worldbox`, not `pgrep -f`, which matches its own shell).
- Live hub tests without models: a scratch config folder (copy of `config/hub.toml`, `balance.toml`, `importance.toml`) with a gods.toml holding one god and `runner = { enabled = false }`; `aigod serve --config-dir <folder>`; episodes and `data/` then live beside that folder.
- New flake: `tests/studio/music/test_music_service.py::test_follow_ticks_periodically` (about 1 in 5). Known flake: `tests/audience/voting/test_voting_service.py::test_voting_service_consumes_audience_messages_and_shuts_down`. Rerun before treating either as a failure.

STATUS.md is the live tracker. Running units are listed there with their target; their threads hold the reports.

- Money safety (r04, r02, h14): any WP that reserves, grants or spends mana or USD needs, in its brief and its Sonnet review, the checklist: one manager lock around check, escrow and insert with re-checks after awaits; escrow shielded (`_finish_shielded`) with refund on failure or cancellation; payouts only after a successful save, retried exactly once; a failed grant caught, logged and the tick continued; no condition that pays by time alone. Point the reviewer at `hub/src/aigod/rules/bets/manager.py` as the reference.
- JSONL: never `str.splitlines()` on JSON lines (U+2028/2029/0085 split records); split on "\n" and treat only a torn FINAL line as recoverable (x05, x06).
- Pipelined branches carry unreviewed dependency code: check ancestry before merging a dependent.
- E2 tests rule: test config folders with gods.toml also need `write_test_importance(folder)` (integration fixes at merge).
- Kiro: tell it never to write logs into a worktree (a stray `r04_check.log` blocked cleanup).
- A Sonnet "LOW only, approve" verdict that names one small concrete fix: the orchestrator may apply it and merge without another round (o05, x05, x06, r01 precedents); say so in STATUS.
- Session 5 (2026-12-05, Phase 6): builders stopped with scope questions three times (o08 fixture needs replay.py and schemas; r08 bulk read and pre-escrow validation). Answer inside the current scope when possible (r08: per-kingdom reads, manager-owned charge like bets), record the decision in the WP section, and relaunch as `-r2` from the parent head; a new worktree cannot check out a branch another worktree holds.
- Any WP that changes a contract model also regenerates `hub/schemas/**`: put it in the write scope. On Windows the schema export writes LF over the CRLF checkout; judge drift with `git diff --ignore-cr-at-eol`.
- Kiro briefs: paste the builder's report (K3 checks it), and judge K2 on the builder's own commits; a worktree starts at the parent head at launch, which may include later orchestrator STATUS commits.
- Money-safety WPs: run the Sonnet review and an independent Opus second review (Claude Zach, high) in parallel. On r08 Sonnet approved while Opus found two MEDIUMs (destroyed patron kingdom treated as an outage; state across a world reload), each proven with a throwaway test.
- Overlay WPs: ask for screenshots with the worst case (4 gods, full rows) and with light and dark colors; o08 and o09 review findings came from the screenshots (dock jump, soft disc shadow, unreadable badge letter). `color-mix` needs Chromium 111+; guard it with `@supports`.
- Session 6: a Kiro Gate 1 unit with worktree isolation ran `git switch --detach` in the main checkout (the brief named the main repo path), so the parent's next merge landed on a detached HEAD (redone; check `git reflog` when a review reports "restored the repo"). Review briefs: do not name the main checkout path as the place to work; say "work only in the worktree you were given; run `pwd` first; never run git switch, checkout or reset outside it". Prefer worktree isolation for reviews that run commands.
- Session 7 (2026-12-06, Linux PC CadenCachy, live pass). Machine: CachyOS, Python 3.12 + uv 0.13.5, .NET SDK 8.0.428 (net8.0 tests), GNU make 4.4.1 (zsh aliases `make` to `make -j32`; use `command make`), WorldBox 0.51.2 + BepInEx 5.4.23.5 + WorldBoxBridge 0.6.0, Steam launch option `./run_bepinex.sh %command%` set, RX 7900 XTX 24 GB + ROCm 10.2. Routes on this PC: Claude Zach (`claudePersonal`) DISABLED, Kiro only as `acpRegistry_kiro_cli`, so Gate 1/Gate 2 could not run here; the parent reviewed x16/x17 itself (scope, diff, screenshots, make check in a temporary worktree) and said so in STATUS. Build and review WPs on the Windows PC with the full fleet; bring merged results back for live checks.
- User rules (session 7): every subagent is a T3 subagent (`delegate_task`), never the native Agent tool. Hub god/dashboard tokens are local identity labels; storing them in a git-ignored file is fine (session file: `data/s7/tokens.env`, 0600); never commit them.
- Hub with TTS: start with `uv run --locked --extra tts aigod serve …`. A plain `uv run`/`uv sync --locked`/`make check` removes the extra from the venv, and `speak` then fails with INTERNAL "TTS unavailable". Run `make check` in a separate worktree while a live hub runs from the main checkout.
- T3's Antigravity sessions get only T3's own MCP list; `agy mcp add` (user-wide ~/.gemini/config) does not reach them. An Antigravity god uses an MCP client script instead (session 7: scratchpad `mira/mira_call.sh` with the hub's `mcp` 2.x `Client` + `streamable_http_client`). Claude sessions in T3 DO load Claude Code local-scope MCP servers: `claude mcp add --transport http --scope local <name> <url> --header "Authorization: Bearer …"` (header AFTER name and url; `--header` is variadic).
- On-demand gods: a god driven only while the user chats = `mcp_external` + a local-scope MCP entry (`aigod-mira` registered on the Linux PC); the user opens a Claude thread in this project and talks to it.
- Live config for a pass: copy `config/` to a git-ignored folder (`data/s7/config`) and run `aigod serve --config-dir ../data/s7/config`; episodes and data then live under `data/s7/`. `[religion]` lives in balance.toml (already enabled), not hub.toml.
- Brief lesson (x17): a contract-model WP that adds a fixture needs `hub/tests/fixtures/contracts/**` in its write scope, else the builder invents a second fixture folder.
- Session 8 (2026-12-06, Windows build round, orchestrator on Claude Zach Opus 5.5): x18, x19, x20 built, reviewed and merged; x21 closed; x16/x17 Sonnet re-reviews approve. Lessons:
  - A research unit before a C# needs-refine WP pays off: x20's read-only Codex unit decompiled the game, found the patch points and answered the refresh/lifetime questions, so the spec and GAME_API §11 were right the first time and both reviewers verified the names against the decompile.
  - Codex can hit its usage limit mid-run (reset 2026-12-10). Its fix-round worktrees still held finished, uncommitted work: commit it as found on the fix branch, run the mechanical check yourself (make check, scope, tests named in the brief), read the diff against the findings, then the Sonnet re-review. Say so in STATUS.
  - Ask builders to save screenshots under `C:\Users\minisforum-zach\AppData\Local\Temp\<wp>-shots\`; Antigravity's own temp folder is deleted after the run.
  - Reviewers of a fix branch read the docs on that branch, which predate later contract commits: tell them to read docs with `git show ai-god-plan:docs/plan/<file>`. Tell reviewers not to run the schema export (it rewrites every schema with LF; one did and restored it).
  - `make check` never deploys (`DeployToWorldBox=false`); only `make deploy` copies DLLs into the game. A Kiro unit claimed otherwise.
  - PowerShell 5.1 `Set-Content -Encoding utf8` writes a BOM; edit files with the Edit tool or Python.
  - Bubble/thought lookups: the pipeline reserves an ActionRecord seq at call start and writes the record at the end, so never match "newest seq above a high-water mark" against god_action events; match tool + args and keep a handled set (x19).
  - Tests that wait for a call count race with hub state that is briefly empty (r08 re-resolve); wait for content with a timeout (x20). Reproduce suspected flakes with 10 parallel pytest processes.
- Session 9 (2026-12-06, Linux PC CadenCachy, live pass; orchestrator Claude Opus 5.5 in T3). All 17 C# livechecks passed (f04, g01-g15, x20 -> accepted-live); hub rows x14-x19, r08 adopt, h16b, o08/o09 main parts passed; h12 FAIL and p07 atlas FAIL (x23, x25). Lessons:
  - Drive interactive livechecks from the agent: run `aigod livecheck <wp>` in the background with stdin from a FIFO (`mkfifo`, keep it open with a long `sleep > fifo`), read the log, relay each question, `echo y > fifo`. Never auto-answer a step that asks the human to DO something (session 9 lost g11's display-mode step that way).
  - Find ids yourself instead of asking for debug Unit Info: scan `aigod_actor_get` in parallel batches from a recent id, or read kingdom `king_id` / city `leader_id` via `aigod_meta_get`. Old worlds have actor ids far above 600/5000.
  - The human often leaves the game paused; check `aigod_world_time.paused` before steps that need movement or years, and say "unpause" first.
  - Point the camera for the human (`aigod_camera_follow` / `aigod_camera_move`) and re-show short visuals by hand (`aigod_marker_show`) when they missed them. No bridge command opens game windows; give the click path.
  - Save the human's world first (`worldbox_save_world folder=aigod_<tag>`) before a check that loads or changes worlds (g01, g06 rebellion, g09 book).
  - `pkill -f 'aigod serve …'` also matches the calling shell; the shell exits 1 but the hub still stops. Wait for "Finished server process" in the log, not with `pgrep -f` (it matches itself).
  - To exercise god tools without waiting for a wake, call the hub MCP with the god's token (mcp 2.x `Client` + `streamable_http_client`, `httpx2` client; result has `is_error`, tools have `input_schema`).
  - `uv run --locked --extra tts` for every hub command while the TTS hub runs (ruff and pytest too), else uv drops the extra from the shared venv.
  - Definition of done without streaming (user question at the end of session 9): x23 fixed, h12 and the r08 prayer retested, milestones M2-M4 passed, open live rows run. Tracked in STATUS "Road to done"; x24-x30 and x03 are optional polish.
