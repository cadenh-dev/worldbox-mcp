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

## c05-memory — God journals (needs-refine)

| Phase 4 · implementation · 3 · Antigravity Hydrogen (high) · depends on h03 · contracts §10 |
|---|

**Objective.** Each god keeps a private journal across episodes and gets a short summary of its past at the start of each episode.

**Scope sketch**: `memory/journal/**`, `tools/memory_journal.py`. Tools `journal_write(text ≤ 500, tags[])`, `journal_read(limit, tag?)`. At episode end, summarize the episode for each god (LLM via `LlmClient` if available; otherwise a template from events and decisions) into `data/gods/<id>/summary.md` (keep the last 5 summaries; older ones are merged into "Long ago"). Runner (h14) includes the summary and the last 10 journal lines in context.

---

## c06-world-bible — Shared lore bible (needs-refine)

| Phase 4 · implementation · 2 · Mistral Vibe Mistral Large 4 (high) · depends on h03 |
|---|

**Objective.** One shared lore document so gods and narrator stay consistent across episodes.

**Scope sketch**: `memory/bible/**`, `tools/memory_bible.py`. Sections as Markdown files in `data/world_bible/` (`factions.md`, `gods.md`, `history.md`, `places.md`, `rules.md`). `bible_read(section?)` for all; `bible_propose(section, text)` appends to `proposals.md`; the narrator role or the human accepts proposals (`bible_accept(proposal_id)`). Auto-append notable events (importance ≥ 80) to `history.md` with year.
