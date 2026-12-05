# E3 — Gameplay rules (Python)

## Epic context

Rules turn the sandbox into a game between gods: delayed effects, prophecies, prayers, bets, scenarios with objectives, and champions. All rules live in `hub/src/aigod/rules/<rule>/` and expose tools in `hub/src/aigod/tools/rules_<rule>.py`. State is saved in `episodes/<id>/rules.json` under a key per rule (`triggers`, `prophecies`, …) through a shared helper.

**Shared pieces (built by r01, used by the rest):**
- `rules/predicate.py`: evaluates a CONTRACTS.md §6.1 `Predicate` against (new event, stats reader, current year). `event` leaves match only the event being processed; `stat` leaves read `StatsReader.latest`; `year` reads the current year; `exists` asks the bridge (`aigod_meta_get`) with a 10 s cache.
- `rules/state.py`: `RulesState.load/save(episode)`, one key per rule; atomic write (temp file + rename).
- `rules/engine.py`: subscribes to the event bus and to year ticks; calls registered rule handlers (`on_event(event)`, `on_year(year)`). Each rule package registers itself in its `service.py`.

All Phase 4 WPs are marked **needs-refine** (HANDOFF.md §6) except r01, which is fully specified.

---

## r01-triggers — Triggers and delayed effects

| Field | Value |
|---|---|
| Phase | 4 |
| Role · depth | implementation · 3 |
| Target | Cursor · Grok 4.7 (reasoning_effort=high) |
| Depends on | h08-event-bus, h06-mana, h05-tools-act, h12-stats-reader |
| Read | CONTRACTS.md §3, §6.1, §6.2, §8.2 (rules row) |

**Objective.** Let a god schedule an action for later, or bind it to a condition ("when X happens, do Y").

**Write scope**: `hub/src/aigod/rules/__init__.py`, `hub/src/aigod/rules/predicate.py`, `hub/src/aigod/rules/state.py`, `hub/src/aigod/rules/engine.py`, `hub/src/aigod/rules/service.py`, `hub/src/aigod/rules/triggers/**`, `hub/src/aigod/tools/rules_triggers.py`, `hub/tests/rules/test_predicate.py`, `hub/tests/rules/test_triggers.py`, `hub/tests/rules/test_engine.py`.

**Spec**
1. Build the shared pieces above.
2. Tools: `trigger_create(when, then:{tool, args}, repeat=once|every, max_fires≤10, expires_year?)` → `rule_id` (max 10 armed per god; `then.tool` must be an acting tool the god may use; validate args now with the tool's params model); `trigger_list()`; `trigger_cancel(rule_id)`.
3. Firing: run `then` through `pipeline.call(identity_of_owner, tool, args, via="runner")` with intent `"trigger <rule_id>"`. Mana is charged at fire time; on failure publish `trigger_fired` with `ok=false` and the error code.
4. `{"in_years": n}` is converted to `{"at_year": current + n}` at creation.

**Acceptance**: predicate tests for every leaf and combinator; a trigger fires once on a matching event; `every` respects `max_fires`; expired triggers stop; failure path refunds and logs.

---

## r02-prophecies — Prophecies

| Field | Value |
|---|---|
| Phase | 4 |
| Role · depth | implementation · 3 |
| Target | Mistral Vibe · Mistral Large 4 (thinking=high) |
| Depends on | r01-triggers |
| Read | CONTRACTS.md §3.1, §3.2, §4.2, §6.1, §6.3, §8; this epic's context |

**Objective.** A god declares a public prophecy with a machine-checkable condition and deadline; the hub resolves it and pays or takes mana.

**Write scope**: `hub/src/aigod/rules/prophecies/**` (`__init__.py`, `models.py`, `manager.py`, `service.py`), `hub/src/aigod/tools/rules_prophecies.py`, `hub/tests/rules/test_rules_prophecies*.py`, `hub/tests/rules/prophecies_support.py` (optional). Use r01's shared pieces as they are (`rules/predicate.py`, `rules/state.py` incl. `dump_rule`, `rules/engine.py`, `tests/rules/rules_support.py`); do not edit them. Model the package on `rules/triggers/`.

**Spec**
1. `models.py`: `Prophecy` exactly as CONTRACTS §6.3, plus internal fields kept in rules state only (`created_year`, `declared_seq?`, `resolved_seq?`, `payout`). Persist under the rules-state key `prophecies` as `{"items": {id: record}, "next_id": int, "renown": {god_id: int}}` with `dump_rule`-style dumping that keeps `null` match values. Ids `pro_<n>`.
2. Tool `prophesy(text, condition, deadline_year, stake)` (acting, so it passes the turn gate and is logged; group `rules`; roles god and human; `price_key=None`, so the pipeline charges nothing):
   - `text` 1..200 chars after strip; `condition` a CONTRACTS §6.1 Predicate (no `at_year`/`in_years` forms); `stake` int 5..100; `deadline_year` int with `current_year + 1 <= deadline_year <= current_year + 200`. The current year comes from `rules_engine.current_year()`; unknown year → its HubError passes through.
   - At most 3 open prophecies per god → `RATE_LIMITED`.
   - The condition may not come true by time alone: evaluate it with every `event`, `stat` and `exists` leaf taken as false for each year from the current year to `deadline_year`; if any is true → `BAD_ARGS` (a certain prophecy; covers year-only conditions, `any[year>=N, event]` and `all[not event, year>=N]`). It is evaluated once at declaration without an event, with the year just read from the bridge (not the engine's cached year); if it is already true → `BAD_ARGS` "condition is already true".
   - The stake is paid at declaration: `mana_ledger.reserve(god, stake, "prophesy")` then `commit(...)` at once (logged as a `reserve` ManaEntry; restart-safe). `INSUFFICIENT_MANA` passes through. A god without a mana pool (human) stakes nothing and wins nothing.
   - Save the record, then publish `prophecy_declared` (source `rules`, caused_by the god; params `prophecy_id, god_id, text, deadline_year, stake`; text `"<god_id> prophesies: <text>"`; importance from `config/importance.toml`). o03 already turns this event into a title card from `params.text`.
   - Returns `{prophecy}`.
3. Tool `prophecies(state=None, limit=20, offset=0)` (all roles, not acting, free): every prophecy is public; filter by state; newest first; `{prophecies, total, has_more, renown}` where `renown` is `{god_id: int}`. `limit` 1..50.
4. `manager.py` registers with `rules_engine` as `prophecies`:
   - `on_event(event)`: for each open prophecy, skip events `caused_by` the prophet (a god cannot fulfil its own prophecy with its own acts; other gods may help or sabotage) and events with `seq` at or below its `declared_seq`; evaluate the condition with the event; true → fulfilled.
   - `on_year(year)`: evaluate each open prophecy without an event; true → fulfilled; otherwise, when `year > deadline_year` → failed. Fulfilment is checked before expiry in the same tick.
   - Fulfilled: `mana_ledger.grant(god, stake * 2, "grant", ref_seq=<resolved event seq or None>)` (capped by the god's max as the ledger does), renown +1, state `fulfilled`, `resolved_year`. Failed: no mana, state `failed`. Both publish `prophecy_resolved` (params `prophecy_id, god_id, outcome: fulfilled|failed, payout, event_seq?`; text `"<god_id>'s prophecy came true: <text>"` or `"... failed: <text>"`). Resolve each prophecy exactly once (save state before paying; on restart an already-resolved prophecy is never paid again).
   - A predicate that raises `HubError` (no world, bridge down) leaves the prophecy open; log WARNING once per prophecy and code, then DEBUG (as r01 does).
5. `service.py` with `PRIORITY = 56` (after triggers 55): loads state, registers the manager, sets port `prophecy_manager`.
6. Set `prophecy_declared = 50` in `config/importance.toml` is the orchestrator's job (done with this spec); read importance from config, do not hard-code it.

**Acceptance** (each a test; real hub with fake bridge, mana and bus, as r01's tests do)
- Declare: stake leaves the balance (`reserve` ManaEntry), `prophecy_declared` published with the params, title text present; validation errors (text, stake, deadline bounds, 4th open prophecy, condition already true, insufficient mana).
- Fulfil by another god's event → `stake*2` granted, renown +1, `prophecy_resolved` fulfilled; the prophet's own event does not fulfil it.
- Fulfil by a stat or year leaf on a year tick; fail after the deadline (no payout); fulfilment before expiry in the same tick.
- Restart: open prophecies reload and still resolve; a resolved one is never paid twice; `null` match values survive.
- `prophecies` listing, filter, pagination, renown.
- `make check` passes.

**Commands**: `cd hub && uv run pytest -q tests/rules`; `make check`.

---

## r03-prayers — Prayers

| Field | Value |
|---|---|
| Phase | 4 |
| Role · depth | implementation · 3 |
| Target | Cursor · Grok 4.7 (high) → builds on Mistral Vibe DeepSeek V4.1 Flash (thinking=max) per the HANDOFF 2 user rule |
| Depends on | h12-stats-reader, h06-mana, r01-triggers |
| Read | CONTRACTS.md §3.2 (`prayer`, `prayer_answered`), §4.2 (ManaEntry kind `answer_prayer`), §6.4 (Prayer), §8 (rules row, errors); **money-safety reference: `hub/src/aigod/rules/bets/manager.py`** (lock, shielded finish, payout after save, retry once); `aigod.rules.engine`, `aigod.rules.state`; `aigod.mcp_server.pipeline.ToolPipeline.call` (port `tool_pipeline`) and how `rules/triggers/manager.py` calls it; `aigod.mana.ledger.ManaLedger.price` and `.grant`; `aigod.mana.ownership.OwnershipGrid` (public; make your own instance); `aigod.stats` (`stats_reader` port: `latest`, `series`) and the column names in `hub/tests/fixtures/stats/build_fixture.py` |

**Objective.** Kingdoms in trouble send prayers; a god may answer by acting inside that kingdom, and gets back half the action's price plus a bonus, and renown.

**Write scope**: `hub/src/aigod/rules/prayers/**` (new package), `hub/src/aigod/tools/rules_prayers.py`, `hub/tests/rules/prayers/**`.

**Decisions (Opus refine; CONTRACTS §3.2 updated)**
- The "50 % discount" is a **rebate**: the action runs through the normal pipeline at full price (mana checks, cooldowns and refunds stay in one place); after it succeeds, the god is granted `ceil(quote × 0.5) + severity × 5` with ManaEntry kind `answer_prayer`, where `quote` is `ledger.price(...)` for the same call taken just before it.
- "Nearby" = the action's tile is owned by the prayer's kingdom (own `OwnershipGrid`, refreshed at most every 10 s before the check). A tool call without a tile (`x`/`y`, or the first point of `points`) is refused with `BAD_ARGS "answer with an action at a place in the kingdom"`.
- Renown: per-god integers in rules state key `prayers` (`renown`), separate from prophecy renown; shown by `prayers()`. +1 to the answering god; −1 (floor 0) to the patron when its kingdom's prayer expires unanswered.

**Spec**
1. Detection (`detect.py`, pure functions over stats rows): every in-game year where `year % 5 == 0` (rules engine `on_year`), for each kingdom with a stats row: `famine` when `starving / population` ≥ 0.10; `plague` when `sick / population` ≥ 0.05; `war` when the sum of `deaths_weapon` over the last 5 yearly rows ≥ 10 % of population; `monsters` when the sum of `deaths_eaten` over the last 5 rows ≥ 5 %; `disaster` when an event of type `worldlog_disaster_*` (or `god_action` with `params.category == "disaster"`) named the kingdom in the last 5 years (from the engine's events). Severity 1..5 by ratio bands (famine 10/20/30/40/50 %, plague 5/10/20/30/40 %, war and monsters 10/20/30/40/50 % and 5/10/20/30/40 %, disaster 1 + number of such events, max 5). Population 0 or missing → skip. One prayer per kingdom per check: the need with the highest severity (ties: the order famine, plague, war, monsters, disaster); no new prayer when that kingdom already has an open one; at most 20 open prayers overall.
2. Prayer records (§6.4): `prayer_id` `pr000001`…, `patron_god_id` = the god whose `patron_kingdom_id` is that kingdom (else null), `text` from a template per need with the kingdom name, `expires_year = created_year + 10`. Publish `prayer` (params `prayer_id, kingdom_id, need, severity, patron_god_id?`). On each year tick, open prayers with `year >= expires_year` become `expired` (and lower the patron's renown); `ignored` is not used by this WP.
3. Tool `prayers(open_only=true, limit=20, offset=0)` (all roles, free): `{prayers, total, has_more, renown: {god_id: int}}`, newest first.
4. Tool `answer_prayer(prayer_id, tool, args)` (god, human; free itself, `price_key=None`). Money-safety checklist (Sonnet reviews against it):
   - Under one manager lock: the prayer exists (`NOT_FOUND`), is `open` (`BAD_ARGS`), not being answered by another call (`RATE_LIMITED "being answered"`); `tool` is an acting tool other than `answer_prayer` and the rules tools (`BAD_ARGS`); the tile check passes. Mark it `answering` in memory, take the `quote`, release the lock.
   - Run `tool_pipeline.call(identity, tool, args, via)` (same via as the outer call). A `HubError` clears `answering` and re-raises; the pipeline has already refunded its own reservation. Cancellation also clears `answering` (in a `finally`).
   - On success, re-take the lock, set `answered`, `answered_by`, `answered_year`, renown +1, and save rules state (shielded, like `_finish_shielded` in the pipeline). Only after the save succeeds: `ledger.grant(god, rebate, "answer_prayer", ref_seq)`, retried exactly once; a second failure is logged and never raised. The human (no mana pool) gets no rebate.
   - No mana is ever granted by time alone; expiry only changes state and renown.
   - Publish `prayer_answered` (params `prayer_id, god_id, tool, rebate, renown`). Return `{prayer_id, result: <the action's data>, rebate, renown}`.
5. `service.py` (`PRIORITY = 57`): creates the manager, registers it as `"prayers"`; needs `stats_reader`, `mana_ledger`, `tool_pipeline`; without `stats_reader` no prayers are created (logged once).

**Acceptance** (each a test; fake bridge, fake stats reader, temp config folders with `write_test_importance`)
- Detection: each need at its threshold and bands; highest severity wins with the tie order; skip at population 0; no duplicate open prayer; the 20 cap; only on years divisible by 5.
- Expiry and patron renown −1 (floor 0); `prayers()` output and paging.
- answer_prayer: success path (action ran at full price, then the exact rebate granted after the save, renown +1, `prayer_answered`); refused tool / non-acting tool / no tile / tile outside the kingdom → `BAD_ARGS` and no action; a failing action leaves the prayer open and grants nothing; a concurrent second answer → `RATE_LIMITED`; cancellation clears `answering`; a failing save grants nothing; a failing first grant is retried once; the human gets no rebate.
- `make check` passes.

**Commands**: `cd hub && uv run pytest -q tests/rules/prayers`; `make check`.

---

## r04-bets — Bets between gods

| Field | Value |
|---|---|
| Phase | 4 |
| Role · depth | implementation · 2 |
| Target | Mistral Vibe · GLM 5.3 (thinking=high) |
| Depends on | r01-triggers |
| Read | CONTRACTS.md §3.2, §4.2, §6.1, §6.5, §8; this epic's context; the r02 section (same patterns) |

**Objective.** Gods bet mana on outcomes; the hub holds stakes and settles automatically.

**Write scope**: `hub/src/aigod/rules/bets/**` (`__init__.py`, `models.py`, `manager.py`, `service.py`), `hub/src/aigod/tools/rules_bets.py`, `hub/tests/rules/test_rules_bets*.py`. Use r01's shared pieces as they are; model the package on `rules/triggers/` (and r02 if merged); do not edit them.

**Spec**
1. `Bet` exactly as CONTRACTS §6.5 plus internal fields in rules state (`to_god?`, `created_year`, `accepted_seq?`, `winner?`, `payout`). Persist under the rules-state key `bets` (`{"items": {...}, "next_id": int}`), keeping `null` match values (`dump_rule`). Ids `bet_<n>`. `state` is from the proposer's side: `won` = the claim came true.
2. Tools (group `rules`; roles god and human; the caller must have a mana pool, else `BAD_ARGS` "betting needs a mana pool"):
   - `bet_propose(claim_text, condition, deadline_year, stake, to_god=None)` (acting, `price_key=None`): `claim_text` 1..200; `condition` a §6.1 Predicate; `stake` 5..100; `deadline_year` in `current_year+1 .. current_year+100` (`rules_engine.current_year()`); `to_god` an enabled god other than the caller, or None (open to any god); condition already true → `BAD_ARGS`; at most 3 bets per god in `proposed` or `active` → `RATE_LIMITED`. The proposer's stake is escrowed at once: `mana_ledger.reserve(god, stake, "bet_propose")` then `commit` (logged as `reserve`; the ledger has no debit with kind `bet_stake` yet). State `proposed`.
   - `bet_accept(bet_id)` (acting): `NOT_FOUND` for an unknown id; `BAD_ARGS` when the bet is not `proposed`, the caller is the proposer, `to_god` is someone else, or the deadline has passed. The acceptor's equal stake is escrowed the same way; state `active`; publish `bet_placed` (params `bet_id, proposer, acceptor, stake, deadline_year, claim_text`; caused_by the acceptor).
   - `bets(state=None, limit=20, offset=0)` (all roles, free): all bets are public; newest first; `{bets, total, has_more}`.
3. `manager.py` registers with `rules_engine` as `bets`:
   - `on_event(event)`: for `active` bets, skip events `caused_by` the proposer and events at or below `accepted_seq`; condition true → proposer wins.
   - `on_year(year)`: `active`: condition true (no event) → proposer wins; else `year > deadline_year` → acceptor wins. `proposed` and `year > deadline_year` → `void`, the proposer's stake comes back.
   - Payout: `mana_ledger.grant(winner, 2*stake, "bet_payout", ref_seq)`; void: `grant(proposer, stake, "bet_payout")`. Grants are capped by the god's max (ledger rule). Save state before paying; each bet settles exactly once, also across restarts.
   - Publish `bet_settled` (params `bet_id, proposer, acceptor?, winner?, outcome: won|lost|void, payout`).
   - A predicate `HubError` leaves the bet open; warn once per bet and code, then debug.
4. `service.py` with `PRIORITY = 57`; port `bet_manager`.

**Acceptance** (each a test; real hub with fake bridge, mana and bus, as in r01's tests)
- Propose: escrow and validation (text, stake, deadline, to_god, self, 4th open bet, already-true condition, no mana pool, insufficient mana).
- Accept: escrow, `bet_placed`, refusals (own bet, wrong `to_god`, not proposed, deadline passed, unknown id).
- Proposer wins on another god's event and on a stat or year leaf; the proposer's own event does not settle it; acceptor wins after the deadline; unaccepted bet voids with the stake back.
- Restart: open bets reload and settle once; `null` match values survive.
- `bets` listing, filter, pagination.
- `make check` passes.

**Commands**: `cd hub && uv run pytest -q tests/rules`; `make check`.

---

## r05-scenarios — Scenarios and objectives

| Field | Value |
|---|---|
| Phase | 4 |
| Role · depth | implementation · 3 |
| Target | Cursor · Grok 4.7 (high) → builds on Mistral Vibe DeepSeek V4.1 Flash (thinking=max) per the HANDOFF 2 user rule |
| Depends on | r01-triggers, h11-snapshots |
| Read | CONTRACTS.md §3.2 (`objective_progress`), §6.1, §6.6, §8.2 (rules row), §10 (`episode.json` `scenario_id`, `exports/scoreboard.json`); `aigod.contracts.config.ScenarioConfig` and `aigod.core.config.load_scenario` (already exist); `aigod.rules.engine.RulesEngine` (`register`, `evaluate`, `publish`, `current_year`), `aigod.rules.state.RulesState`, `aigod.rules.prophecies.service` (service pattern); `aigod.core.commands.serve` and `aigod.core.episode.Episode.create(scenario_id=…)`; upstream `docs/upstream/worldbox-mcp/command-reference.md` rows `generate_world`, `load_world`, `dismiss_window`, `set_speed`, `pause` |

**Objective.** Start an episode from a scenario file (world, gods, speed, length) and score its objectives.

**Write scope**: `hub/src/aigod/rules/scenarios/**` (new package, incl. `examples/*.toml`), `hub/src/aigod/core/commands/scenario.py`, `hub/src/aigod/tools/rules_objectives.py`, `hub/tests/rules/scenarios/**`. Not `aigod.contracts` (the `ScenarioConfig` model exists), not `core/commands/serve.py`.

**Decisions (Opus refine; CONTRACTS §3.2 and §10 updated)**
- Upstream `generate_world` takes only `zone_x`/`zone_y`. `size` maps to zones: `small` 4×4, `medium` 6×6, `large` 8×8 (any other → `BAD_ARGS`; live check confirms the feel). `template` must be `"default"` (else `BAD_ARGS`). `seed` is recorded in `episode.json` `state.scenario_seed` but the game cannot apply it (say so in the CLI output).
- Scenario lookup: `<config>/scenarios/<id>.toml`, then the package `examples/<id>.toml`.
- `check = "at_end"`: evaluated once at the end. `check = "always"`: an achievement, awarded once, the first time it is true (on any event or year tick), with its year.
- Scoreboard order: points desc, then the earlier year of the god's last award, then god id.
- The scenario run ends at `start_year + max_years`: score, write the scoreboard, pause the game, log "scenario finished; stop the hub". The hub keeps serving (no self-shutdown).

**Spec**
1. `rules/scenarios/load.py`: `find_scenario(config_dir, id) -> ScenarioConfig` (lookup above; unknown → `NOT_FOUND` listing the ids found); `expand_objectives(scenario, patrons: dict[god_id, kingdom_id|None]) -> list[BoundObjective{objective_id, god_id, predicate, check, points}]`: `god = "*"` → one per scenario god; `$patron` in any `exists.id` or `stat.id` (and `event.kingdom_id`) is replaced by that god's patron kingdom id; a god without a patron gets the objective marked `unscorable` (0 points, reason in the scoreboard).
2. Four examples in `examples/`: `sandbox.toml` (no objectives, `max_years = 200`), `last_pantheon.toml` (§6.6 example), `save_the_last_people.toml` (one `always` objective on a city count via `stat`, one `at_end` `exists`), `biggest_empire_by_300.toml` (`at_end` `stat` population of `$patron` ≥ a value; `max_years = 300`). Each loads with `load_scenario` (test).
3. `rules/scenarios/manager.py` (`ScenarioManager`, registered with the rules engine as `"scenario"`): built only when `episode.json` has `scenario_id`. On start: load the scenario, read patrons from the god registry, record `start_year` (first known year > 0) in rules state key `scenario`. `on_event` / `on_year`: evaluate unawarded `always` objectives with `engine.evaluate`; an award publishes `objective_progress` (params `objective_id, god_id, points, achieved: true, year, final: false`) and saves state. When `year >= start_year + max_years` (once): evaluate `at_end` objectives (no event), publish one `objective_progress` per bound objective with `final: true`, write `exports/scoreboard.json` atomically, call the bridge `pause` (errors logged), mark finished in state. Restart-safe: awards and `finished` come from rules state.
4. `scoreboard.json`: `{scenario_id, title, start_year, end_year, finished: bool, gods: [{god_id, points, rank, objectives: [{objective_id, points, achieved, year?, unscorable?}]}]}`.
5. `service.py` (`PRIORITY = 58`, after the other rules): creates the manager when the episode has a `scenario_id`; otherwise nothing.
6. Tool `objectives()` in `tools/rules_objectives.py` (all roles, free, read-only): `{scenario_id, title, years_left, finished, scoreboard: [...]}` as above; no scenario → `NOT_FOUND`.
7. CLI `aigod scenario list` (ids and titles from both places) and `aigod scenario run <id> [--slug S]`: load the config and the scenario; every scenario god and the director must be enabled in `gods.toml` with the right role, and every enabled `god`-role identity must be in the scenario (`BAD_ARGS` naming the mismatch). Then through the bridge: `generate_world {zone_x, zone_y}` or `load_world {path: save}`; wait until `aigod_ping.world_loaded` and `list_kingdoms` returns at least one kingdom (poll every 2 s, 120 s timeout → exit 1); `dismiss_window`; `set_speed {speed}`; create the episode with `Episode.create(..., scenario_id=id)` and `state.scenario_seed`; then run the same server as `aigod serve --episode <folder>` (call the serve module's function; do not edit it). `--dry-run` validates and prints the plan without bridge calls.

**Acceptance** (each a test; fake bridge, temp config folders with `write_test_importance`)
- Lookup order and NOT_FOUND; all four examples load; size→zones and the template/size errors.
- Objective expansion: `*`, a named god, `$patron` replacement in exists/stat/event leaves, no patron → unscorable.
- `always` awarded once with its year and an `objective_progress` event; `at_end` only at the end; the end runs once (restart-safe), writes the exact scoreboard (order and tie-breaks) and pauses the game.
- `objectives()` output; no scenario → NOT_FOUND.
- CLI: gods mismatch errors; `--dry-run`; `run` calls generate/load, waits for the world (timeout path), dismisses, sets speed, and creates the episode with `scenario_id` (serve start replaced by a stub in tests).
- `make check` passes.

**Commands**: `cd hub && uv run pytest -q tests/rules/scenarios`; `make check`.

**Live check (human)**: `aigod scenario run sandbox` on a running game: a medium world generates, the welcome window closes, speed is x5 (or the file's), the episode folder has `scenario_id`.

---

## r06-champions — Champions

| Field | Value |
|---|---|
| Phase | 4 |
| Role · depth | implementation · 3 |
| Target | Cursor · Grok 4.7 (high) → builds on Mistral Vibe DeepSeek V4.1 Flash (thinking=max) per the HANDOFF 2 user rule |
| Depends on | g02-actor-editor, g04-actor-orders, g12-markers, h05-tools-act |
| Read | CONTRACTS.md §2.3 (`aigod_actor_get`, `aigod_actor_set`, `aigod_actor_traits`, `aigod_traits_list`, `aigod_actor_order` and its notes), §2.11 (markers), §3.2 (`champion_named`, `champion_fell`), §8 (rules row, errors), §9.3 (`[tool_tiers]` `name_champion`, `command_champion`); `aigod.rules.engine.RulesEngine` (`register`, `publish`, `current_year`), `aigod.rules.state.RulesState`, `aigod.rules.prophecies.service` (service pattern); `aigod.tools.act` (how an acting tool is priced through the pipeline with `price_key`); `aigod.studio.characters.store.CharacterStore` (god `color_hex`) |

**Objective.** Each god may name one mortal champion, buff it, and give it orders that the hub re-issues until done.

**Write scope**: `hub/src/aigod/rules/champions/**` (new package), `hub/src/aigod/tools/rules_champions.py`, `hub/tests/rules/champions/**`. The orchestrator adds the two `[tool_tiers]` rows to `config/balance.toml` (done with this refine).

**Decisions (Opus refine; CONTRACTS §3.2 and §9.3 updated)**
- Money: both tools are acting tools priced only by the pipeline (`price_key` = the tool name, tiers `major` and `minor`). The WP never reserves, grants or refunds mana itself. A failure in the **first** bridge write raises, so the pipeline refunds; later partial failures (a rejected trait, a marker error) still count as success and are reported.
- Death: detected from `favorite_dead` / `favorite_killed` events naming the champion in `actor_ids` (a champion is a favorite), and on each year tick by `aigod_actor_get` (`BAD_ARGS "… not found"` = dead).
- Trait whitelist: a module constant of positive actor traits, intersected at call time with `aigod_traits_list(kind="actor")` (cached per episode); unknown ids are dropped and reported. The live check confirms the ids.

**Spec**
1. `rules/champions/manager.py` (`ChampionManager`, registered with the rules engine as `"champions"`; state in rules state key `champions`: per god `{actor_id, name, title, named_year, state: alive|fallen, fell_year?}` plus a history list). One live champion per god; an actor can be the champion of only one god; after a fall the god may name a new one only when `current_year >= fell_year + 10` (else `GAME_REJECTED` with the year it is allowed). Year 0 (unknown) never unlocks.
2. `name_champion(actor_id, title, traits=[])` (god, human): `title` 1..24 characters after trimming, no control characters; `traits` at most 3, from the whitelist (`BAD_ARGS` otherwise). Steps: `aigod_actor_get` (alive; dead or unknown → `BAD_ARGS`), `aigod_actor_set {name: "<current name>, <title>" trimmed to 40, favorite: true}` (failure raises → refund), `aigod_actor_traits {add: traits}` (rejections reported), `aigod_marker_show {kind: label, actor_id, text: "<god display name>'s champion", color_hex: the god's sheet color or "#FFD700", duration_s: 8, god_id}` (errors logged). Saves state, publishes `champion_named` (params `god_id, actor_id, name, title, traits`), returns `{actor_id, name, traits_added, traits_rejected}`.
3. `command_champion(action: go_to|attack|stop, x?, y?, target_actor_id?)` (god, human): argument rules exactly as `aigod_actor_order` (§2.3). No live champion → `NOT_FOUND`. The first order is sent synchronously and its `{accepted, reason}` returned. For `go_to` and `attack`, a background task (one per god; a new command cancels the old one) re-issues the same order every 5 s for up to 60 s, and stops early when done: `go_to` when the champion is within 2 tiles (Chebyshev) of the target; `attack` when the target is dead or gone; either when the champion dies. `stop` sends once and cancels the task. Task errors are logged, never raised; all tasks are cancelled on hub shutdown (`add_shutdown_hook`).
4. On death (event or year tick, once per champion): state `fallen`, `fell_year`, cancel its order task, publish `champion_fell` (params `god_id, actor_id, name, year, event_seq?`).
5. Tool `champions()` (all roles, free, read-only): every god's champion and state, plus when a fallen god may name again.
6. `service.py` (`PRIORITY = 59`).

**Acceptance** (each a test; fake bridge; temp config folders with `write_test_importance`)
- name_champion: rename and favorite, traits added and rejected, the label marker (and its error ignored), `champion_named`, state saved; dead actor `BAD_ARGS`; one champion per god and per actor; title and trait validation; a failed `aigod_actor_set` leaves mana unchanged (pipeline refund) and saves nothing; the god was charged the `major` tier on success.
- command_champion: arg errors; no champion `NOT_FOUND`; re-issue every 5 s until done or 60 s (fake clock or patched sleep; no real waiting); early stop for go_to (within 2 tiles) and attack (target dead); a new command cancels the old task; stop; shutdown cancels tasks.
- Death by event and by year tick, published once; the 10-year cooldown and its error; year 0 never unlocks.
- `champions()` output; restart restores state.
- `make check` passes.

**Commands**: `cd hub && uv run pytest -q tests/rules/champions`; `make check`.

**Live check (human)**: name a champion on a unit, see the new name, favorite star, traits and the label; order it to walk 20 tiles and see it arrive; kill it and see `champion_fell`.

---

## r07-human-god — Human god panel

| Field | Value |
|---|---|
| Phase | 5 |
| Role · depth | implementation · 3 |
| Target | Antigravity · Gemini 4 Hydrogen (high) (was Mistral GLM 5.3; the refine added the dashboard panel, which o06 did not build) |
| Depends on | o06-dashboard |
| Read | CONTRACTS.md §4.1 (ActionRecord, `via: dashboard`), §8 (roles; the `human` role), §9.3 (`human_uses_mana`), §12 (error JSON, the `/api/human/*` rows); `hub/src/aigod/api/routes.py` (`_check_auth`, `_STATUS_MAP`, `_error_json`, `_NO_STORE`; reuse by import, do not edit), `hub/src/aigod/overlay/tree/service.py` (drop-in route registration on `http_routes`), `aigod.mcp_server.pipeline.ToolPipeline.call` (port `tool_pipeline`), `aigod.tools._registry.ToolRegistry.list_for` / `ToolSpec.input_schema` (port `tool_registry`), `aigod.gods.registry.GodRegistry.human_identity`; `overlay/dashboard/dashboard.js` (`apiFetch`, token handling, banner) |

**Objective.** Let the user play as a god from the dashboard, through the same pipeline, rules, prices and logs as the AI gods.

**Write scope**: `hub/src/aigod/api/human/**` (new package: `__init__.py`, `routes.py`, `service.py`), `hub/tests/api/human/**`, `overlay/dashboard/human.js`, `overlay/dashboard/human.css`, and in `overlay/dashboard/index.html` only: one new `<section>` for the panel plus the `<link>` and `<script type="module">` tags for the two new files. Not `hub/src/aigod/api/routes.py`, not `dashboard.js` (if `human.js` needs `apiFetch`, copy the small fetch-with-bearer helper; the token is read the same way, from the same storage key).

**Decisions (Opus refine; CONTRACTS §12 updated)**
- The human acts only through `tool_pipeline.call(identity, tool, args, Via.dashboard)` with the identity from `GodRegistry.human_identity()` (never build a `GodIdentity` yourself). Pricing, `human_uses_mana`, cooldowns, the turn gate, the decision log and the `god_action` event all come from the pipeline. No `human_action` event is published (the `god_action` with `caused_by = "human"` covers it).
- The human may call every tool `list_for(human)` returns, acting or not.
- Results stay small: the response carries `data` and `image_count`, never image bytes.

**Spec**
1. `api/human/service.py` (`PRIORITY = 23`, after `api` (22)): append the two routes to `http_routes` when present (like `overlay/tree/service.py`).
2. `GET /api/human/tools?group=` → `{tools:[{name, group, description, acting, price_key, input_schema}]}` for the human identity, sorted by group then name; `group` filters (unknown group → empty list). No human identity (no dashboard token) → the same 503 as `_check_auth`.
3. `POST /api/human/act` body `{tool: str (1..64), args: object = {}}` (unknown keys → 400 BAD_ARGS; a non-object body → 400). Calls the pipeline. 200 → `{ok: true, tool, result: <ToolResult.data>, image_count: int}`. A `HubError` → `{error: {code, message}}` with `_STATUS_MAP` plus: `FORBIDDEN_ROLE` 403, `NOT_YOUR_TURN` 409, `INSUFFICIENT_MANA` 409, `COOLDOWN` 409, `RATE_LIMITED` 429, `BUDGET_EXCEEDED` 409; anything else 500 `INTERNAL` (logged). Auth exactly as the other `/api` routes.
4. Dashboard panel ("Act as god"): a tool `<select>` grouped by `group` (from `/api/human/tools`, loaded once after the token is known); a short description; an args `<textarea>` prefilled with a JSON skeleton of the tool's required properties (`null` placeholders); an `intent` input shown for acting tools (sent as `args.intent` when non-empty); a Run button (disabled while a call is in flight); the result or error rendered as text in a `<pre>` (`textContent` only, never `innerHTML`), with the error code highlighted. Invalid JSON in the textarea shows an inline error and sends nothing. The panel follows the existing dashboard look (reuse its CSS variables) and works at 1280 px and phone width.

**Acceptance** (each a test; Starlette `TestClient` or httpx ASGI transport; fake bridge; temp config folders with `write_test_importance`)
- tools: lists only what the human may use (compare with `list_for`), sorted, `group` filter, each entry has `input_schema`; 401 without token; 503 without the dashboard token configured.
- act: a free tool succeeds and logs an ActionRecord with `via = "dashboard"`, `god_id = "human"`; an acting tool runs through the pipeline (a `god_action` event with `caused_by = "human"`); with `human_uses_mana = false` no mana is charged, with `true` the human pool is charged at the tool price; error mapping for BAD_ARGS (bad args and bad body), NOT_FOUND (unknown tool), FORBIDDEN_ROLE, GAME_REJECTED, BRIDGE_UNAVAILABLE, INSUFFICIENT_MANA; an unexpected exception → 500 `INTERNAL` without a traceback in the body; images are counted, not returned.
- `human.js`: no bundler; `node --check overlay/dashboard/human.js` passes if node is present (else note it); the page loads with the fake hub (`uv run aigod dev fake-hub`) without console errors (manual; note it in the report).
- `make check` passes.

**Commands**: `cd hub && uv run pytest -q tests/api/human`; `make check`.

**Live check (human)**: open the dashboard during an episode, pick `cast` with a tile in a kingdom, run it, and see the power in the game, the decision row, and (with `human_uses_mana = true`) the human's mana drop.

---
