# X — Follow-ups (Python cleanup from review LOWs)

## Epic context

Reviewers approved many WPs with LOW findings and recorded them in STATUS.md. On 2026-12-05 the user chose to build cleanup WPs that take only the **correctness** LOWs (cancel windows, lost payouts or refunds, crashes, missing tests that hide a risk) and skip cosmetic ones. Each WP below groups LOWs by area so write scopes do not overlap.

Rules for every WP here:
- Each item names a defect, the fix and the test. Write the test first and watch it fail. If the code is already correct, keep the test, say so in the report, and change no code for that item.
- Change only what an item needs. No refactors, no renames, no reformatting outside the lines you fix.
- C# LOWs are out of scope (they need a deploy and a live check; they wait for the f05 baseline). Shared contract LOWs (`allow_inf_nan` on the remaining floats, `EventMatch` coercion, a `HubEventType` member for `champion_fell`, `ActionRecord.year` validation) wait until the audience WPs have merged, because a01, a03 and a05 edit the contracts in this wave.
- New test files use names that are unique across `hub/tests` (pytest runs without package `__init__` files).
- The report lists each item with its test name and whether code changed.

---

## x08-money-cleanup — Cancel windows and refunds in the money paths

| Field | Value |
|---|---|
| Phase | follow-up |
| Role · depth | implementation · 3 |
| Target | Codex · gpt-6.2-sol (high) — money paths and cancellation |
| Depends on | a05-audience-role (both edit `mana/ledger.py`; create the branch from the a05 branch tip or merge `wp/a05-audience-role` first) |
| Read | HANDOFF.md §9 money-safety checklist (reference `hub/src/aigod/rules/bets/manager.py`); CONTRACTS.md §4.2, §7 (`ManaLedger`); `aigod.mana.ledger`; `aigod.mcp_server.pipeline` (`_finish_shielded`, refund on failure); `aigod.tools.act` (module docstring, `_sweep`, `cast_power`, `edit_actor`); `aigod.rules.champions.manager` (`name_champion`, `_finish_naming`); `aigod.tools.lore_books.write_book` |

**Objective.** Close the four money LOWs that reviewers left open: a refund that can be paid twice after a cancellation, calls that changed nothing but keep the mana, calls that changed the world but get refunded, and a champion naming that swallows a cancellation.

**Write scope**: `hub/src/aigod/mana/ledger.py` (only `refund`), `hub/src/aigod/tools/act.py`, `hub/src/aigod/rules/champions/manager.py`, `hub/src/aigod/tools/lore_books.py`; new tests `hub/tests/mana/test_ledger_refund_order.py`, `hub/tests/tools/test_act_money_paths.py`, `hub/tests/rules/champions/test_champion_cancel.py`, `hub/tests/tools/test_lore_books_save_failure.py`; the smallest edits to existing tests in those packages whose pinned behavior an item changes (list each).

**Items**
1. **h06, refund order.** `ManaLedger.refund` credits the balance, then awaits `_record`, and only then releases the cooldown and settles the reservation. A cancellation during that await leaves the reservation open with the mana already back, so a later refund pays twice. Fix: release the cooldown and settle before the `_record` await, as `reserve` stores before its log line. Test: a writer that blocks; cancel the refund during the write; the balance is credited exactly once, the reservation is settled, a second `refund` raises BAD_ARGS, `open_reservations() == 0`.
2. **h05, a stop that changed nothing keeps the mana.** In `_sweep`, a first call that the bridge stops early (`stopped` in `SWEEP_STOPS`) with 0 accepted pulses returns `ok: false` and the pipeline commits the mana. Fix: when nothing was accepted and nothing completed, raise `HubError(GAME_REJECTED, <the stop message>, {"stopped": <value>, "bridge_code": <error_code when present>})` so the pipeline refunds. `cast_power` follows the same rule: a result with `stopped` in `SWEEP_STOPS` and 0 accepted pulses raises GAME_REJECTED. A stop after at least one accepted pulse keeps today's behavior (`ok: false`, mana spent). Update the module docstring. Tests through the real pipeline and ledger: refunded on a first-call stop with 0 pulses (sweep and cast); charged when one pulse was accepted before the stop; `stopped: deadline` unchanged.
3. **h05, `edit_actor` partial failure.** Traits are written first, then `aigod_actor_set`. When the traits call changed something (`added` or `removed` not empty) and `aigod_actor_set` then fails, the HubError refunds a call that changed the world. Fix: in that case return `ok: false` with `error: {code, message}`, `completed: ["traits"]` and the traits fields, so the mana stays spent. When the traits call changed nothing, keep raising. Tests through the pipeline: charged on traits-then-set-failure; refunded when no trait changed and the set fails.
4. **h05, real-ledger end-to-end test.** One test runs `cast`, `cast_area` and `spawn` through the real `ToolPipeline` with the real `ManaLedger` and checks the balance, `mana.jsonl` lines and `decisions.jsonl` costs agree for a success, a bridge failure (refund) and a cancellation during the handler (refund, no open reservation).
5. **r06, swallowed cancellation.** `name_champion` discards the cancellation that `_finish_shielded` returns (`result, _ = ...`), so the task's cancel count stays raised and a later `await` in the same task can be cancelled by surprise. Fix: when it returns a cancellation, call `asyncio.current_task().uncancel()` (when there is a task), log one INFO line, and return the result (the rename happened; the charge stays). Test: cancel during an in-flight `aigod_actor_set` (a bridge call that waits on an event); the call returns the champion, the record is saved, `current_task().cancelling() == 0` afterwards, and the pipeline commits.
6. **r06, the re-check after the rename.** In `_finish_naming`, `_check_may_name(..., owns_claim=True)` runs after the game rename; if it raises, the pipeline refunds a rename that happened. Fix: catch `HubError` from that re-check, log a WARNING with the reason, and continue (the claim already makes the naming exclusive). Test: patch the re-check to raise; the call returns, the charge stays, the record is saved, the warning is logged.
7. **l01, unpriced book.** In `write_book`, an `OSError` from `store.save` after `aigod_book_create` succeeded raises, so the pipeline refunds although the game has the book. Fix: catch `OSError` from `store.save`, log it, and return the result with `file: null`, `saved: false` and `error: {code: "INTERNAL", message: "book text could not be saved"}`; skip the bible index line. The charge stays. Test: a store whose `save` raises `PermissionError` after the bridge created the book; the call returns, the mana is charged, nothing is written to the bible.

**Acceptance**: one test per item as named above; existing tests pass (or are minimally updated and listed); `make check` passes.

**Commands**: `cd hub && uv run pytest -q tests/mana tests/tools tests/rules/champions`; `make check`.

**Live check (human)**: none beyond the existing h05, r06 and l01 rows.

---

## x09-runner-bench-cleanup — Runner and benchmark accounting LOWs

| Field | Value |
|---|---|
| Phase | follow-up |
| Role · depth | implementation · 3 |
| Target | Codex · gpt-6.2-sol (high) — USD accounting (tier A areas h14, v01) |
| Depends on | h14-runner, v01-benchmark (merged) |
| Read | HANDOFF.md §9 money-safety checklist (USD here); CONTRACTS.md §3.2 (`runner_stopped`, reason `error` added for this WP), §9.1 `[runner]`, §9.5, §9.6, §10 (`runner_usage.jsonl`, `data/bench`); `aigod.runner.loop`, `aigod.runner.budget`, `aigod.runner.service`, `aigod.bench` |

**Objective.** Fix the runner and benchmark LOWs that can lose events, under-count spend, or end a god loop silently.

**Write scope**: `hub/src/aigod/runner/**`, `hub/src/aigod/bench/**`, `hub/tests/runner/**`, `hub/tests/bench/**`.

**Items**
1. **Silent loop end.** An unexpected exception ends a god loop without `runner_stopped`. Fix: catch unexpected exceptions per turn, log them (type and traceback, never prompts or keys), back off `min(60, 5 * 2**n)` seconds, and continue; after 5 unexpected failures in a row, stop the loop and publish `runner_stopped` with `reason: "error"` and `detail` = the exception type name (CONTRACTS §3.2). A successful turn resets the count. Tests: one failure then success continues; 5 in a row stop with the event; `CancelledError` still ends the loop at once without the event.
2. **Drained events lost.** When a turn is skipped (budget wait, gate, cooldown), the events already drained from the subscription are dropped. Fix: keep them for the next turn in a bounded buffer (the newest 200; count what was dropped and tell the model, the way `wait_events` reports `dropped`). Test: a skipped turn's events reach the next prompt.
3. **Subscription cap.** A god that used all 5 subscriptions cannot resubscribe after NOT_FOUND (for example after a hub restart). Fix: on NOT_FOUND, unsubscribe what the loop still holds (ignore NOT_FOUND), then subscribe again; never hold more than one subscription per loop. Test with the real subscription service: 6 resubscribe cycles succeed.
4. **Uncertain failures.** A provider call that fails after the request may have been billed (timeout or connection reset after sending) counts no output. Fix: settle such a failure at the reserved maximum (input tokens as sent, output at `max_tokens`) and log it as uncertain; a failure known to happen before sending (connection refused, 4xx before the body) settles at 0. Test both, with the `runner_usage.jsonl` lines.
5. **Startup check.** The start check prices one turn as `cost(max_input_tokens, 0)` and ignores the episode cap. Fix: use `cost(max_input_tokens, max_tokens)` and refuse to start a god whose single-turn worst case exceeds its own budget or the episode budget (`runner_stopped` reason `config`, as today for config errors). Test: a budget below one worst-case turn refuses; one just above starts.
6. **v01, unrecorded launch.** An interrupt between launching a run and writing its `run.json` (inside the record build, or before `write_json`'s replace) leaves a run that spent money but has no record, so `--resume` runs it again. Fix: write a provisional `run.json` (`state: "launched"`, the start time, the seat map) before starting the subprocess, and replace it with the final record afterwards; `--resume` treats a `launched` run as done-with-unknown-result and does not re-run it (it reports it). Test: an interrupt right after launch leaves a `launched` record and `--resume` skips it.

**Acceptance**: one test per item; existing runner and bench tests pass; `make check` passes.

**Commands**: `cd hub && uv run pytest -q tests/runner tests/bench`; `make check`.

**Live check (human)**: with O-03 models and keys only (blocked until then).

---

## x10-hub-core-cleanup — Time requests, event cursor, subscriptions, decision log

| Field | Value |
|---|---|
| Phase | follow-up |
| Role · depth | implementation · 2 |
| Target | Mistral Vibe · DeepSeek V4.1 Flash (thinking max) — the Cursor DeepSeek route under the 2026-12-04 rule |
| Depends on | h07, h08, h09, x07 (merged) |
| Read | CONTRACTS.md §3.2 (`time_changed`), §10 (`episode.json` state); `aigod.timectl.arbiter`, `aigod.timectl.events`; `aigod.events.poller`, `aigod.events.cursor`, `aigod.events.subscriptions`; `aigod.decisions` (the 64 KB chunk scan of x07) |

**Objective.** Fix four LOWs in hub core services and add the missing tests reviewers asked for.

**Write scope**: `hub/src/aigod/timectl/arbiter.py`, `hub/src/aigod/events/poller.py`, `hub/src/aigod/events/subscriptions.py`; new tests `hub/tests/timectl/test_arbiter_followups.py`, `hub/tests/events/test_cursor_retry.py`, `hub/tests/events/test_subscriptions_followups.py`, `hub/tests/decisions/test_repair_large_chunk.py`.

**Items**
1. **h07, resolve drops the request first.** `TimeArbiter.resolve` deletes the request before `apply_time_change`; a bridge failure loses it. Fix: for an approval, apply first and delete only after success; on failure keep the request open and re-raise (o06's dashboard then shows the error and the request is still there). A rejection deletes at once, as today. Test: approval with a failing bridge keeps the request in `pending()`; a later approval with a working bridge applies it.
2. **h07, silent expiry.** `_prune_expired` drops requests older than `REQUEST_TTL_S` without an event. Fix: publish one `time_changed` per expired request with `state: "expired"` and the same request fields as the other terminal states, `caused_by` null. Prune where an `await` is possible (the async callers), so the publish can run; the sync path may collect and publish on the next async call. Test with a fake clock: one `expired` event per request, never twice.
3. **h08, a failed cursor save is not retried.** `store_chronicle_cursor` writes the value into `episode.record.state` before `episode.save()`; when the save fails, `_persist` later sees the same value and skips the save until the cursor moves. Fix: keep the last successfully saved cursor (or a dirty flag) in the poller and save whenever the in-memory cursor differs from it. Test: the first save raises `OSError`, the next poll with no new events saves.
4. **h09, stale drop count.** A `wait` that raises NOT_FOUND leaves the god's `dropped` count as it was, so the next successful wait reports old drops. Fix: reset `dropped` for that god when NOT_FOUND is raised for it. Test.
5. **h09, `read_recent` line endings.** Add tests for a file with CRLF line endings and a file without a trailing newline (the reader must return every record and keep the HANDOFF §9 JSONL rules). Change code only if a test fails.
6. **x07, the 64 KB chunk path.** Add a test where the torn tail spans more than one 64 KB chunk (a record longer than the chunk, or a chunk size patched small) and the repair keeps every complete record. Change code only if the test fails.

**Acceptance**: one test per item; existing tests pass; `make check` passes.

**Commands**: `cd hub && uv run pytest -q tests/timectl tests/events tests/decisions`; `make check`.

**Live check (human)**: none.

---

## x11-state-cleanup — Snapshots, stats reader, triggers, scenarios

| Field | Value |
|---|---|
| Phase | follow-up |
| Role · depth | implementation · 2 |
| Target | Mistral Vibe · DeepSeek V4.1 Flash (thinking max) |
| Depends on | h11, h12, r01, r05 (merged) |
| Read | CONTRACTS.md §5.4 (Snapshot), §6.2 (TriggerRule), §6.6 (Scenario), §10 (`snapshots.json`, `rules.json`); `aigod.snapshots.manager`, `aigod.snapshots.names`; `aigod.stats.reader`, `aigod.stats.snapshot`; `aigod.rules.triggers.manager`; `aigod.rules.scenarios.load`, `aigod.core.commands.scenario` |

**Objective.** Fix the state LOWs that can mislabel a save, fail on harmless input, grow without bound, or hide a scenario error.

**Write scope**: `hub/src/aigod/snapshots/manager.py`, `hub/src/aigod/snapshots/names.py`, `hub/src/aigod/stats/reader.py`, `hub/src/aigod/stats/snapshot.py`, `hub/src/aigod/rules/triggers/manager.py`, `hub/src/aigod/rules/scenarios/load.py`; new tests `hub/tests/snapshots/test_snapshot_followups.py`, `hub/tests/stats/test_reader_followups.py`, `hub/tests/rules/test_trigger_followups.py`, `hub/tests/rules/scenarios/test_scenario_list_followups.py`.

**Items**
1. **h11, id and save name disagree.** When the avoid rule shifts a save to the next slot, the snapshot id is built from the original index but the save name from index + 1, so `branch_from` can load a different save than the id says. Fix: build both from the same (shifted) index. Test: with `keep = 3` and the next slot protected, the recorded snapshot's id and `save_name` point at the same slot, and `branch_from(id)` asks the bridge for that save.
2. **h11, same-year saves.** Add a test that a `pre_destructive` save in the same year as a due periodic save counts as that year's periodic save (no second save). Change code only if it fails.
3. **h12, `count_log([])`.** An empty asset list is BAD_ARGS. Fix: return 0 without touching the database. Test.
4. **h12, deleted cache folder.** When the stats copy folder is deleted while the hub runs, the next read fails with INTERNAL. Fix: recreate the folder and copy again. Test: delete the folder between two reads; the second read works.
5. **r01, records never pruned.** Finished trigger records (fired out, cancelled, expired, failed) stay in `rules.json` forever. Fix: when saving, keep every armed trigger and at most the newest 100 finished records per god (by creation order); drop older finished ones. Test: 150 finished records for one god → 100 kept, armed ones all kept, another god untouched.
6. **r01, expired shown as armed.** A trigger past its expiry shows `armed` in `trigger_list` until the next tick. Fix: `trigger_list` reports `expired` for an armed trigger whose expiry has passed (read-time view; the tick still does the real transition). Test with a fake clock.
7. **r05, one bad file breaks the list.** `list_scenarios` raises when one `*.toml` file is invalid, so `aigod scenario list` shows nothing. Fix: skip the bad file, log a WARNING naming it, and list the rest; `aigod scenario run <bad id>` still fails with the validation error. Test.
8. **r05, objective god not checked.** An objective may name a god that is not in the scenario's `gods`. Fix: loading a scenario raises BAD_ARGS naming the objective and the god. Test.

**Acceptance**: one test per item; existing tests pass; `make check` passes.

**Commands**: `cd hub && uv run pytest -q tests/snapshots tests/stats tests/rules`; `make check`.

**Live check (human)**: none beyond the existing h11 and r05 rows.

---

## x12-studio-cleanup — Speech queue, news, interviews, director, export CLIs, naming

| Field | Value |
|---|---|
| Phase | follow-up |
| Role · depth | implementation · 2 |
| Target | Mistral Vibe · DeepSeek V4.1 Flash (thinking max) |
| Depends on | c04, p04, p06, p09, p10, p11, p12, l02 (merged) |
| Read | CONTRACTS.md §5.2 (`SpeechRequest` text ≤ 280); `aigod.studio.speech.queue`; `aigod.studio.news.service`; `aigod.studio.interviews.writer`; `aigod.director.auto`; `aigod.studio.recaps.export`; `aigod.core.commands.timeline`; `aigod.studio.shorts.render`; `aigod.lore.naming` and `aigod.tools.lore_naming` |

**Objective.** Fix the studio and export LOWs that block speech without reason, exceed a contract limit, lose a camera shot, leave stale or deleted files, or exit with the wrong code.

**Write scope**: `hub/src/aigod/studio/speech/queue.py`, `hub/src/aigod/studio/news/service.py`, `hub/src/aigod/studio/interviews/writer.py`, `hub/src/aigod/director/auto.py`, `hub/src/aigod/studio/recaps/export.py`, `hub/src/aigod/core/commands/timeline.py`, `hub/src/aigod/studio/shorts/render.py`, `hub/src/aigod/lore/naming/**`, `hub/src/aigod/tools/lore_naming.py`; new tests `hub/tests/studio/speech/test_speech_clear_refund.py`, `hub/tests/studio/news/test_news_followups.py`, `hub/tests/studio/interviews/test_interview_length.py`, `hub/tests/director/test_speech_shot_retry.py`, `hub/tests/studio/recaps/test_recap_no_audio.py`, `hub/tests/studio/timeline/test_timeline_cli_otio.py`, `hub/tests/studio/shorts/test_shorts_rerun.py`, `hub/tests/lore/naming/test_naming_scan_errors.py`.

**Items**
1. **c04, `clear()` keeps rate-limit stamps.** Clearing the queue drops lines that never played, but their gods stay rate-limited. Fix: for each dropped line, restore that god's rate-limit stamp to its value before the line was accepted. Test: a god whose queued line was cleared may speak again at once.
2. **p10, private attribute.** News reads `SpeechQueue._rate_limit_s`. Fix: add a read-only `rate_limit_s` property to `SpeechQueue` and use it in news (drop the `getattr` loop). Test that the property is used.
3. **p10, subscription on cancel.** Add a test that cancelling the news task closes its bus subscription (no subscriber left). Change code only if it fails.
4. **p11, 281 characters.** Two 140-character lines joined with a separator make 281 characters, over the 280 limit of `SpeechRequest`. Fix: keep the whole spoken text ≤ 280 including separators. Test with two maximal lines.
5. **p12, lost speech shot.** A speech shot whose camera call fails is dropped. Fix: retry it once after 1 s; then drop it with one log line. Test with a camera that fails once, and one that fails twice.
6. **p09, stale audio.** `--no-audio` leaves an old `exports/recap.wav` that no longer matches the new recap. Fix: delete it (missing is fine) when `no_audio` is set. Test.
7. **p04, wrong exit code.** `aigod timeline --format otio` without the `video` extra prints a skip line and exits 0. Fix: exit 1 with the message when `otio` was asked for explicitly; `--format all` keeps skipping with exit 0. Test both.
8. **p06, a failed re-run deletes the old short.** When re-rendering a short fails, its previous file is deleted (`render.py`, the failure path that unlinks `out_path`). Fix: render into the temp file only and leave the previous output untouched on failure. Tests: a failing ffmpeg (patched) keeps the old file; a `TimeoutExpired` and an `OSError` from the subprocess each fail that short cleanly.
9. **l02, one bad read aborts the scan.** A `meta_get` error while scanning names for the corpus aborts `suggest_names`. Fix: skip that item, log it at DEBUG, and continue; an error on the requested kingdom itself still fails as today. Test.

**Acceptance**: one test per item; existing tests pass; `make check` passes.

**Commands**: `cd hub && uv run pytest -q tests/studio tests/director tests/lore/naming`; `make check`.

**Live check (human)**: none beyond the existing rows.

---

## x13-overlay-cleanup — Overlay pages and overlay services

| Field | Value |
|---|---|
| Phase | follow-up |
| Role · depth | implementation · 2 |
| Target | Antigravity · Gemini 4 Hydrogen (medium) — overlay frontend |
| Depends on | o01, o02, o03, o04, o05, o07 (merged) |
| Read | CONTRACTS.md §11, §12 (`/api/family_tree`); `overlay/shared/ws.js`, `overlay/overlay/components/heads.js`, `titles.js`, `overlay/tree/tree.js`; `aigod.overlay` (hub, writer tasks), `aigod.overlay.ticker.service`, `aigod.tools.charts` |

**Objective.** Fix the overlay LOWs that can storm reconnects, keep a broken portrait, grow a queue without bound, blank the family tree on a failed refresh, or report a failure after a chart already showed.

**Write scope**: `overlay/shared/ws.js`, `overlay/overlay/components/heads.js`, `overlay/overlay/components/titles.js`, `overlay/tree/tree.js`, `hub/src/aigod/tools/charts.py`; tests under `hub/tests/overlay/` (new files `test_overlay_hub_detach.py`, `test_ticker_defaults.py`, `test_charts_followups.py`).

**Items**
1. **o01, backoff reset too early.** `ws.js` resets the retry delay on the first message, so a server that accepts and then drops the socket gets a reconnect every second. Fix: reset only after the socket stayed open for 10 s. `node --check` passes; describe the manual check in the report.
2. **o01, writer tasks after detach.** Add a test that detaching a page leaves no writer task running in the overlay hub. Change code only if it fails.
3. **o02, a failed portrait stays failed.** A portrait URL that failed once is never tried again for the card's life. Fix: try again when a later `god_state` brings a different URL, or after 60 s for the same URL.
4. **o03, unbounded title queue.** The per-style title queue in `titles.js` has no cap. Fix: keep at most 5 queued cards per style; drop the oldest queued one (not the one on screen) and `console.warn` once per drop.
5. **o04, failure after the chart showed.** In `tools/charts.py`, a cue log failure after the chart message was sent makes the tool fail although the chart is on screen. Fix: log the cue log failure and return the normal result. Also read the series before resolving names, so a bad `field` fails before any name lookup. Tests: a failing cue log still returns the result; a bad field makes no name lookups (count bridge calls).
6. **o05, untested defaults.** Add tests for the ticker's default 1 s interval and that `provide` starts the ticker task. Change code only if they fail.
7. **o07, failed refresh blanks the tree.** `tree.js` replaces the scene with an error on a failed periodic refresh. Fix: keep the last good tree and show a small "stale" note; clamp `?refresh` to at least 5 s (0 still means off); skip a refresh while the previous fetch is still running.

**Acceptance**: tests for items 2, 5 and 6; `node --check` on every changed `.js` file; no `innerHTML` added; existing tests pass; `make check` passes. Items 1, 3, 4 and 7 are browser behavior: describe each change and the manual check in the report (marked live).

**Commands**: `cd hub && uv run pytest -q tests/overlay tests/tools`; `node --check` on each changed `.js`; `make check`.

**Live check (human)**: in a browser or OBS: stop and restart the hub (the overlay reconnects with growing delays and does not storm); delete a portrait file and restore it (the head recovers); queue 8 era titles quickly (at most 5 wait); stop the hub while the family tree page is open with `?refresh=5` (the last tree stays with a stale note).

---

## Pre-live-test fixes (session 6, 2026-12-05)

The user picked three bugs that would get in the way of the LIVE_TESTS pass. Everything else waits until that pass is done (STATUS "Last update"). The contract text for both WPs was committed by the orchestrator before launch (CONTRACTS §3.2 `religion_adopted`, §3.4, §4.2, §10); builders do not edit `docs/plan/**`.

---

## x14-human-speech-heard — Runner gods hear the human

| Field | Value |
|---|---|
| Phase | follow-up |
| Role · depth | implementation · 1 |
| Target | Mistral Vibe · GLM 5.3 (high, low-context brief, HANDOFF §3.1) |
| Depends on | – |
| Read | CONTRACTS.md §3.4 (the `god_spoke` entry); `aigod.studio.speech.queue` (`GOD_SPOKE_IMPORTANCE`, `_publish_god_spoke`); `aigod.runner.loop` (`MIN_IMPORTANCE`, `RunnerEventFilter`); `aigod.gods.registry.HUMAN_GOD_ID` |

**Objective.** Runner gods filter events at importance 40 (`aigod.runner.loop.MIN_IMPORTANCE`). The speech queue publishes every `god_spoke` at 35, so runner gods never see what the human says (live finding, session 4). Publish the human's lines at 45.

**Write scope**: `hub/src/aigod/studio/speech/queue.py` (the constant block and `_publish_god_spoke` only), `hub/src/aigod/studio/speech/__init__.py` (export the new constant), new tests `hub/tests/studio/speech/test_speech_human_importance.py` and `hub/tests/runner/test_runner_hears_human.py`.

**Spec**
1. Add `HUMAN_SPOKE_IMPORTANCE = 45` next to `GOD_SPOKE_IMPORTANCE = 35` in `queue.py`, with a one-line comment: above the runner minimum (40), below the ticker and news minimum (50).
2. In `_publish_god_spoke`, use `HUMAN_SPOKE_IMPORTANCE` when `item.god_id == HUMAN_GOD_ID` (import it from `aigod.gods.registry`), else `GOD_SPOKE_IMPORTANCE`. Nothing else changes: same type, params, text and `caused_by`.
3. Do not change `config/importance.toml`, `aigod.runner.loop` or any other god's speech importance (gods still do not hear each other's chatter; that is a separate choice).

**Tests**
- `test_speech_human_importance.py`: a line spoken by `human` publishes `god_spoke` with importance 45; a line spoken by a god publishes 35. Use the existing speech queue test helpers (see `hub/tests/studio/speech/test_speech_queue.py`) and a recording bus.
- `test_runner_hears_human.py`: `RunnerEventFilter().matches(...)` is true for a `god_spoke` event with `caused_by="human"` and importance 45, and false for a god's `god_spoke` at 35.

**Acceptance**: both test files pass; existing speech, runner, overlay and highlights tests pass unchanged; `make check` passes.

**Commands**: `cd hub && uv run pytest -q tests/studio/speech tests/runner`; `make check`.

**Live check (human)**: with one runner god and a real model (needs O-03): speak as the human (dashboard or `aigod voice`); the god's next turn reacts to the line (its decision log or speech mentions it). The line also appears in the dashboard event feed (importance >= 40); that is expected.

---

## x15-religion-reload — Religion state across restarts and loads; no double regen after a rewind

| Field | Value |
|---|---|
| Phase | follow-up |
| Role · depth | implementation · 3 |
| Target | Codex · gpt-6.2-sol (high) — money path (regen and religion grants) |
| Depends on | – (r08 and h06 are merged) |
| Read | HANDOFF.md §9 money-safety checklist (reference `hub/src/aigod/rules/bets/manager.py`); `docs/plan/tasks/E8-pantheon-depth.md` r08 section, including its "Decisions" block (bonus timing, locking, adopt charge); CONTRACTS.md §3.2 (`religion_adopted`), §4.2 (ManaEntry, regen rule), §7 (`ManaLedger`), §9.2 (`patron_religion`), §9.3 (`[religion]`), §10 (`religion.json`); `aigod.mana.ledger` (`observe_year`, `forget_year`, `year`), `aigod.mana.regen`, `aigod.religion.manager`, `aigod.religion.service`, `aigod.rules.state` (atomic write and `.corrupt` pattern to copy) |

**Objective.** Fix three r08/h06 defects found in session 5 so the r08 and o09 live checks are not confused by them:
- a hub restart forgets each god's fixed religion, adoption cooldown and last bonus;
- a world load or a menu trip republishes `religion_adopted` for every god although nothing changed;
- when the in-game year goes back and then forward again (4 → 3 → 4), regen and the religion bonus are paid twice for year 4.

**Write scope**: `hub/src/aigod/mana/ledger.py` (`observe_year`, `forget_year`, the `__init__` line that adds the new field, and their docstrings only), `hub/src/aigod/mana/regen.py` (module docstring only, if its wording changes), `hub/src/aigod/religion/**`, new tests `hub/tests/mana/test_regen_rewind.py`, `hub/tests/religion/test_religion_persistence.py`, `hub/tests/religion/test_religion_reload_events.py`; the smallest edits to existing tests in `hub/tests/mana/` and `hub/tests/religion/` whose pinned behavior an item changes (list each in the report). Not in scope: `docs/plan/**`, `config/**`, contracts modules, the overlay, prayers.

**Items**
1. **Regen high-water mark (`ManaLedger`).** Add `self._paid_through: int | None = None` (the highest year that was the baseline or was paid since the last baseline). `observe_year(year)`:
   - `_year is None` (baseline): set `_year` and `_paid_through` to `year`, call the hook with `(year, 0)`, return 0. (Unchanged behavior.)
   - `year == _year`: return 0; no hook call. (Unchanged.)
   - otherwise: set `_year = year`; `years = max(0, year - _paid_through)`; when `years > 0`, pay regen exactly as today for `years` and set `_paid_through = year`. Then call the hook with `(year, years)` and return `years`. So the hook now also runs, with `years = 0`, when the year goes back and on each replayed year at or below `_paid_through`.
   - `forget_year()` clears `_year` and `_paid_through` (a no-world poll starts a new baseline; unchanged meaning). Update the docstrings; `year()` still returns `_year`.
   - Keep the lock order (`_regen_lock`, then `_lock` for the payment only; the hook runs outside `_lock`, as today).
   - Tests (`test_regen_rewind.py`): 4 → 3 → 4 pays nothing after the first 4; 4 → 3 → 4 → 5 pays 1 year at 5; 4 → 2 → 6 pays 2 years at 6; 4 → 7 pays 3 (guard); `forget_year()` then 3 → 4 pays 1 (new baseline); the hook receives `(3, 0)` on the rewind and `(4, 0)` on the replayed 4; `mana.jsonl` has no second `regen` line for year 4.
2. **Religion bonus follows the ledger.** `ReligionManager.observe_year(year, years_paid)` pays the bonus only when `years_paid >= 1` (as today). With item 1 that means no second bonus after a rewind. Test (in `test_regen_rewind.py` or `test_religion_reload_events.py`): ledger plus manager with the fake bridge, 4 → 3 → 4 gives exactly one `religion` grant for year 4; then 5 gives the next one.
3. **No duplicate `religion_adopted` on a load (CONTRACTS §3.2).** In the `years_paid == 0` branch, keep clearing `_kingdoms` and `_resolved` and pruning `_adopted_year` entries later than `year`, but **do not clear `_published`**. A god's event is published only when the resolved id differs from the last published id (or nothing was published yet in this episode). Tests (`test_religion_reload_events.py`): baseline at year 10 publishes one event per god; `forget_year()` and a new baseline at year 10 with the same religions publishes nothing; the same after a rewind (10 → 8); when the loaded world gives the patron kingdom another religion, exactly one event with `via: auto` and the right `previous_religion_id`.
4. **Persist religion state (`episodes/<id>/religion.json`, CONTRACTS §10).** Shape: `{version: 1, gods: {<god_id>: {override?: int, adopted_year?: int, published?: {religion_id: int|null}, last_bonus: int, last_bonus_year?: int}}}` (a key is absent when the manager has no value; `published` is absent until the god's first event in this episode).
   - Put the file code in a new module `aigod/religion/store.py`: `load(episode_path) -> dict` and an async `save(episode_path, data)` that writes off the event loop (`asyncio.to_thread`) with a temp file and `os.replace` plus the Windows retry, copying the pattern of `aigod.rules.state` (do not import its private helpers). A missing or empty file is an empty state. An unreadable or invalid file is renamed to `religion.json.corrupt`, logged once as a warning, and the state starts empty.
   - `religion.service.provide` passes the episode path (when the container has an `episode`) to the manager, and the manager restores `_overrides`, `_adopted_year`, `_published` and `_bonuses` at construction. Entries for god ids that are not in the registry, or not `role = "god"`, are ignored with one INFO line. `_resolved` and `_paid_changes` are not stored.
   - Save after each change to the stored fields: after `adopt` applied its change (after commit), after a successful publish, after awards, and after the rewind pruning. Saves are serialized (one at a time, in call order). A failed save logs a warning and never raises into `adopt` or the tick: the charge stays committed, and the next change saves the full state again.
   - Tests (`test_religion_persistence.py`, using a temp episode folder): manager A adopts religion 7 at year 10 (charge 20) and publishes; manager B built on the same folder reports `mode: fixed` and `next_adopt_year: 20` in `religion_status`; `adopt` at year 12 is `RATE_LIMITED` with no mana spent; B's first tick with religion 7 still alive publishes nothing; `last_bonus` and `last_bonus_year` survive; a corrupt file is renamed and B starts empty; a save that raises `OSError` during `adopt` logs, keeps the charge and returns the status.
5. **Money safety.** Item 1 is a money path: follow the HANDOFF §9 checklist. No condition may pay by time alone; one bonus per paid tick; grants stay shielded as today.

**Acceptance**: one test per item as named above; existing mana and religion tests pass (or are minimally updated and listed); `uv run pytest -q tests/mana tests/religion tests/rules` passes; `make check` passes.

**Commands**: `cd hub && uv run pytest -q tests/mana tests/religion tests/rules`; `make check`.

**Live check (human)**: added to the r08 row in LIVE_TESTS: stop and restart the hub with `aigod serve --episode <folder>` after an `adopt_religion`: `religion_status` keeps `mode: fixed` and `next_adopt_year`; no new `religion_adopted` appears. Go to the main menu and load the same world: no new `religion_adopted`. Load an older save (year goes back) and let it pass the old year: `mana.jsonl` has no second `regen` or `religion` line for the replayed years.

## x16-overlay-fit — Overlay stage fits and centers on large windows

| Field | Value |
|---|---|
| Depth | 2 |
| Target | Codex gpt-6.2-sol (high; user pick 2026-12-06) |
| Depends on | o01, o02 |
| Write scope | `overlay/overlay/overlay.css`, `overlay/overlay/main.js` (updateStageScale only), `hub/tests/overlay/**` |

Live finding (session 7): on a window larger than 1920x1080 the up-scaled stage is clipped at 1080 CSS px because html and body both have `overflow: hidden` (body clips its own box). Fix: the whole stage is visible at any size (uniform contain scale), centered with even letterbox, transparent, no scrollbars; exactly scale(1) at 0,0 at 1920x1080 so OBS output does not change. Acceptance: headless screenshots at 1920x1080, 2560x1440, 3840x2160, 3440x1440, 1280x800; make check.

## x17-camera-zoom-scale — Auto camera starts wider, tunable

| Field | Value |
|---|---|
| Depth | 2 |
| Target | Codex gpt-6.2-sol (high; user pick 2026-12-06) |
| Depends on | p12 |
| Write scope | `hub/src/aigod/director/**`, `hub/src/aigod/contracts/config.py` (HubConfig: new optional `director` section), `hub/schemas/**` (regenerated), `config/hub.toml` (add the commented section), `hub/tests/director/**`, `hub/tests/contracts/**` |

User request (session 7): the auto camera's shots are too close. CONTRACTS 9.1 `[director] zoom_scale` (default 1.25 when absent; finite, 0.5..3.0). Every event shot (EVENT_ZOOMS, PREFIX_ZOOMS, DEFAULT_ZOOM) and the speech shot (SPEECH_ZOOM) is multiplied by zoom_scale and capped at WIDE_ZOOM; the whole-map shot stays WIDE_ZOOM. The base table in shots.py stays as written (the scale is applied when a shot is built). Tests: default 1.25 gives speech 20, king_killed 25, default 35, kingdom_destroyed 60 (capped); zoom_scale 1.0 gives today's numbers; out-of-range or non-finite values are a config error; a hub.toml without the section loads. Acceptance: make check (schemas regenerated, no drift).

## Session 7 follow-ups (2026-12-06, Linux PC live pass) — drafts, `needs-refine`

The orchestrator expands each section before launch (HANDOFF §6) and commits any contract text first. User direction: build these on the Windows PC with the full model fleet, then bring them back to the Linux PC for live checks.

### x18-cli-token-usage — Record god token usage for subscription harness turns (user request)

| Field | Value |
|---|---|
| Role · depth | implementation · 3 |
| Target | Mistral Vibe · DeepSeek V4.1 Flash (thinking max, mode auto-approve; HANDOFF §2 Cursor rule) |
| Depends on | h17, o06 (both merged) |
| State | refined 2026-12-06 (session 8, Windows); contract text committed first (CONTRACTS §10 `harness_usage.jsonl`, §12 `ApiCost`) |
| Read | CONTRACTS.md §9.5 (h17 harness tables), §10 (`runner_usage.jsonl`, `harness_usage.jsonl`), §12 (`GET /api/costs`); DECISIONS D-18; `aigod.runner.harness` (`CliGodLoop.wake`, `run_harness`, `HarnessResult`), `aigod.runner.budget` (read only: it must not change), `aigod.runner.service` (`_add_cli_loops`), `aigod.api.routes` (`_get_costs`, `_god_budget`), `aigod.decisions.log.DecisionLog.costs`, `aigod.contracts.api.ApiCost`, `overlay/dashboard/{index.html,dashboard.js,dashboard.css}` (`renderCosts`), `hub/tests/runner/test_runner_harness.py` and `harness_fake_cli.py` (fake CLI pattern), `hub/tests/api/test_dashboard_api.py` |

**Write scope**: `hub/src/aigod/runner/harness.py` (`CliGodLoop.__init__` and `wake` only: capture stdout and write one usage row), new `hub/src/aigod/runner/harness_usage.py`, `hub/src/aigod/runner/service.py` (`_add_cli_loops` only: build the usage log for the episode), `hub/src/aigod/contracts/api.py` (`ApiCost` only), `hub/schemas/**` (regenerated), `hub/tests/fixtures/contracts/**` (ApiCost and ApiCosts fixtures), `hub/src/aigod/api/routes.py` (`_get_costs` and new private helpers only), `overlay/dashboard/index.html` (cost table header only), `overlay/dashboard/dashboard.js` (`renderCosts` and the costs header text only), `overlay/dashboard/dashboard.css` (new rules only), new tests `hub/tests/runner/test_harness_usage.py`, `hub/tests/runner/test_harness_usage_wake.py`, `hub/tests/api/test_dashboard_costs_x18.py`; `hub/tests/runner/harness_fake_cli.py` (add an option to print a usage result); the smallest edits to existing tests in `hub/tests/api/`, `hub/tests/contracts/`, `hub/tests/runner/` and `hub/tests/overlay/` whose pinned behavior an item changes (list each in the report). Not in scope: `aigod.runner.budget`, `runner_usage.jsonl`, `aigod.audience.voice` (the a04 planner), `docs/plan/**`, `config/**`.

**Items**
1. **Parser (`harness_usage.py`).** `parse_claude_result(stdout: bytes) -> HarnessUsage | None`, a pure function. Accept (a) one JSON object with `"type": "result"`, (b) a JSON array whose last item with `"type": "result"` is used, (c) otherwise the last line of stdout (split on `b"\n"`, never `splitlines`) that parses as such an object. Ignore stdout over 8 MiB. From the result read `usage` {`input_tokens`, `output_tokens`, `cache_read_input_tokens`, `cache_creation_input_tokens`}, `modelUsage` {name: {`inputTokens`, `outputTokens`, `cacheReadInputTokens`, `cacheCreationInputTokens`, `costUSD`}}, `num_turns`, `total_cost_usd`. Totals: the sum over `modelUsage` when it is a non-empty object (it covers every model the CLI used), else `usage`. Missing token keys count 0. A token value that is not a non-negative int (bool, float, negative, string) makes the whole result unparseable (`None`). `total_cost_usd` / `costUSD`: a finite number >= 0 becomes a `Decimal` via `str()`; anything else is left out (the tokens still count). `is_error: true` does not matter (the exit code decides the outcome). The result text and every other field are ignored and never logged.
2. **Usage log.** In `harness_usage.py`: a `HarnessUsageRecord` model (pydantic, `ContractModel` base, not added to the contract modules) with the CONTRACTS §10 shape; `HarnessUsageLog(path)` with `append(record)` (sync append with flush; a failed write logs one warning per failure and never raises into the loop) and `read_harness_usage(path) -> list[HarnessUsageRecord]` (split on `"\n"`; skip an invalid middle line with one warning; ignore a torn final line; a missing file is `[]`). `summarize(records) -> dict[god_id, totals]` with tokens, cache, wakes, unreported wakes and notional sum (`None` when no record has one).
3. **Wake records a row (`harness.py`).** `CliGodLoop` takes an optional `usage_log: HarnessUsageLog | None = None`; `_add_cli_loops` passes one for `episode.path / "harness_usage.jsonl"`. In `wake`, call `run_harness(..., capture_stdout=True)`. After the process exits (inside the existing flow, after the `finally` blocks), when `usage_log` is set, append one row: `outcome` = `stopped` (action cap), `timeout`, `error` (non-zero exit) or `ok`; parse stdout only for `ok` and `error` (a killed process has no result): `reported` = parser returned a value. `wall_time` = now (UTC). Never log stdout or stderr. Do not touch `Budget`: still exactly one `usd_delta: "0"` row per wake in `runner_usage.jsonl`, written before the process starts, as today. A wake that raises before the process starts writes no harness row.
4. **`ApiCost` (contracts).** Add `billing: Literal["api","subscription","external","none"] = "api"`, `tokens_cache_read: int = Field(0, ge=0)`, `tokens_cache_write: int = Field(0, ge=0)`, `wakes: int | None = Field(None, ge=0)`, `wakes_unreported: int = Field(0, ge=0)`, `notional_usd: float | None = Field(None, ge=0, allow_inf_nan=False)`. Regenerate `hub/schemas/**` (judge drift with `git diff --ignore-cr-at-eol`). Update the ApiCost and ApiCosts valid fixtures to show the new fields; an old body without them still validates (test).
5. **`GET /api/costs` (`routes.py`).** Build rows exactly as CONTRACTS §12 says: billing from the registry config, the decision-log sums plus the harness sums for `cli_mcp` gods, `wakes`/`wakes_unreported`/`notional_usd` for `cli_mcp` only, `usd` from the decision log only, row order as written there. Read `harness_usage.jsonl` from the container's episode folder per request (it is small); no episode or no file = no harness sums. `budget_usd` unchanged.
6. **Dashboard cost panel.** Columns: God · Billing · Tokens in · Tokens out · Cache (read / write) · Wakes · USD · Budget. Billing shows a small badge: `API`, `subscription`, `external`, or `—`. USD: `api` as today; `subscription` shows `$0.0000` billed with a muted second line `~$0.1234 notional · not billed` when `notional_usd` is set; `external` shows `—` with a `title` "usage is not visible to the hub". Wakes: `n`, plus ` (k without usage)` when `wakes_unreported > 0`; `—` when `wakes` is null. The header total stays billed USD; when any row has `notional_usd`, add a muted ` · ~$x notional` after it. The total row sums tokens and cache over every row and billed USD only. The empty note spans all columns. Use `textContent` only (no `innerHTML`). Old hub bodies without the new fields render as today (billing `api`, cache 0, wakes `—`).
7. **Money safety.** Notional USD never reaches `Budget`, `ApiCost.usd`, the runner's caps or any mana path. A test proves that a wake whose result reports `total_cost_usd: 5` leaves the god's runner spend at 0 and `runner_usage.jsonl` with only the one zero row.

**Tests**
- `test_harness_usage.py` (item 1, 2): a realistic Claude result object (fixture JSON inline) gives the modelUsage sums and notional; the `usage`-only fallback; the array form; a result line after other stdout lines; malformed JSON, a bool token, a negative token and a float token give `None`; NaN or negative `total_cost_usd` drops notional only; over 8 MiB gives `None`; reader skips an invalid middle line with one warning and ignores a torn final line; `summarize` sums two gods.
- `test_harness_usage_wake.py` (item 3, 7): with the fake CLI printing a usage result, a wake appends one row `outcome: ok, reported: true` with the tokens; a CLI that prints nothing gives `reported: false`; a non-zero exit gives `outcome: error` (tokens kept when printed); a timeout gives `outcome: timeout, reported: false`; the action cap gives `outcome: stopped`; the result text (a marker string) never appears in `caplog`; `runner_usage.jsonl` still holds exactly one zero row per wake and `Budget` spend stays 0 with `total_cost_usd: 5`; a failing usage write logs and the loop continues.
- `test_dashboard_costs_x18.py` (item 4, 5): an episode with decisions for an API god, harness rows for a `cli_mcp` god (one unreported) and an `mcp_external` god in the registry: billing values, token sums, wakes 2 / unreported 1, notional sum, `usd` excludes notional, external row present with zeros, row order; no harness file gives today's numbers plus the derived billing; an old ApiCost body validates.
- Dashboard (item 6): a check in `hub/tests/overlay/` or `hub/tests/api/` in the style of the existing dashboard static checks (no `innerHTML` in `renderCosts`, the new header cells exist, `node --check overlay/dashboard/dashboard.js` passes when node is available).

**Acceptance**: every test above passes; existing runner, api, contracts and overlay tests pass (or are minimally updated and listed); schemas regenerated with no other drift; `make check` passes. Screenshots of the cost panel (light and dark when the dashboard has both) with three rows (API, subscription with notional and one unreported wake, external) and with the old body shape: render `overlay/dashboard/index.html` headless (Edge or Chromium already on the machine; do not install anything) with a stubbed `fetch`, or describe why that was not possible.

**Commands**: `cd hub && uv run pytest -q tests/runner tests/api tests/contracts tests/overlay`; `node --check overlay/dashboard/dashboard.js` (if node is present); `make check`.

**Live check (human)**: LIVE_TESTS x18 row: with ignis on `cli_mcp` (Claude Haiku), after two wakes the dashboard shows ignis `subscription`, tokens in/out/cache and wakes 2, a notional value marked not billed, billed USD $0; mira shows `external`. Compare one `harness_usage.jsonl` row with the CLI's own JSON for that wake (modelUsage sum vs `usage`; note which is larger). A wake stopped by the action cap shows as "without usage".

**Fix round 1 decisions (orchestrator, after Sonnet and Opus reviews, 2026-12-06):**
- Scope widened to `run_harness` in `harness.py` (bounded stdout read). With `capture_stdout=True`, `proc.communicate` waits for EOF on the pipe, so a child that inherits stdout turns a clean exit into a timeout (proved by the Opus review) and leaks executor threads; it also buffers all stdout before the 8 MiB check. New rule: read stdout in a dedicated daemon thread in 64 KiB chunks, keep at most 8 MiB + 1 byte and keep draining (discard) past it; wait on the process, not the pipe; after the process exits, join the reader for at most 2 s and return what was read; overflow returns `b""`. Timeout and stop behavior unchanged. `kill_tree` for orphaned grandchildren (Job Object / killpg) is a follow-up, not this round.
- CONTRACTS §12 as clarified in 356c7e6: harness sums, `wakes` and `notional_usd` for every god with rows (also a disabled or killed god or an unknown id); `wakes` and `notional_usd` null without rows; `budget_usd` null for `subscription` and `external`.
- Parser bounds: `total_cost_usd` / `costUSD` above 1e6 are dropped like non-finite values; token values above 2**53 make the result unparseable; `-0` cost becomes 0.
- Usage log: before each append, if the file does not end in a newline, write one first (copy `Budget._save`), so a torn tail never merges with the next row. The reader warns at most once per (path, line number) per process, not on every dashboard poll.
- `wakes` stays the harness row count (wakes cancelled at shutdown or crashing before the process started write no row); the LIVE_TESTS row notes that action-cap wakes show as "without usage" by design.

Draft (session 7): a `cli_mcp` wake writes `runner_usage.jsonl` `{god_id, model, usd_delta: "0"}` only. `GET /api/costs` and the dashboard cost panel read tokens from `decisions.jsonl` (API-mode gods), so subscription gods show no usage. The `claude -p --output-format json` result already carries `usage` (input_tokens, cache_creation_input_tokens, cache_read_input_tokens, output_tokens), `total_cost_usd` (a notional price, not billed on a subscription), `num_turns` and `modelUsage` (per model). Want: per wake, parse that result and record tokens (and the notional USD, labelled as not billed); the dashboard shows per god tokens in/out/cache and wakes, also for subscription gods, with a "subscription (not billed)" marker. Decide in refine: where it is stored (extra optional fields on the runner_usage line vs a new `harness_usage.jsonl`), the `ApiCost` additions (CONTRACTS §12; e.g. `tokens_cache_read`, `notional_usd`, `billing: api|subscription`, `wakes`), and what other harnesses report (codex/kiro/vibe/opencode: unknown, record nothing). Keep money safety untouched: notional USD never counts toward any budget. `mcp_external` gods: the hub cannot see their usage; show "external".

### x19-god-thoughts — Show what the gods think

| Field | Value |
|---|---|
| Role · depth | implementation · 3 |
| Target | Antigravity · Gemini 4 Hydrogen (high; tier D overlay, plus a small hub service) |
| Depends on | o08, h05 (intent), g12 (all merged) |
| State | refined 2026-12-06 (session 8). User picked both variants (a) and (b). Contract text committed first: CONTRACTS §11 `god_state` `thought`, §9.1 `[thoughts]` |
| Read | CONTRACTS.md §2.11 (`aigod_marker_show`), §4.1 (ActionRecord `intent`), §9.1 (`[thoughts]`, and how `[director]` is defined as an optional section), §11 (`god_state`, the new `thought` field); tasks/E8-pantheon-depth.md o08 section (card layout and its screenshot rules) and tasks/E6-overlay.md o02 section ("play it muted"; do not change audio); `aigod.overlay.state` (`build_god_state`, `_one_god`, `_recent_actions`), `aigod.overlay.bridge` (`god_state_loop`, 2 s), `aigod.overlay.fakehub`, `overlay/overlay/components/heads.{js,css}`, `aigod.mcp_server.pipeline` (a successful call writes its ActionRecord before it publishes `god_action`; `god_action` params carry no intent, and must not: rival gods can subscribe to events), `aigod.decisions.log.DecisionLog.query`, `aigod.studio.speech.queue._maybe_show_bubble` (bubble call pattern, `UNKNOWN_COMMAND` handling, speaker color), `aigod.contracts.config` (`DirectorConfig`, `HubConfig`), `aigod.tools._registry` (`INTENT_DESCRIPTION`), `aigod.tools.meta.help_tool` |

**Write scope**: `hub/src/aigod/contracts/overlay.py` (a `_Thought` model and `OverlayGod.thought` only), `hub/src/aigod/contracts/config.py` (a `ThoughtsConfig` model and `HubConfig.thoughts` only), `hub/schemas/**` (regenerated), `hub/tests/fixtures/contracts/**` (ThoughtsConfig fixture; OverlayGod/GodStateMessage fixtures may show a thought), `hub/src/aigod/overlay/state.py` (a `_thought` helper and its use in `_one_god`/`build_god_state`), `hub/src/aigod/overlay/bridge.py` (pass the `[thoughts] overlay` flag only), `hub/src/aigod/overlay/fakehub.py` (a sample thought so `aigod dev fake-hub` shows one), `hub/tests/fixtures/overlay/**`, new package `hub/src/aigod/studio/thoughts/**`, `hub/src/aigod/tools/_registry.py` (the `INTENT_DESCRIPTION` string only), `hub/src/aigod/tools/meta.py` (the help text only), `overlay/overlay/components/heads.js`, `overlay/overlay/components/heads.css` (and a small pure helper beside them), `overlay/shared/ws.js` (fix round 1: a local `{type: "connected"}` message on every socket open, so the card can reset its seen-thought state after a reconnect), `config/hub.toml` (a commented `[thoughts]` section only), new tests `hub/tests/overlay/test_god_state_thought.py`, `hub/tests/studio/thoughts/**`, `hub/tests/tools/test_intent_description.py`; the smallest edits to existing tests in `hub/tests/{overlay,contracts,tools,mcp_server}/` whose pinned behavior an item changes (list each). Not in scope: `aigod.mcp_server.pipeline`, the event contract, `aigod.studio.speech`, the dashboard, any C#.

**Items**
1. **Config.** `ThoughtsConfig` (`overlay: bool = True`, `bubbles: bool = True`, `bubble_duration_s: float = 6.0` finite 0.5..60, `min_interval_s: float = 8.0` finite >= 0; strict types; extra keys forbidden), `HubConfig.thoughts` optional with `default_factory`, exactly like x17's `DirectorConfig`. Regenerate schemas (judge drift with `git diff --ignore-cr-at-eol`). Commented `[thoughts]` block in `config/hub.toml`.
2. **`god_state` thought (variant a, hub).** `_Thought = {seq: int >= 1, tool: str (min 1), text: str (1..300), year: int | None}`; `OverlayGod.thought: _Thought | None = None`. In `state.py`, `_thought(decision_log, god_id)` reads `query(god_id=god_id, limit=20)` and returns the newest record (highest seq) with `ok` true and a non-empty, non-blank `intent` (trimmed); `None` when none, on any lookup error (rate-limited warning like `_recent_actions`), or when `[thoughts] overlay = false`. Roles narrator and director get it too when they have intents (they rarely act); the human identity is not a card.
3. **God card thought line (variant a, page).** On each god card (heads.js), show the thought as a small thought bubble or line attached to the card (design it to match o08/o09; never cover the portrait, mana bar or name). Show a thought only when its `seq` is new for that god: the first `god_state` after a (re)connect marks every current thought as seen without showing it; afterwards a new `seq` shows for 30 s, then fades out. Text clamps to 2 lines with an ellipsis (`-webkit-line-clamp` with a plain fallback), set with `textContent` only. Respect the overlay's reduced-motion handling if it has one. No audio changes (o02: muted).
4. **In-game thought bubble (variant b, hub).** New service `aigod.studio.thoughts` (drop-in `provide(container, config)` like the other studio services) that starts only when `[thoughts] bubbles = true` and the container has `event_bus`, `decision_log` and `bridge_port`. It subscribes to `god_action` events whose `caused_by` is an enabled `role = "god"` identity. For each event: look up `decision_log.query(god_id=..., limit=5)` and take the newest record with `seq` greater than the last one handled for that god, `ok` true, `tool == event.params["tool"]` and a non-blank `intent`; no such record, or `event.x`/`event.y` null (tools without a tile), means no bubble. Skip (do not queue) when the god's previous bubble was less than `min_interval_s` ago. Call `aigod_marker_show {kind: "bubble", x, y, text, color_hex, duration_s: bubble_duration_s, god_id}` with `text` = the intent trimmed to 120 characters (cut ends with `…`) and the god's speaker color (the same source the speech queue uses for that god). `UNKNOWN_COMMAND` disables bubbles for the session with one INFO line; other `HubError`s log a rate-limited warning; nothing raises into the bus. The subscription is closed at shutdown.
5. **Ask every god for an intent.** `INTENT_DESCRIPTION` becomes: "Your reason for this action in one or two short sentences. Always give it: viewers see it as your thought, and it is recorded in the decision log." The `help` text says acting tools should always pass `intent`. External (`mcp_external`) and harness gods see both through the tool schemas.
6. **Fake hub.** `synthesize_god_state` gives one god a sample thought (with a seq) so the page can be checked with `aigod dev fake-hub`.

**Tests**
- `test_god_state_thought.py`: newest ok record with an intent wins over a newer record without one and over a failed one; blank intent ignored; none in the last 20 gives null; `[thoughts] overlay = false` gives null; a lookup error gives null and one warning; the message validates against the contract.
- `hub/tests/studio/thoughts/`: with the fake bridge and a recording marker handler: an ok acting call with an intent and a tile shows one bubble with the right args (text cut at 120 with `…`, color, duration, god_id); no intent, a failed call, a tile-less tool, a human or narrator caller, and a second action inside `min_interval_s` show nothing; the same decision is never shown twice; `UNKNOWN_COMMAND` disables after one call; another HubError is logged and the next action still works; `bubbles = false` starts nothing.
- Config tests (in `hub/tests/contracts/`): defaults when the section is absent; bounds and non-finite values rejected; unknown key rejected.
- `test_intent_description.py`: an acting tool's input schema carries the new description; `help` mentions intent.
- Page: `node --check` on heads.js; a static check that heads.js uses no `innerHTML` for the thought.

**Acceptance**: every test above passes; existing overlay, contracts, tools, mcp_server and studio tests pass (or minimally updated and listed); schemas regenerated with no other drift; `make check` passes. Screenshots (o08 rule): `aigod dev fake-hub` or a stubbed page at 1920x1080 with 4 gods, full rows and a long (300-char) thought on one card and short ones on two others, light and dark backgrounds behind the transparent overlay; plus one shot just after a reload showing no stale thought. Save outside the repo and list the paths.

**Commands**: `cd hub && uv run pytest -q tests/overlay tests/studio tests/contracts tests/tools tests/mcp_server`; `node --check overlay/overlay/components/heads.js`; `make check`.

**Live check (human)**: LIVE_TESTS x19 row: with ignis on `cli_mcp`, an acting call with an intent shows the thought on ignis's card for about 30 s and a bubble at the target tile in the game; a reload of the overlay shows no old thought; `bubbles = false` in hub.toml (restart) stops the in-game bubble only; mira (external) passes intents after the description change.

**Fix round 2 decisions (orchestrator, after the Sonnet review, 2026-12-06):** item 4's lookup changes. The pipeline reserves an ActionRecord's `seq` when a call starts and writes the record when it ends, so "the newest record with seq greater than the last handled" drops a slower earlier call, can show B's intent at A's tile when records pile up, and after a hub restart can match an old record. New rule: at service start, remember the decision log's highest `seq` (records at or below it are never shown). For each `god_action` event, take the OLDEST record of that god with seq above the start mark, not yet handled, `ok`, `tool == event.params["tool"]` and `args == event.params["args"]` (the pipeline builds both from the same dict; neither holds the intent); mark it handled (a bounded set, for example the last 256 seqs per god); show a bubble only when its intent is non-blank. The god_state `thought` (item 2) keeps "newest seq with an intent". Page: keep a god's seen seq when it drops out of the dock (do not delete entries for absent gods), so a god that comes back does not re-show an old thought. Fake hub: the sample thought must actually show (send a later god_state with a new seq after the first one).

Draft (session 7): every acting tool takes an optional `intent` (CONTRACTS §4.1); runner gods fill it ("Lone Grifeth empire is too calm; drop one dragon beside King Cevador…"), but nothing shows it. Variants: (a) overlay: the latest intent as a short thought line or bubble on the god's card (o08 already receives the last actions); (b) in game: a short thought bubble at the action's tile through the existing g12 `aigod_marker_show` bubble (hub-side only, no C#). Also: tell external gods (mcp_external prompts) to always pass `intent`.

### x20-ingame-god-faith-ui — God and faith in WorldBox's own windows (C#)

| Field | Value |
|---|---|
| Role · depth | implementation · 4 |
| Target | Codex · gpt-6.2-sol (high; tier A C#) |
| Depends on | f04, g12, g15, r08 (all merged) |
| State | refined 2026-12-06 (session 8). Research unit (Codex sol, read-only) found the patch points; user picked "base rows only" (no tooltips, no city row, no in-game panel). Contract text committed first: CONTRACTS §2.15; GAME_API §11 "Native window stats rows" |
| Read | AGENTS.md drop-in rule; CONTRACTS.md §2 intro (error codes), §2.11 (g12, for the Commands/Game split), §2.15 (this command and the hub service), §3.2 `world_loaded`; GAME_API.md §1 (main thread, `RequiresMainThread`, no await), §9 religion notes, §11 "Native window stats rows"; tasks/E8-pantheon-depth.md g15 and r08 sections; existing patterns: `mods/AiGodBridge/src/Game/Chronicle/ChronicleStartup.cs` and `src/Game/CameraWork/CameraStartup.cs` (IAiGodStartup + Harmony install, startup warning when a target is missing), `src/Commands/Markers/MarkerShowCommand.cs` and `src/Core/Markers/` (Core vs Game split, validation in Core), the namespace canary test in `mods/AiGodBridge/tests/AiGodBridge.Tests`; hub: `aigod.studio.speech.queue._maybe_show_bubble` (UNKNOWN_COMMAND pattern), `aigod.gods.service` (patron resolution), `aigod.religion.manager` / `aigod.religion.service` (the current patron religion per god, as `religion_status` reports it), `aigod.overlay.state._name` and `_read_sheet` (display-name rule), `hub/tests/fakes/handlers/aigod_markers.py` (fake handler pattern) |

**Write scope**: new `mods/AiGodBridge/src/Core/FaithLabels/**`, new `mods/AiGodBridge/src/Game/FaithLabels/**`, new `mods/AiGodBridge/src/Commands/FaithLabels/**`, new `mods/AiGodBridge/tests/AiGodBridge.Tests/FaithLabels/**`, the namespace-canary list in the existing canary test (only if the new namespaces need an entry); `hub/src/aigod/contracts/bridge.py` (`FaithLabelsSetArgs` and `FaithLabelsSetResult` only), `hub/schemas/**` (regenerated), `hub/tests/fixtures/contracts/**` (fixtures for the two models), new `hub/tests/fakes/handlers/aigod_faith_labels.py`, new package `hub/src/aigod/faith_labels/**`, new tests `hub/tests/faith_labels/**`, new `hub/livecheck/checks/x20_faith_labels.py`. Not in scope: `Plugin.cs`, the plugin core (f04), other command folders, `aigod.religion`, `aigod.gods`, the overlay, `docs/plan/**`, `config/**`, `*.csproj`.

**Items**
1. **Core store (C#, `src/Core/FaithLabels/`, no UnityEngine).** `FaithLabelStore` with `Dictionary<long, string>` for kingdoms and religions; `Validate(...)` and `Replace(...)` implement CONTRACTS §2.15 exactly: decimal int64 keys > 0 as strings, values trimmed 1..96 UTF-16 code units, no control characters, no `<`/`>`, at most 256 per map, whole call validated before any change (a bad call leaves the old labels), `Clear()`, `TryGetKingdom(long, out string)`, `TryGetReligion(long, out string)`, a change counter. Thread-safe for one writer on the main thread and readers on the main thread (no locks needed if all access is on the main thread; document it).
2. **Command (`src/Commands/FaithLabels/`).** `aigod_faith_labels_set` with `[AiGodCommand]`, `RequiresMainThread = true`, synchronous body returning `Task.FromResult`, args schema per §2.15 (`kingdoms` and `religions` objects, default `{}`), `BAD_ARGS` with a clear message on any validation failure, result `{kingdoms, religions}` (stored counts). After a successful replace it asks the Game side to refresh an open window (item 4).
3. **Window rows (`src/Game/FaithLabels/`).** An `IAiGodStartup` that installs Harmony postfixes on `KingdomWindow.showStatsRows()` and `ReligionWindow.showStatsRows()` and a prefix on `MapBox.clearWorld()`. The postfix reads `__instance.getMetaObject()`, guards null, dead (`isRekt()`) and no-world states, looks the id up in the store and, when found, calls `showStatRow("Patron god" | "Worshipped by", label, ...)` with `pLocalize: false` (GAME_API §11; keep the vanilla `"deity"` row). The clear-world prefix clears the store. If a patch target is missing (another game version), log one warning naming it and skip that patch; the game windows must keep working. Any exception inside a patch is caught and logged once per kind (never break the game window). Use `global::` for game types, as the canary requires.
4. **Refresh.** After a replace, if `ScrollWindow.getCurrentWindow()` is the kingdom or religion window and its `stats_rows_container.isActiveAndEnabled`, call `StatsWindow.updateStatsRows()` once; never call `showStatsRows()` directly. Only when the shown object's label changed (compare before/after for that id).
5. **C# tests (`tests/.../FaithLabels/`, Core only).** Validation (every rule above, including 96/97 code units, a surrogate pair counted as 2, 256/257 entries, key `"0"`, `"-1"`, `"abc"`, `"9223372036854775808"`), replace semantics (old entries gone), a failed call keeps the old store, clear, change counter.
6. **Hub contracts.** `FaithLabelsSetArgs` (`kingdoms: dict[str, str] = {}`, `religions: dict[str, str] = {}` with the same rules) and `FaithLabelsSetResult` in `contracts/bridge.py`, fixtures, schemas regenerated (judge drift with `git diff --ignore-cr-at-eol`).
7. **Fake bridge handler.** `hub/tests/fakes/handlers/aigod_faith_labels.py` implements the command with the same validation and keeps the last snapshot readable by tests (follow the markers handler pattern).
8. **Hub service (`aigod.faith_labels`).** Drop-in `provide(container, config)`; starts when the container has `bridge_port`, `god_registry` and `event_bus`. Builds the snapshot exactly as CONTRACTS §2.15 "Hub side" says (patron kingdoms and current patron religions of enabled `role = "god"` gods; display names from the character sheet, else god_id; names joined with ", " in god_id order; cut to 96 with `…`), checks every 5 s and sends only when it differs from the last snapshot the bridge accepted; also sends after each `world_loaded` event and after a failed call (next check). `UNKNOWN_COMMAND` stops it with one INFO line; other errors log a rate-limited warning; nothing raises. A god without a patron kingdom or religion adds nothing. Gods with the same patron share one entry.
9. **Live check script.** `hub/livecheck/checks/x20_faith_labels.py` in the style of the other checks: sends a snapshot for the first living kingdom and religion (read with existing commands), asks the human to open both windows and confirm the rows, sends `{}` and asks them to confirm the rows are gone, and checks `BAD_ARGS` for a 97-character value with no change to the stored labels.

**Tests**: C# Core tests (item 5); `hub/tests/faith_labels/` with the fake bridge: snapshot content (two gods on one kingdom in god_id order, one god with a fixed religion and one auto, a god without patron, a long name list cut with `…`), sends only on change, resend after `world_loaded`, retry after a failure, `UNKNOWN_COMMAND` stops after one call, disabled god excluded; contract tests for the two models (valid fixture, bad key, 97-char value, 257 entries).

**Acceptance**: every test above passes; `dotnet build mods/AiGodBridge -c Release` and `dotnet test mods/AiGodBridge/tests/AiGodBridge.Tests` pass; existing hub tests pass; schemas regenerated with no other drift; `make check` passes. Report every game API used that is not in GAME_API.md.

**Commands**: `export DOTNET_ROOT=$HOME/.dotnet PATH=$HOME/.dotnet:$PATH`; `dotnet build mods/AiGodBridge -c Release`; `dotnet test mods/AiGodBridge/tests/AiGodBridge.Tests`; `cd hub && uv run pytest -q tests/faith_labels tests/contracts tests/test_fake*.py`; `make check`.

**Live check (human)**: LIVE_TESTS x20 row (after `make deploy`, game started by the human): the livecheck script passes; with the hub running and ignis's patron kingdom known, the kingdom window shows "Patron god: Ignis" and the religion window of that kingdom's religion shows "Worshipped by: Ignis" (plus mira when she shares it); switching tabs and selections shows one row, never duplicates; an `adopt_religion` moves the religion row within about 5 s with the window open; loading another world removes the rows until the hub resends; an unlabeled kingdom shows no row; no errors in `LogOutput.log`.

Draft (session 7): user question: the mod adds nothing to the game's own UI about gods and faith. Proposal: a line "Patron god: <name>" in the kingdom window and "Worshipped by: <gods>" in the religion window, fed by a new bridge command the hub calls when patrons or religions change; optional small in-game god panel (portrait, mana) as an alternative to the OBS overlay. Needs GAME_API research (window classes, Harmony patch points) and live checks only.

### x21-nml-listing — Show the mods in WorldBox "Manage Mods" (decision)

AiGodBridge and UnlockEverything are BepInEx plugins, so WorldBox's mod manager (NeoModLoader, `worldbox/Mods/`) does not list them. Expected behavior. Options: leave as is (default), or package a NeoModLoader stub/info mod. Ask the user before any work. **Decided 2026-12-06 (session 8, user): leave as is. Closed, no work.**

### x22-chickxel-setup — Set up Chickxel for portrait cleanup (user request)

| Field | Value |
|---|---|
| Depth | 1–2 |
| Target | local Linux PC task first; a WP only if automation is wanted |
| Depends on | c02 (`local_file` backend), DECISIONS D-20 |
| State | needs-refine |

User request (2026-12-05): set up Chickxel (chickxel.com; free, source-available desktop pixel-art editor for Windows, macOS and Linux). Its homepage lists "Turning images into pixel art" (Pixelate), recolouring with a palette (Lospec palette import), frames/layers/skins and PNG sprite-sheet export, plus an "AI chat" that works with a local Claude Code or Codex. Planned use: clean up Antigravity portraits (true pixel grid, one palette per god or a shared WorldBox-like Lospec palette, hand touch-ups), and optionally build talk/blink frame strips. Output stays `data/gods/<id>/portraits_src/<emotion>.png`, so the hub needs no change (`aigod portraits <id> --force`). Steps: install on the Linux PC; read the GitHub LICENSE; test pixelate + palette on the Antigravity images for ignis and mira at a 128 grid (the bake-off favourite; never below 96); check for batch or command-line use. Decide in refine: manual tool only (default), or a WP that scripts it. No new repo dependency without asking.

## Session 9 follow-ups (2026-12-06, Linux PC live pass) — drafts, `needs-refine`

Evidence: STATUS rows (session 9 notes) and episode `data/s7/episodes/20261206-062315-s9-live` on the Linux PC.

### x23-stats-years — Stats points all carry year 3 (h12; blocks prayers)

| Field | Value |
|---|---|
| Depth | 2–3 |
| Target | Python (`aigod.stats`) |
| Depends on | h12, r03 |
| State | needs-refine |

Live (session 9, world at year ~200 after two loads): `stats_series {meta: Kingdom, id: 2, field: population}` returns `[[3,190],[3,200],…,[3,297]]` with `interval 0`; `history_summary()` and `history_summary(kingdom_id=2)` return all null. The real `stats.s3db` exists and updates (3.9 MB). The bridge's world time converts correctly (game_time 6234 = year 104), so the stats file stores its time column in another unit or per world/load. Prayers (r03) read 5-year windows from the same reader, so no prayer appeared all episode and the r08 prayer step could not run. Refine: inspect a COPY of stats.s3db (never the real file) for the time column and any world/session id; decide the mapping (GAME_API §4); tests with a fixture db; LIVE_TESTS h12 retest. Check also whether a world load starts new rows.

### x24-full-thoughts — The whole thought on the card and the in-game bubble (user decision)

| Field | Value |
|---|---|
| Depth | 3 |
| Target | C# (g12 marker) + overlay + CONTRACTS 2.12/11 |
| Depends on | x19, g12 |
| State | needs-refine |

User (session 9): the card and the in-game bubble must show the whole thought; make it a toggle in the browser overlay. Done on the Linux PC (parent fix): the overlay card shows the full intent by default, `?thought=short` restores the 2-line clamp (overlay/components/heads.js, heads.css). Open: (1) `aigod_marker_show` text is capped at 120 (CONTRACTS, C#); raise to 300 for bubbles with wider wrapping and more lines, and stop `trim_bubble_text` at 120; (2) decide whether the overlay toggle also controls the bubble (needs a hub setting the page can change, see x29); (3) user annoyance: the in-game bubble style differs from the overlay thought style; align colors/frame (pixel frame, god color border). Intents are 150–250 chars in practice (tool schema allows 300).

### x25-atlas-clean — p07 atlas leaks UI and uses the window aspect

| Field | Value |
|---|---|
| Depth | 2 |
| Target | Python (p07) + maybe g11 |
| Depends on | p07, g11 |
| State | needs-refine |

Live (session 9): `images/atlas.png` shows the WorldLog notification list (top left) and the version string (bottom right); it is captured at the window size (3440x1440 ultrawide), so the map fills the middle ~40% with sky around it. Refine: hide the WorldLog panel and version label (find the UI objects; GAME_API), crop the atlas to the map bounds or fit the camera to the map aspect. Thumbnail is fine (1280x720, readable title; only one portrait shown: check the two-god case).

### x26-faith-rows-placeholder — "Patron god: ???" for kingdoms without a god (user wish)

| Field | Value |
|---|---|
| Depth | 1–2 |
| Target | C# (x20) + CONTRACTS 2.15 |
| Depends on | x20 |
| State | needs-refine |

User (session 9): an unlabeled kingdom should show "Patron god: ???" like the vanilla deity row, instead of no row. Decide the same for "Worshipped by" on a religion without gods. Small change in the x20 postfix; live check in the x20 row.

### x27-plot-cancel-contract — Second cancel and validation order (g07)

| Field | Value |
|---|---|
| Depth | 1–2 |
| Target | CONTRACTS 2.6 + C# or fake + livecheck |
| Depends on | g07 |
| State | needs-refine |

Live (session 9): (1) after `aigod_plot_cancel` the game drops the plot at once, so a second cancel is `BAD_ARGS` "plot N not found"; CONTRACTS 2.6 says `GAME_REJECTED` for a plot that is not active. Decide: change the contract (default: BAD_ARGS is fine, a gone plot is unknown) or keep a small cancelled-id set in C#. (2) C# checks the author before the type; the fake checks the type first, and g07's livecheck uses author 1 for the typo step (gone in an old world). Align the fake with C# and let the livecheck use the found author.

### x28-zoom-default — Director zoom_scale default 1.5 (user feedback)

| Field | Value |
|---|---|
| Depth | 1 |
| Target | Python + CONTRACTS 9.1 |
| Depends on | x17 |
| State | needs-refine |

User (session 9): 1.25 is still a little too close. The Linux PC's local `data/s7/config/hub.toml` now has `[director] zoom_scale = 1.5`; ask the user after more play, then change the default (and the commented block in config/hub.toml).

### x29-live-settings — Change settings from the browser (user request)

| Field | Value |
|---|---|
| Depth | 3–4 |
| Target | hub API + dashboard (+ overlay) |
| Depends on | o06, x19, x17 |
| State | needs-refine |

User (session 9): config settings should be adjustable in the game or the browser, not only in TOML with a restart. Candidates: `[thoughts]` (overlay, bubbles, duration, full/short), `[director] zoom_scale`, god runner on/off and `think_every_s`. Refine: which settings may change at runtime, a dashboard settings panel (dashboard token), persistence (write back to TOML or an episode override file), and how services pick up changes. An in-game panel is a larger C# option (x20 research).

### x30-livecheck-robustness — Live check scripts that fit old, busy worlds

| Field | Value |
|---|---|
| Depth | 2 |
| Target | `hub/livecheck/checks/*`, LIVE_TESTS.md |
| Depends on | – |
| State | needs-refine |

Session 9 lessons. Fixed on the Linux PC: g02 plain trait `shiny` (not `quick`), g03 king via kingdoms (skips boats), g09 city leaders via cities. Still open: (1) g04 and g12 ask the human for a debug Unit Info id; find the spawned unit by name through the bridge instead (the orchestrator did this by scanning ids). (2) g04 and g10 measure walking while the game may be paused; check `aigod_world_time.paused` first and ask to unpause. (3) g06 alliance step fails when every kingdom but one is in an alliance; create the pair after a rebellion or pick kingdoms of a smaller alliance. (4) g12 far-zoom step should set the camera zoom itself. (5) g11 display-mode step needs a pointer to the kingdoms layer's display-mode control. (6) LIVE_TESTS pointers: where the plots window is, the book shelf is in the language window's books section. (7) The overlay loader probes `/overlay/components/thoughtSeen.css` (404 on every load); skip helper modules. (8) Old worlds have actor ids far above the 600/5000 scan limits; prefer kingdom/city reads everywhere.

### Not WPs (local Linux PC tasks)

- Portrait generator bake-off: done 2026-12-05 and set aside (DECISIONS D-20). Outputs and scripts in `~/AI/portrait-bakeoff/` (portfolio.html, emotions.html, compare.html; the shared pixelate script was removed by the user's choice, Chickxel replaces it). Only FLUX.2 [klein] 4B + Limbicnation LoRA kept in `~/AI/ComfyUI/models` (16 GB).
