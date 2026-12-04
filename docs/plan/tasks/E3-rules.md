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

## r02-prophecies — Prophecies (needs-refine)

| Phase 4 · implementation · 3 · Mistral Vibe Mistral Large 4 (high) · depends on r01 · contracts §6.3 |
|---|

**Objective.** A god declares a public prophecy with a machine-checkable condition and deadline; the hub resolves it and pays or takes mana.

**Scope sketch**: `rules/prophecies/**`, `tools/rules_prophecies.py`. Tools `prophesy(text, condition, deadline_year, stake)`, `prophecies(state?)`. Stake is reserved at declaration. Resolution on event/year ticks via the predicate evaluator. Publishes `prophecy_declared` (importance 50) and `prophecy_resolved` (75). Text is shown on the overlay as a title card when declared (if o03 is present).

**Refine questions**: limits on open prophecies per god; can other gods sabotage (yes by default); renown score kept where (objectives in r05).

---

## r03-prayers — Prayers (needs-refine)

| Phase 4 · implementation · 3 · Cursor Grok 4.7 (high) · depends on h12, h06, r01 · contracts §6.4 |
|---|

**Objective.** Kingdoms in trouble send prayers to their patron god (or any god); gods may answer by acting nearby and gain mana/renown.

**Scope sketch**: `rules/prayers/**`, `tools/rules_prayers.py`. Every 5 in-game years, check each kingdom's latest stats (starving/sick/army losses/war deaths) and recent disaster events; create a prayer with need and severity; text from templates (optionally LLM-written later by p-writers). Tools `prayers(open_only)`, `answer_prayer(prayer_id, tool, args)` → runs the action with a 50 % discount, marks answered, grants renown and a mana refund of `severity × 5`. Unanswered prayers expire after 10 years and lower the patron god's renown.

**Refine questions**: thresholds per need; how renown is stored and shown.

---

## r04-bets — Bets between gods (needs-refine)

| Phase 4 · implementation · 2 · Mistral Vibe GLM 5.3 (high) · depends on r01 · contracts §6.5 |
|---|

**Objective.** Gods bet mana on outcomes; the hub holds stakes and settles automatically.

**Scope sketch**: `rules/bets/**`, `tools/rules_bets.py`. Tools `bet_propose(claim_text, condition, deadline_year, stake, to_god?)`, `bet_accept(bet_id)`, `bets()`. Both stakes are escrowed (`bet_stake`). Settlement on condition true (proposer wins) or deadline (acceptor wins). Publishes `bet_placed`, `bet_settled`.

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
