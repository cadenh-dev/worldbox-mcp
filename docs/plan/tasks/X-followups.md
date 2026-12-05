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
