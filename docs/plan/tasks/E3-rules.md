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

## r03-prayers — Prayers (needs-refine)

| Phase 4 · implementation · 3 · Cursor Grok 4.7 (high) · depends on h12, h06, r01 · contracts §6.4 |
|---|

**Objective.** Kingdoms in trouble send prayers to their patron god (or any god); gods may answer by acting nearby and gain mana/renown.

**Scope sketch**: `rules/prayers/**`, `tools/rules_prayers.py`. Every 5 in-game years, check each kingdom's latest stats (starving/sick/army losses/war deaths) and recent disaster events; create a prayer with need and severity; text from templates (optionally LLM-written later by p-writers). Tools `prayers(open_only)`, `answer_prayer(prayer_id, tool, args)` → runs the action with a 50 % discount, marks answered, grants renown and a mana refund of `severity × 5`. Unanswered prayers expire after 10 years and lower the patron god's renown.

**Refine questions**: thresholds per need; how renown is stored and shown.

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

## r05-scenarios — Scenarios and objectives (needs-refine)

| Phase 4 · implementation · 3 · Cursor Grok 4.7 (high) · depends on r01, h11 · contracts §6.6 |
|---|

**Objective.** Start an episode from a scenario file (world, gods, speed, length) and score objectives.

**Scope sketch**: `rules/scenarios/**`, `core/commands/scenario.py`, `tools/rules_objectives.py`, example files in `hub/src/aigod/rules/scenarios/examples/` (`last_pantheon.toml`, `save_the_last_people.toml`, `biggest_empire_by_300.toml`, `sandbox.toml`). CLI `aigod scenario run <id>`: generate or load the world (upstream `generate_world` / `load_world`), dismiss windows, set speed, resolve patrons (`$patron` placeholder), start the episode, stop at `max_years`, write `exports/scoreboard.json`. Tool `objectives()` shows progress.

**Refine questions**: what "generate" parameters upstream supports (read command-reference); tie-breaks.

---

## r06-champions — Champions (needs-refine)

| Phase 4 · implementation · 3 · Cursor Grok 4.7 (high) · depends on g02, g04, g12, h05 |
|---|

**Objective.** Each god may name one mortal champion, buff it, and give it standing orders.

**Scope sketch**: `rules/champions/**`, `tools/rules_champions.py`. `name_champion(actor_id, title)`: costs `major`; sets favorite, renames to "<name>, <title>", adds a god-chosen trait set (max 3 positive traits from a whitelist), shows a label marker. `command_champion(action, x?, y?, target?)`: re-issues `aigod_actor_order` every 5 s for up to 60 s while the order is not done. On champion death publish `champion_named`-pair event `champion_fell` (add to §3.2 when refined) and let the god name a new one after 10 years.

---

## r07-human-god — Human god panel backend (needs-refine)

| Phase 5 · implementation · 2 · Mistral Vibe GLM 5.3 (high) · depends on o06 |
|---|

**Objective.** Let the user play as a god from the dashboard with the same tools and rules.

**Scope sketch**: `api/human.py` (`POST /api/human/act`, `GET /api/human/tools`), uses identity `human`; respects `human_uses_mana`. UI lives in o06.
