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

## l02-naming — Names that fit each language (needs-refine)

| Phase 4 · implementation · 2 · Cursor GLM 5.3 Flash (high, low-context) · depends on g08, g14 |
|---|

**Objective.** When a god renames a kingdom, city or champion, it can ask for a name that sounds like that kingdom's language.

**Scope sketch**: `lore/naming/**`, `tools/lore_naming.py`. Tool `suggest_names(kind = kingdom|city|person, kingdom_id, count ≤ 5)`. Builds a small character-level Markov model (order 2) from existing names in the same language (read through `aigod_meta_list` and `aigod_meta_get`). Falls back to a syllable table when fewer than 10 names exist. Deterministic with a seed. No LLM.

**Refine questions**: which game objects expose names per language (check g08's result).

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
