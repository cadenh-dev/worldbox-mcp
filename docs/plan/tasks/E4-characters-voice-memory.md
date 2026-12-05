# E4 — God characters, voices, speech and memory (Python)

## Epic context

Each god has a persistent identity: a character sheet, four portraits, a voice, and a journal. These persist in `data/gods/<god_id>/` across episodes (CONTRACTS.md §10). Speech is the main link between gods and viewers: one `speak` call becomes a WAV file, a cue, a subtitle, an overlay animation, and an event.

Decisions: D-07 (characters once per god, one image backend), D-08 (pluggable TTS, local default), D-06 (overlay in OBS).

---

## c01-character-sheets — God character sheets

| Field | Value |
|---|---|
| Phase | 2 |
| Role · depth | implementation · 3 |
| Target | Antigravity · Gemini 4 Hydrogen (thought_level=high) |
| Depends on | h02-god-registry |
| Read | CONTRACTS.md §5.1, §9.2; DECISIONS D-07 |

**Objective.** Get each god to write its character sheet once, validate it, and store it.

**Write scope**: `hub/src/aigod/studio/__init__.py`, `hub/src/aigod/studio/characters/**`, `hub/src/aigod/tools/character.py`, `hub/src/aigod/core/commands/character.py`, `hub/tests/studio/characters/**`.

**Spec**
1. `store.py`: `CharacterStore(data_dir)`: `get(god_id)`, `save(sheet)` (bumps `version`), `exists(god_id)`; portraits paths are relative to the god folder.
2. Tool `create_character(name, title, domain, personality, appearance_prompt, color_hex, voice_hint, catchphrases[≤3])`: available to a god only while it has no sheet; validates lengths (name ≤ 24, title ≤ 40, appearance_prompt ≤ 600); `voice_hint` (free text like "deep, slow, old") is mapped to a voice by the TTS engine's `match_voice(hint)` if c03 is present, else the default voice. Publishes nothing; returns the sheet.
3. Colors: if two gods pick colors closer than ΔE 25 (CIE76), shift the newer god's hue by 40° and tell it in the result.
4. CLI `aigod character show|reset <god_id>`; `reset` asks for confirmation and archives the old folder as `<god_id>.<timestamp>/`.
5. On episode start (service background task, once): list gods without sheets → publish a hub event `character_needed` (add to the report for §3.2) so runner gods are prompted to call `create_character` first.

**Acceptance**: store round-trip; validation errors; color separation function test; reset archives instead of deleting.

---

## c02-image-engine — Portraits

| Field | Value |
|---|---|
| Phase | 2 |
| Role · depth | implementation · 3 |
| Target | Antigravity · Gemini 4 Hydrogen (thought_level=high) |
| Depends on | c01-character-sheets |
| Read | CONTRACTS.md §5.1, §7 (ImageBackend), §9.1 `[images]`; DECISIONS D-07, O-01, O-02 |
| Extras | `images` (only for the OpenAI backend; tests must not need it) |

**Objective.** Turn a character sheet into four consistent expression portraits, once, and cache them.

**Write scope**: `hub/src/aigod/studio/images/**`, `hub/tests/studio/images/**`.

**Spec**
1. Backends implementing `ImageBackend`: `local_file` (copies user-provided PNGs from `data/gods/<id>/portraits_src/<emotion>.png`; the simplest way to use any outside tool), `openai_images` (model from config; API key `OPENAI_API_KEY`), `solid_color` (tests: colored PNG with initials).
2. `portraits.py`: `ensure_portraits(sheet, backend, style)`: if all four files exist, do nothing. Otherwise build prompts: base = style (O-01 default) + `appearance_prompt`; per emotion a suffix (neutral: calm; angry: furious, glowing eyes; pleased: warm smile; shocked: wide eyes). Use the same seed for all four when the backend supports seeds. Post-process with Pillow: square 1024 px, transparent background kept, thin outer glow in `color_hex`. Save and update the sheet's `portraits` and `created_with`.
3. CLI `aigod portraits <god_id> [--force]`.
4. Never generate during an episode unless `--force` from the CLI.

**Acceptance**: with `solid_color`: four files, sheet updated, second call is a no-op; `local_file` copies and validates sizes; the OpenAI backend is import-guarded and skipped in tests.

---

## c03-tts-engine — Text to speech

| Field | Value |
|---|---|
| Phase | 2 |
| Role · depth | implementation · 3 |
| Target | Antigravity · Gemini 4 Hydrogen (thought_level=high) |
| Depends on | f02-contracts |
| Read | CONTRACTS.md §5.1 (`voice`), §7 (TtsEngine), §9.1 `[tts]`; DECISIONS D-08, O-04 |
| Extras | `tts` (Kokoro, Piper; tests must not need it) |

**Objective.** Synthesize god lines to WAV with a per-god voice, using a local engine by default.

**Write scope**: `hub/src/aigod/studio/tts/**`, `hub/tests/studio/tts/**`.

**Spec**
1. Engines implementing `TtsEngine`: `kokoro` (local; list voices; speed; pitch via resampling if not native), `piper` (local; voice model path from config), `null` (writes silence whose length = 0.065 s × characters, for tests and dry runs).
2. `match_voice(hint) -> voice_id`: simple keyword scoring over each engine's voice metadata (gender, accent, age words); deterministic.
3. Output: mono 24 kHz 16-bit WAV; trims silence at both ends; peak-normalizes to -1 dBFS; returns `Path` and duration.
4. Text cleanup: strip markdown, expand a few symbols, cap 280 chars.
5. A small LRU cache keyed by (engine, voice, speed, pitch, text) inside the episode `audio/cache/`.

**Acceptance**: `null` engine tests (duration, file format via `wave` module); text cleanup tests; `match_voice` determinism; Kokoro/Piper tests skipped unless the extra is installed.

---

## c04-speech-queue — The `speak` tool

| Field | Value |
|---|---|
| Phase | 2 |
| Role · depth | implementation · 3 |
| Target | Antigravity · Gemini 4 Hydrogen (thought_level=high) |
| Depends on | c03-tts-engine, p01-cue-clock, o01-overlay-server |
| Read | CONTRACTS.md §3.2 (`god_spoke`), §5.2, §5.3, §11; DECISIONS D-06, D-08 |

**Objective.** Turn a god's line into voice, cue, subtitle, overlay animation, optional map bubble, and event, one line at a time.

**Write scope**: `hub/src/aigod/studio/speech/**`, `hub/src/aigod/tools/speech.py`, `hub/tests/studio/speech/**`.

**Spec**
1. Tool `speak(text, emotion=neutral, focus?, target_actor_id?)` (CONTRACTS §5.2). Free. Rate limit: 1 line per god per 8 real seconds (`RATE_LIMITED`), and the global queue holds ≤ 6 lines (`RATE_LIMITED` when full).
2. FIFO worker: synthesize (c03) → cue `speech` with `start_rec` = now (or queue end) and `end_rec` = start + duration → overlay `speak_start` (with `audio_url` under `/media/<episode>/audio/<cue_id>.wav` if o01 serves media) → optional live playback (`[tts] live_playback`; use `aplay`/`paplay` subprocess, no Python audio deps) → wait duration → `speak_end`.
3. If `target_actor_id` is set and g12 commands exist, show a `bubble` marker with the first 120 chars for the duration. If `focus` is set, publish it in the event so the director can pan (p12).
4. Publish `god_spoke` with params `text, emotion, cue_id, duration_s`.
5. Speech from a god without a character sheet uses the default voice and the god id as the name.
6. Text longer than 280 characters is rejected by the `SpeechRequest` model (`BAD_ARGS`) before synthesis. Record the text actually spoken (after c03 cleanup) in the cue and the `god_spoke` event.
7. At startup call the engine's `warmup()` (CONTRACTS §7); copy each returned WAV into `episodes/<id>/audio/<cue_id>.wav` right away; call `synthesize` only through the engine (it already runs in a worker thread) and never run audio post-processing on the event loop.

**Acceptance**: with `null` TTS + fake overlay sink + `FixedClock`: order of overlay messages; cue times are back-to-back when lines queue; rate limits; bubble call made only when target given.

---

**From c01 (2026-12-04)**: read the sheet with `CharacterStore.get` per line (no event needed). A voice_id the engine does not have installed (Piper ids come from a static catalog) falls back to the engine's default voice with a warning.

## c05-memory — God journals

| Field | Value |
|---|---|
| Phase | 4 |
| Role · depth | implementation · 3 |
| Target | Antigravity · Gemini 4 Hydrogen (thought_level=high) |
| Depends on | h03-mcp-server |
| Read | CONTRACTS.md §3.1, §4.1, §5.6, §8, §10; ARCHITECTURE.md §3 (`memory` row) |

**Objective.** Each god keeps a private journal across episodes and gets a short summary of its past at the start of each episode.

**Write scope**: `hub/src/aigod/memory/journal/**`, `hub/src/aigod/tools/memory_journal.py`, `hub/src/aigod/core/commands/journal.py`, `hub/tests/memory/journal/**`. Not `hub/src/aigod/memory/__init__.py` and not `aigod.contracts` (c06 shares the `memory` package).

**Spec**
1. `memory/journal/store.py`: `JournalEntry` (pydantic, CONTRACTS §5.6; lives here, not in `aigod.contracts`) and `JournalStore(data_dir)`. Files: `<data_dir>/gods/<god_id>/journal.jsonl` and `summary.md`. `append(god_id, entry)`: one JSON line per write, opened in append mode, flushed; a per-god lock. `read(god_id, limit, offset, tag=None)`: newest first, returns `(entries, total)`; a torn or invalid line is skipped and logged once, never fatal. File IO runs in a worker thread (`asyncio.to_thread`) from async callers. `summary_text(god_id) -> str` ("" when missing).
2. Tool module `tools/memory_journal.py` (`register(registry)`, group `memory`, roles: all, `acting=False`, `price_key=None`, free):
   - `journal_write(text, tags=[])`: `text` 1..500 chars after strip; `tags` at most 5, each matching `^[a-z0-9_-]{1,24}$`; duplicates removed. At most 200 writes per god per episode, then `RATE_LIMITED`. Returns `{entry, count}` (`count` = the god's total entries).
   - `journal_read(limit=10, offset=0, tag=None)`: `limit` 1..50, `offset` ≥ 0; only the caller's own journal; returns `{entries, total, has_more}`, newest first.
   - Argument errors are `BAD_ARGS` (pydantic validation through the registry, like other tools).
   - `year`: the last world year the hub knows without a bridge call (the event bus's latest event `year` if the container offers it), else 0 (§3.2: 0 = unknown). Do not call the bridge.
3. `memory/journal/summary.py`: `EpisodeFacts` built from an episode folder for one god: ok and refused ActionRecords (§4.1) with tool counts, mana spent (sum of `cost` of ok records), the top 3 events with `caused_by == god_id` by importance (ties: lower `seq` first), the first and last `god_spoke` text by the god, and the number of journal entries with this `episode_id`. Missing or torn files count as empty.
   - `Summarizer` Protocol: `async summarize(god_id, facts) -> str`. `TemplateSummarizer` (default, deterministic, no LLM) writes at most 5 bullet lines: actions, mana, key moments (`Y<year>: <text>`), said, journal count. Any summarizer result is trimmed to 800 characters; if a custom summarizer raises, log it and use the template.
   - `summarize_episode(episode_dir, god_id, store, summarizer=None)` writes the section `## Episode <episode_id> (<YYYY-MM-DD of started_wall>)` into `summary.md`. Sections are ordered by `started_wall`. Re-running for the same episode replaces its section (idempotent). When more than 5 episode sections exist, the oldest fold into `## Long ago` as one bullet each (`- <episode_id>: <first key moment or "a quiet age">`); `Long ago` is capped at 1,200 characters by dropping its oldest bullets. Writes are atomic (`tempfile.mkstemp` in the same folder + `os.replace`, retried briefly on Windows `PermissionError`, as in c01's store).
   - `memory_context(god_id, store) -> str` for h14: `summary.md` (if longer than 3,000 characters, drop `Long ago` first, then the oldest sections) followed by `Recent journal:` and the last 10 entries, one line each. `""` when the god has neither.
   - No LLM wiring here (no model config exists yet). The service uses the container port `journal_summarizer` when another WP (h14) sets one, else `TemplateSummarizer`.
4. `memory/journal/service.py` (`PRIORITY = 26`, after characters and before the MCP server): sets `journal_store`; registers a shutdown hook that summarizes the current episode for every enabled identity with role `god`, `narrator` or `director`. Best effort: errors are logged, never raised; it never blocks shutdown for more than 10 s in total.
5. CLI module `core/commands/journal.py` (discovered by the CLI loader; do not edit `cli.py`): `aigod journal show <god_id> [--limit N] [--tag T]` and `aigod journal summarize <episode> [--god ID]` (episode by id or folder, like `aigod episode show`; without `--god`, every god with a role above in the config). Exit 1 with a clear message on `NOT_FOUND`.

**Acceptance** (each a test; fake bridge and temp folders only)
- journal_write then journal_read round-trip; newest first; `tag` filter; pagination `has_more`; another god cannot read it.
- Validation: empty or 501-char text, 6 tags, bad tag chars → `BAD_ARGS`; the 201st write in one episode → `RATE_LIMITED`.
- A torn last line in `journal.jsonl` is skipped.
- Template summary from a synthetic episode folder (events, decisions, cues not needed): exact expected text (deterministic).
- Six summarized episodes → five sections plus one `Long ago` bullet; re-summarizing an episode replaces, not duplicates; `Long ago` cap.
- A raising custom summarizer falls back to the template.
- `memory_context` content and trimming order.
- Service: the shutdown hook writes `summary.md` for each enabled god, narrator and director, and swallows a summarizer error.
- CLI `show` and `summarize` with a temp config (E2 tests rule: `make_test_config_dir` or `write_test_importance`).
- `make check` passes.

**Commands**: `cd hub && uv run pytest -q tests/memory/journal`; `make check`.

---

## c06-world-bible — Shared lore bible

| Field | Value |
|---|---|
| Phase | 4 |
| Role · depth | implementation · 2 |
| Target | Mistral Vibe · Mistral Large 4 (thinking=high) |
| Depends on | h03-mcp-server |
| Read | CONTRACTS.md §3.1, §8 (memory row, roles, errors), §10 (`data/world_bible/`); c05 as the pattern: `hub/src/aigod/memory/journal/store.py` (locks, `asyncio.to_thread`, `_atomic_write_text`), `tools/memory_journal.py` (registration), `memory/journal/summary.py` (`_escape_leading_hashes`) |

**Objective.** One shared lore document so gods and the narrator stay consistent across episodes.

**Write scope**: `hub/src/aigod/memory/bible/**`, `hub/src/aigod/tools/memory_bible.py`, `hub/tests/memory/bible/**`. Not `hub/src/aigod/memory/__init__.py`, not `memory/journal/**` (copy small helpers; do not import private ones), not `aigod.contracts`.

**Decisions (Opus refine; CONTRACTS §8.2 and §10 updated)**
- Proposals are stored in `data/world_bible/proposals.json` (a list, rewritten atomically), not `proposals.md`.
- `bible_accept` and `bible_reject` are narrator and human only. `bible_read` and `bible_propose` are for all roles.

**Spec**
1. `memory/bible/store.py`: `SECTIONS = ("factions", "gods", "history", "places", "rules")`. `BibleStore(data_dir)`; files `<data_dir>/world_bible/<section>.md`, created on first write with the heading `# <Section>`. One `asyncio.Lock` for all writes; file IO in `asyncio.to_thread`; atomic writes (temp file in the same folder + `os.replace`, retried briefly on Windows `PermissionError`). Section cap 50,000 characters.
   - `Proposal = {proposal_id ("p000001"…), section, text, author (identity id), role, episode_id, year, wall_time, state: open|accepted|rejected, decided_by?, decided_wall?}` (pydantic, lives here). At most 200 open proposals; beyond that `bible_propose` is `RATE_LIMITED`. Decided proposals older than the last 500 are dropped when the file is rewritten.
   - Text cleaning: strip, collapse whitespace and newlines to single spaces, escape a leading `#` (`\#`), 1..1000 characters after cleaning.
2. Tools in `tools/memory_bible.py` (`register(registry)`, group `memory`, `acting=False`, free):
   - `bible_read(section=None, max_chars=4000)` (all roles; `max_chars` 200..20000): without a section → `{sections: [{section, chars, updated_wall?}], open_proposals}`; with a section → `{section, text, truncated}` where a long file returns its heading plus the **last** `max_chars` characters (newest lore). Unknown section → `BAD_ARGS` listing the sections.
   - `bible_propose(section, text)` (all roles): appends an open proposal; at most 20 per identity per episode (`RATE_LIMITED`). Returns `{proposal_id}`.
   - `bible_proposals(state="open", limit=20, offset=0)` (all roles): `{proposals, total, has_more}`, newest first.
   - `bible_accept(proposal_id, text=None)` (narrator, human): appends `- <text or the proposal text> _(<author>, year <year>)_` (`year unknown` when 0) to the section; marks it accepted. `bible_reject(proposal_id)` (narrator, human). An unknown id → `NOT_FOUND`; an already decided one → `BAD_ARGS`; a full section → `BAD_ARGS "section full"` and the proposal stays open.
   - `year`: the event bus's latest known year if the container offers it, else 0. No bridge call.
3. `memory/bible/service.py` (`PRIORITY = 27`): sets `bible_store`; when an `event_bus` exists, a task appends each event with importance ≥ 80 to `history.md` as `- Y<year>: <text>` (`text` cleaned; events without text are skipped), under a `## Episode <episode_id>` heading written once per episode. Dedupe by `seq` within the episode (survives a restart by scanning the episode's section). At most 200 lines per episode; past the cap, or when the section is full, stop and log once.
4. `bible_context(store, max_chars=3000) -> str` (for h14/h15 later): `rules.md`, then `gods.md`, then the tail of `history.md`, cut to `max_chars`. `""` when the bible is empty.

**Acceptance** (each a test; temp data folders, fake bus)
- read index and section; truncation keeps the newest text; unknown section.
- propose → accept appends the exact line; reject; `text` override; unknown and decided ids; the per-identity limit and the 200 open cap; text cleaning and the `#` escape.
- Roles: a god cannot accept or reject (`FORBIDDEN_ROLE`); a narrator and the human can.
- Service: importance ≥ 80 events append once with the episode heading; seq dedupe after a restart; the 200-line cap.
- Atomic write retry on `PermissionError`; concurrent proposes keep every proposal.
- `bible_context` order and cut.
- `make check` passes (E2 tests rule: `make_test_config_dir` or `write_test_importance` for config folders).

**Commands**: `cd hub && uv run pytest -q tests/memory/bible`; `make check`.
