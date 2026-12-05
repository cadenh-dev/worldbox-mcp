# E7 — Audience, lore and evaluation (Python)

## Epic context

These WPs come last (Phases 4–5). They add outside input (stream chat, votes, the user's microphone), long-lived lore (books, names, a wiki), and a benchmark that compares models on the same scenario.

All WPs here are **needs-refine** (HANDOFF.md §6). Before launch, a design unit expands each one into the full format: exact write scope, contract additions, and acceptance tests.

Shared rules:
- Audience input becomes events with `source = "audience"` (CONTRACTS.md §3.1). Audience input never calls game tools directly. It goes through a god or the rules (votes) and the normal tool pipeline, so mana and cooldowns still apply.
- Chat text is untrusted. Never pass raw chat text to an LLM as instructions. Quote it as data, cap it at 200 chars, and strip URLs.
- Secrets come from `TWITCH_TOKEN` and `YOUTUBE_API_KEY` (CONTRACTS.md §9.4). Never log them.
- Network adapters use the `audience` extra. Tests use recorded fixtures and need no network.

Contract additions that these WPs need are listed under "Refine questions". The design unit proposes them. The parent adds them to CONTRACTS.md before the implementation unit starts.

---

## a01-twitch — Twitch chat adapter (needs-refine)

| Phase 5 · implementation · 3 · Antigravity Hydrogen (high) · depends on h08 · extras `audience` |
|---|

**Objective.** Read Twitch chat for the configured channel and publish each message as an `audience_message` event.

**Scope sketch**: `audience/twitch/**`, `audience/common.py` (shared `ChatMessage` model, text cleanup, per-user rate limit of 1 message per 5 s, a ban list from config). Uses `twitchio`. Commands in chat start with `!` (`!vote 2`, `!pray <god>`, `!favor <god>`). Plain messages are kept for a "chat wall" overlay later. Publishes `audience_message` with `params: {platform, user, text, command?, args?}` and importance 10.

**Refine questions**: `[audience]` config table (channel, command prefix, ban list, enabled platforms); whether `!favor` grants mana (balance.toml key).

---

## a02-youtube — YouTube live chat adapter (needs-refine)

| Phase 5 · implementation · 3 · Antigravity Hydrogen (high) · depends on h08 · extras `audience` |
|---|

**Objective.** The same as a01 for YouTube live chat. Reuse `audience/common.py` from a01. If a01 is not merged yet, the design unit moves `common.py` into this WP and a01 depends on a02 instead.

**Scope sketch**: `audience/youtube/**`. Uses `pytchat` (no API key) by default. The official API with `YOUTUBE_API_KEY` is optional. Polling interval of at least 5 s.

**Refine questions**: quota rules for the official API; how to get the live video id (config or CLI flag).

---

## a03-voting — Votes and polls (needs-refine)

| Phase 5 · implementation · 3 · Antigravity Hydrogen (high) · depends on a01 or a02, o01, h05 |
|---|

**Objective.** The director or the human opens a poll ("Which disaster next?" with 2–4 options). Viewers vote with `!vote <n>`. When the poll closes, the winning option runs as an action of the `audience` identity through the tool pipeline.

**Scope sketch**: `audience/voting/**`, `tools/audience_polls.py` (tools `poll_open(question, options[2..4], duration_s 20..120)`, `poll_status()`, `poll_close()` for director and human). Each option holds `{label, tool, args}`. Arguments are validated when the poll opens. One vote per user per poll; a later vote replaces the earlier one. The overlay gets `poll` messages (live counts, refreshed every 1 s at most). The result is published as `audience_vote_result`. The `audience` identity has its own mana pool (balance.toml `[audience]`).

**Refine questions**: add the `audience` role to CONTRACTS.md §8.1; the overlay `poll` message shape for §11; tie-break (earliest option wins).

---

## a04-voice-commands — Microphone to the hub (needs-refine)

| Phase 5 · implementation · 3 · Antigravity Hydrogen (high) · depends on c04 · extras `stt` |
|---|

**Objective.** The user speaks into a microphone as the human god. Push-to-talk audio becomes text, and the text becomes either a `speak` line or a tool call.

**Scope sketch**: `audience/voice/**`, CLI `aigod voice --device <n>`. Uses `faster-whisper` (model size from config, CPU by default). Push-to-talk is a key held in a small terminal UI (no global hotkeys). Mode `say`: the text goes to `speak` as the `human` god. Mode `command`: the text is sent to the `human` identity's LLM helper (if a runner LLM is configured) that may call only the tools the human may use. The helper must show the planned call and ask for "yes" before it runs it.

**Refine questions**: audio capture library (use `soundfile` + a subprocess `arecord`/`parecord` to avoid new deps); whether `command` mode is in the first version at all.

---

## l01-books-authoring — Gods write the books (needs-refine)

| Phase 4 · implementation · 2 · Antigravity Hydrogen (medium) · depends on g09, c06 |
|---|

**Objective.** A god or the narrator writes a short book. The hub stores the text. The game gets a matching book object, so units read it in the world.

**Scope sketch**: `lore/books/**`, `tools/lore_books.py`. Tool `write_book(title ≤ 60, text 200..4000 chars, city_id?, kind = history|scripture|poem|tale)` for gods and narrator (CONTRACTS.md §8.2, row "lore"). Calls `aigod_book_create` (g09) and stores `data/world_bible/books/<book_id>.md` with the god, year and title. Publishes `god_action`. Cost tier `minor`. Book text is also added to the world bible `history.md` index (c06).

**Refine questions**: the book `kind` to game `BookTypeAsset` id mapping (read g09's result); one book per god per 10 years?

---

## l02-naming — Names that fit each language

| Field | Value |
|---|---|
| Phase | 4 |
| Role · depth | implementation · 2 |
| Target | Mistral Vibe · GLM 5.3 (thinking=high), tier E (normal brief; was tier F: the refined scope has a bridge corpus and a generator, more than §3.1 allows) |
| Depends on | g08-meta-reads, g14-kingdom-mutators |
| Read | CONTRACTS.md §2.3 (`aigod_actor_get` name), §2.7 (`aigod_meta_list`, `aigod_meta_get`, `MetaSummary`), §8 (roles, errors); `hub/tests/fakes/handlers/aigod_metaobjects.py` (`EXTRA_KEYS`: a kingdom's `extra.language_id`, a city's `extra.kingdom_id` and `leader_id`, a kingdom's `king_id`); `hub/src/aigod/tools/memory_journal.py` (tool registration pattern) |

**Objective.** When a god renames a kingdom, city or person, it can ask for names that sound like that kingdom's language.

**Write scope**: `hub/src/aigod/lore/naming/**`, `hub/src/aigod/tools/lore_naming.py`, `hub/tests/lore/naming/**`. Not `hub/src/aigod/lore/__init__.py`.

**Decisions (Opus refine)**: the language of a kingdom is `aigod_meta_get(kingdom).extra.language_id` (g08). Names of one language are pooled across kinds (kingdoms, cities, kings and city leaders share phonology); `kind` only sets the length range. No LLM.

**Spec**
1. `markov.py` (pure): `MarkovNames(corpus, order=2)`: character-level, lowercase training with `^`/`$` padding; `generate(rng, min_len, max_len, avoid: set[str]) -> str | None` (at most 200 tries; capitalized; letters, `'` and `-` only; never a corpus name or one in `avoid`, compared case-insensitively). Lengths: kingdom 4..10, city 4..12, person 3..9.
2. `syllables.py` (pure): a fallback syllable table (onsets, vowels, codas); a language gets a deterministic subset from `random.Random(f"lang:{language_id}")`, so one language keeps a stable sound; names of 2–3 syllables in the kind's length range.
3. `corpus.py`: `collect_corpus(bridge, kingdom_id) -> Corpus{language_id, names}`. Reads the target kingdom (`aigod_meta_get`; unknown → `NOT_FOUND`), then all kingdoms (`aigod_meta_list`, paged, ≤ 200) and their `meta_get` (≤ 60 calls) to find those with the same `language_id`; their names, their kings' names (`aigod_actor_get`, skip errors), then cities (`aigod_meta_list type=city`, ≤ 300) with `meta_get` (≤ 120 calls total for cities) to keep those whose `kingdom_id` is a same-language kingdom, and their leaders' names. Stop early when 60 names are collected. A null `language_id` → only the target kingdom's own names. Cache per `(episode_id, language_id)` for 300 s.
4. Tool `suggest_names(kind: kingdom|city|person, kingdom_id: int, count: int = 3 (1..5), seed: int = 0)` in `tools/lore_naming.py` (`register(registry)`, group `lore`, roles god, narrator, director, human; `acting=False`, free). Markov when the corpus has ≥ 10 names, else syllables; `rng = random.Random(f"{language_id}:{kind}:{seed}")`. Returns `{names: [str], language_id, source: "markov"|"syllables", corpus_size}`; fewer names than asked when generation runs out. Bridge errors pass through as usual.

**Acceptance** (each a test; fake bridge)
- Markov: deterministic for a seed; length range per kind; never returns a corpus name; allowed characters only.
- Syllables: stable per language id; different ids differ.
- Corpus: same-language kingdoms, cities and leaders are collected; other languages are not; call caps respected (count bridge calls); null language; unknown kingdom → `NOT_FOUND`; cache hit makes no bridge calls.
- Tool: markov vs syllables switch at 10 names; `count` bounds (`BAD_ARGS`); roles (observer refused).
- `make check` passes (E2 tests rule for config folders).

**Commands**: `cd hub && uv run pytest -q tests/lore/naming`; `make check`.

---

## l03-wiki-export — World wiki (needs-refine)

| Phase 5 · implementation · 3 · Antigravity Hydrogen (high) · depends on g08, l01, h12, c06 |
|---|

**Objective.** After an episode, build a static HTML wiki of the world: one page per kingdom, god, war, religion, notable unit and book, with a timeline and charts. It opens from a folder with no server.

**Scope sketch**: `lore/wiki/**`, CLI `aigod export <episode> --wiki`. Output `episodes/<id>/exports/wiki/`. Plain HTML from string templates (no new dependencies). Data from the world bible, `events.jsonl`, the stats reader (h12) and a final `aigod_meta_list` snapshot taken at episode end. Charts are inline SVG made from h12 series. Follow the `dataviz` skill rules when refining. Cross-links between pages by id.

**Refine questions**: the end-of-episode snapshot (who takes it, and where it is stored); page list limits (top 50 units).

---

## v01-benchmark — Model benchmark (needs-refine)

| Phase 5 · implementation · 4 · Codex sol (high) · depends on h14, r05 |
|---|

**Objective.** Run the same scenario with different LLMs as the gods, and compare them on score, cost and behavior.

**Scope sketch**: `bench/**`, CLI `aigod bench run <bench.toml>` and `aigod bench report <run_dir>`. A bench file lists the scenario, the seat assignment (`god_id` → model), the repeat count and the seeds. Each run loads the same snapshot (h11), runs the scenario (r05) with runner gods (h14), and copies `scoreboard.json`, `decisions.jsonl`, `mana.jsonl` and the cost totals to `data/bench/<run>/<n>/`. The report is a static HTML page with a table and charts: objective score, cost in USD, tool calls, errors, actions per tier, and how often each god's prophecies came true.

**Refine questions**: how to make runs repeatable (WorldBox is not deterministic, so use more repeats and report the spread); seat rotation so each model plays each seat.
