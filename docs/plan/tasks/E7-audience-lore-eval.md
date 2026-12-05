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

## l01-books-authoring — Gods write the books

| Field | Value |
|---|---|
| Phase | 4 |
| Role · depth | implementation · 2 |
| Target | Antigravity · Gemini 4 Hydrogen (thought_level=medium) |
| Depends on | g09-books, c06-world-bible (also h05's acting-tool pattern) |
| Read | CONTRACTS.md §2.8 (`aigod_book_create`, `aigod_book_set`, refusals), §2.3 name rule, §8 (lore row, errors), §9.3 (`[tool_tiers]` `write_book`), §10 (`data/books/<book_id>.md`); GAME_API.md §9 (books); `hub/src/aigod/tools/act.py` (acting tool with `price_key`); `aigod.memory.bible.store.BibleStore` (`append_line`, port `bible_store`); `aigod.studio.characters.store.CharacterStore` |

**Objective.** A god or the narrator writes a short book. The game gets a real book object (units read it in libraries), the hub keeps the text, and the world bible's history gets an index line.

**Write scope**: `hub/src/aigod/lore/books/**` (new package), `hub/src/aigod/tools/lore_books.py`, `hub/tests/lore/books/**`. Not `hub/src/aigod/lore/__init__.py`. The orchestrator adds `write_book = "minor"` to `config/balance.toml` (done with this refine).

**Decisions (Opus refine; CONTRACTS §8.2 and §9.3 updated)**
- The game picks the book type and title on create (g09); `kind` (`history|scripture|poem|tale`) is hub metadata only, not mapped to a `BookTypeAsset`.
- The author is a real unit: `write_book` takes `author_actor_id` (a civilized unit with a language and culture in a city with a free book slot; the game refuses otherwise and the refusal passes through as `GAME_REJECTED`). No `city_id` argument.
- One book per god per 10 in-game years (`GAME_REJECTED` naming the year it is allowed again; year 0 = unknown never blocks and never counts). The human has no limit.
- Storage follows CONTRACTS §10: `data/books/<book_id>.md` (not under `world_bible/`).

**Spec**
1. Tool `write_book(author_actor_id, title, text, kind="tale")` in `tools/lore_books.py`: group `lore`, roles god, narrator, human; **acting** with `price_key="write_book"` (tier `minor`; the narrator has no mana pool and pays nothing). `title` 1..40 characters after trimming, no control characters (the game's name rule); `text` 200..4000 characters after cleaning (strip control characters except `
`, normalize line endings, escape a leading `#` on any line as `\#`). Steps: rate-limit check; `aigod_book_create {author_actor_id}` (failure raises, the pipeline refunds); `aigod_book_set {book_id, name: title}` (on failure keep the game's name, report `renamed: false`); write the file; append the bible index line; return `{book_id, name, game_name, renamed, kind, file}`.
2. `lore/books/store.py`: `BookStore(data_dir)`; file `data/books/<book_id>.md`: `# <name>` line, an italic line `_<kind> by <author display name>, year <year>; written by <god display name>_`, a blank line, then the text. Atomic write (temp file + `os.replace`, retried on `PermissionError`). `read(book_id)` and `list(limit, offset)` (newest first by file mtime, `{book_id, name, kind, god_id, year}` from a sidecar `data/books/index.json` the store keeps, rewritten atomically under a lock).
3. Bible index: when the `bible_store` port exists, `append_line("history", "- Y<year>: Book \"<name>\" (<kind>) by <god display name>")` (errors logged, never raised).
4. Tool `read_book(book_id=None, limit=10, offset=0)` (all roles, free, read-only): with an id → `{book_id, name, kind, god_id, year, text}` (unknown → `NOT_FOUND`); without → `{books, total, has_more}`.
5. Rate state: last book year per god, kept in `index.json` (survives restarts).

**Acceptance** (each a test; fake bridge with the g09 fake handler, temp data folders, `write_test_importance`)
- write_book success: create then set called with the right args, the file content exact, the index line in `history.md`, the result shape, the god charged the minor tier.
- Refusals: create `GAME_REJECTED` (not civilized, no slot) → error, mana unchanged, no file; set failure → `renamed: false`, file uses the game name.
- Validation: title and text bounds, control characters, `#` escape, kind enum.
- Rate limit: a second book within 10 years → `GAME_REJECTED` with the year; allowed after; year 0 never blocks; the human is not limited; restart keeps the state.
- read_book by id and list paging; unknown id `NOT_FOUND`; roles (observer can read, cannot write).
- No `bible_store` → book still written.
- `make check` passes.

**Commands**: `cd hub && uv run pytest -q tests/lore/books`; `make check`.

**Live check (human)**: a god writes a book with a civilized author; the book appears on the language shelf with the given title; `data/books/<id>.md` holds the text.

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

## l03-wiki-export — World wiki

| Field | Value |
|---|---|
| Phase | 5 |
| Role · depth | implementation · 3 |
| Target | Antigravity · Gemini 4 Hydrogen (high) |
| Depends on | g08-meta-reads, l01-books-authoring, h12-stats-reader, c06-world-bible |
| Read | CONTRACTS.md §2.7 (`aigod_meta_list`, `MetaSummary`), §3.1 and §3.2 (Event, hub types), §5.1 (CharacterSheet), §10 (episode folder, `world_final.json`, `exports/wiki/`); `aigod.memory.bible.store.BibleStore` (`list_sections`, `read_section`), `aigod.lore.books.store.BookStore` (`list`, `read`), `aigod.stats.reader.StatsReader` (`series`, `latest`, `top`) and `aigod.stats.snapshot` (copy rules), `aigod.studio.characters.store.CharacterStore`, `aigod.core.episode.Episode`, `aigod.core.commands._support` and `core/commands/timelapse.py` (CLI pattern), `aigod.core.episode.JsonlReader` (JSONL reading rules, HANDOFF §9), `aigod.memory.journal.service` (shutdown hook pattern) |

**Objective.** After an episode, build a static HTML wiki of the world that opens from a folder with no server: one page per kingdom, god, war, religion, notable unit and book, plus a timeline and charts.

**Write scope**: `hub/src/aigod/lore/wiki/**` (new package), `hub/src/aigod/core/commands/wiki.py`, `hub/tests/lore/wiki/**`. Not `hub/src/aigod/lore/__init__.py`.

**Decisions (Opus refine; CONTRACTS §10 updated)**
- **End-of-episode snapshot.** The game state is read once, at the end, into `episodes/<id>/world_final.json` = `{taken_wall, year, metas: {<MetaType>: [MetaSummary]}}` (every `aigod_meta_list` type, paged with `limit=100`, at most 500 per type, `has_more` dropped; a failing type is logged and stored as `[]`). Two writers, one file (atomic write): (a) `lore/wiki/service.py` registers a shutdown hook that takes it best-effort (20 s total bound; skipped silently with a log line when the bridge is down); (b) `aigod wiki snapshot <episode>` takes it on demand from the live bridge. The build never calls the bridge.
- **CLI**: `aigod wiki snapshot <episode>` and `aigod wiki build <episode> [--out DIR] [--dry-run]` (new `wiki` command; `aigod export` does not exist, so no `--wiki` flag). `<episode>` is an id or folder, resolved like the other episode commands. Default output `episodes/<id>/exports/wiki/` (replaced atomically: build into a temp sibling folder, then swap).
- **Without `world_final.json`** the build still works: kingdom, religion and war pages come from events only, and the index shows "no world snapshot".
- **Wars** are pairs of `diplomacy_war_started` / `diplomacy_war_ended` (and `total_war_started`) events, matched by their `kingdom_ids`; an unmatched start is "ongoing at year N". **Notable units**: actor ids from events with importance ≥ 60, plus champions (`champion_named`), book authors and kings (`king_new`); ranked by summed event importance; top 50.
- **Limits**: at most 200 kingdom pages, 100 religion pages, 200 war pages, 50 unit pages, all books (books are already bounded), timeline at most 2000 events of importance ≥ 40 (newest kept, oldest dropped with a note).
- **Charts**: inline SVG line charts from `StatsReader.series` on a snapshot copy (population and the chosen kingdom fields per kingdom page; a world population chart on the index). No JS, no external assets. Follow the `dataviz` skill rules: one hue per series, labelled axes, a text fallback table under each chart. When `stats.s3db` is missing or unreadable, charts are skipped with a note.
- **HTML**: plain string templates with `html.escape` on every value from the game, the gods or the books; book text rendered as preformatted text (never as markup). One shared `wiki.css` file. Pages link to each other with relative links by id (`kingdom-12.html`, `god-ignis.html`, `war-3.html`, `religion-4.html`, `unit-5531.html`, `book-7.html`); an id with no page renders as plain text.

**Spec**
1. `lore/wiki/snapshot.py`: `async take_world_final(bridge, episode) -> Path` per the decision above.
2. `lore/wiki/model.py`: load the episode (events via the JSONL rules, `episode.json`, `rules.json` champions and prophecies, `world_final.json` if present), the bible sections, the books, the character sheets; build a plain in-memory `WikiData` (no I/O after loading).
3. `lore/wiki/render.py`: pure functions `WikiData -> {relative_path: html}`; `lore/wiki/charts.py`: pure SVG line chart builder.
4. `lore/wiki/build.py`: `build_wiki(episode, out_dir, stats_path?) -> BuildReport {pages, skipped, warnings}`; writes atomically.
5. `lore/wiki/service.py` (`PRIORITY = 80`): the shutdown hook.
6. `core/commands/wiki.py`: the two subcommands; `--dry-run` prints the page list and counts and writes nothing; exit 0 on success, 1 on an unknown episode or a failed build (message on stderr).

**Acceptance** (each a test; fixture episodes built in `tmp_path`; fake bridge; no game)
- snapshot: pages through every type, caps at 500, a failing type stored as `[]`, atomic write, the shutdown hook's 20 s bound (patched clock), bridge down → logged, no file.
- model: war pairing (ended, ongoing, total war), notable unit ranking and the cap of 50, limits and the timeline cap note, works without `world_final.json` and without `stats.s3db`.
- render: golden HTML for one small kingdom page and the index (stable ordering); escaping (a name `<script>` and `&` render inert; book text with `<b>` shows literally); every internal link points to a generated page or is plain text (a link check over the whole output); charts are valid SVG (parse with `xml.etree`) with a fallback table.
- CLI: `build --dry-run` writes nothing; `build` creates `index.html`, `wiki.css` and the pages; unknown episode exit 1; rebuild replaces the folder atomically.
- `make check` passes.

**Commands**: `cd hub && uv run pytest -q tests/lore/wiki`; `make check`.

**Live check (human)**: after a played episode, `uv run aigod wiki build <episode>`, open `exports/wiki/index.html` from the file system, follow links from a kingdom to its wars and its god, and check the charts look right.

---

## v01-benchmark — Model benchmark

| Field | Value |
|---|---|
| Phase | 5 |
| Role · depth | implementation · 4 |
| Target | Codex · gpt-6.2-sol (high) |
| Depends on | h14-runner, r05-scenarios (both merged; h11-snapshots indirectly through the scenario's `load_world`) |
| Read | CONTRACTS.md §3.2 (`objective_progress`, `prophecy_resolved`, `runner_stopped`), §4.1 (ActionRecord), §4.2 (ManaEntry), §9.2 (`gods.toml`, `runner`), §9.3 (`[tool_tiers]`, power tiers), §9.5 (`models.toml`), §9.6 (`bench.toml`), §10 (episode folder, `scoreboard.json`, `runner_usage.jsonl`, `data/bench/`); `hub/src/aigod/core/commands/scenario.py` (`aigod scenario run`, `--slug`, `--dry-run`, `--config-dir`), `aigod.rules.scenarios.manager` (when `finished` turns true; the hub keeps running), `aigod.runner.service` (model checks, placeholders refused), `aigod.core.config` (config dir search, `load_gods`), `aigod.mana.pricing` (tier of a tool), `aigod.core.episode.JsonlReader` |

**Objective.** Run the same scenario with different LLMs as the gods and compare them on score, cost and behavior.

**Write scope**: `hub/src/aigod/bench/**` (`__init__.py` exists), `hub/src/aigod/core/commands/bench.py`, `hub/tests/bench/**`, `config/bench.example.toml`.

**Decisions (Opus refine; CONTRACTS §9.6 and §10 updated)**
- **One run = one `aigod scenario run` subprocess** (`sys.executable -m aigod scenario run <scenario> --config-dir <run_cfg> --slug <slug>`), so every run starts from a fresh hub and a fresh world built by the scenario (`generate_world` or `load_world` of a save). The bench never talks to the game itself.
- **Per-run config dir**: a temp copy of the base config dir (`--config-dir` or the search order) with `gods.toml` rewritten so each seated god's `runner.routine_model` and `runner.major_model` are the assigned model (a seat value is a model id string, or `{routine, major}`), `runner.enabled = true`. Gods not in `[seats]` are copied unchanged. Every model must exist in `models.toml` and must not be a placeholder (`CHOOSE_MODEL`); checked before the first run (`BAD_ARGS`).
- **End of a run**: poll `episodes/<slug>/exports/scoreboard.json` every 5 s; stop when `finished` is true, when `max_wall_s` passes, or when the subprocess exits on its own. Stop gracefully (Windows: start with `CREATE_NEW_PROCESS_GROUP` and send `CTRL_BREAK_EVENT`; POSIX: `SIGINT`), wait 30 s, then kill. `exit_reason`: `finished | timeout | exited | killed`.
- **Repeatability**: WorldBox is not deterministic, so the bench repeats and reports the spread (mean, min, max, standard deviation; n shown). Seeds are recorded only (the game cannot apply one, see r05). **Seat rotation**: with `rotate = true` the model list is rotated across the seats so each model plays each seat once per round; `runs = repeats × seats` when rotating, else `repeats`.
- **Copied per run** to `data/bench/<bench_id>-<UTC stamp>/<n>/`: `scoreboard.json`, `decisions.jsonl`, `mana.jsonl`, `runner_usage.jsonl`, the rules events from `events.jsonl` (`prophecy_*`, `objective_progress`, `runner_stopped`) as `events.jsonl`, and `run.json` = `{n, seats: {god_id: {routine, major}}, episode_id, slug, started_wall, ended_wall, exit_reason, finished}`. The bench folder also gets `bench.json` (the parsed bench file plus the run plan).
- **Report** (`aigod bench report <run_dir>`): `summary.json` and a static `report.html` (inline SVG, no JS, no external assets; `dataviz` skill rules; a text table under each chart). Per model (pooled over seats) and per model × seat: objective points and rank (spread as above), USD (sum of `usd_delta` from `runner_usage.jsonl`), tool calls and errors (ActionRecords with `via = runner`; errors = `ok false`, broken down by `error_code`), actions per tier (each acting call's tool mapped to its tier via `[tool_tiers]` / power tiers in `balance.toml`; unknown → `other`), prophecy hit rate (`fulfilled / resolved`, n shown), `runner_stopped` reasons. Runs with `exit_reason` other than `finished` are listed and excluded from score stats (but their cost counts).
- **Benchmark entry** (answer to the builder, 2026-12-05): the unit compared is the seat's model pair. A seat whose routine and major models are the same is labelled with that model id; otherwise with `"<routine>+<major>"`. All of a seat's outcomes (points, rank, prophecies, tool calls, errors, tiers, USD) count toward that one entry; never split them between the two models. Rotation rotates whole entries across seats.
- **Cost safety**: before launching, the plan prints the total worst-case spend (sum of `budget_usd` of the seated gods × runs) and the CLI requires `--yes` unless `--dry-run`. A run that exceeds `max_wall_s` is stopped; the per-god `budget_usd` and the episode cap stay enforced by h14.

**Spec**
1. `bench/config.py`: the `bench.toml` model (CONTRACTS §9.6) and validation.
2. `bench/plan.py`: pure: seats × models × repeats → the ordered run list (rotation), per-run gods.toml text.
3. `bench/runner.py`: `BenchRunner` with an injectable `launch(cmd, cwd, env) -> Process-like` and clock/sleep, so tests never start a real hub; the stop sequence; copying outputs; resuming: a run folder with `run.json` is skipped on rerun (`--resume`).
4. `bench/report.py` + `bench/charts.py`: pure aggregation and HTML/SVG rendering.
5. `core/commands/bench.py`: `aigod bench run <bench.toml> [--config-dir] [--dry-run] [--yes] [--resume DIR]` and `aigod bench report <run_dir>`; exit 0 on success, 1 on a validation error or when every run failed.
6. `config/bench.example.toml`: two seats, two placeholder models, `repeats = 2`, `rotate = true`, `max_wall_s = 3600`.

**Acceptance** (each a test; a fake launcher that writes a scoreboard after N polls; no game, no LLM)
- config: bad model id / placeholder / missing models.toml / unknown seat god → `BAD_ARGS` before any launch.
- plan: rotation gives each model each seat once per round; run count; gods.toml rewrite keeps unseated gods byte-identical.
- runner: finish by scoreboard, by timeout (graceful stop then kill, patched clock), by early exit; outputs copied; `run.json` contents; `--resume` skips finished runs; a crashing run does not stop the bench; the graceful-stop call uses the right mechanism per OS (patched `os.name`).
- report: golden `summary.json` for a fixture with 2 models × 2 seats × 2 repeats; excluded runs; tier mapping; prophecy hit rate with n; USD sums with decimal strings; `report.html` is valid (parse the SVG with `xml.etree`), escapes model ids.
- CLI: `--dry-run` prints the plan and the worst-case spend and launches nothing; without `--yes` it refuses; `report` on an empty dir exits 1.
- `make check` passes.

**Commands**: `cd hub && uv run pytest -q tests/bench`; `make check`.

**Live check (human; needs DECISIONS O-03 real models and keys)**: a 2-seat bench with `repeats = 1`, `rotate = true` on a short scenario: both runs finish, `report.html` shows both models in both seats, and the costs match the provider dashboards.

---
