# E6 — Overlay and dashboard (web)

## Epic context

Pages in `overlay/` are plain HTML + ES modules (no bundler, no npm). The hub serves them and pushes JSON messages over `/ws` (CONTRACTS.md §11). OBS adds `http://127.0.0.1:8730/overlay/?token=…` as a 1920×1080 browser source with a transparent background.

Rules for pages:
- Transparent `body` background on overlay pages. Design for 1920×1080; scale with CSS `transform` for other sizes.
- One shared module `overlay/shared/ws.js` (o01) handles connect, hello, reconnect with backoff, and dispatch by `type`.
- No external network requests. Fonts are bundled in `overlay/shared/fonts/` (pick open-license fonts, include their license files).
- Test pages with the fake hub (`uv run aigod dev fake-hub --replay <events.jsonl>`), built by o01.
- Animations with CSS transitions/keyframes; no animation libraries.

---

## o01-overlay-server — WebSocket fan-out, static serving, fake hub

| Field | Value |
|---|---|
| Phase | 2 |
| Role · depth | implementation · 3 |
| Target | Cursor · Grok 4.7 (reasoning_effort=high) |
| Depends on | h01-hub-skeleton |
| Read | CONTRACTS.md §11, §12; ARCHITECTURE.md §2 |

**Objective.** Serve the overlay and dashboard pages and push overlay messages to them in real time.

**Write scope**: `hub/src/aigod/overlay/**`, `hub/src/aigod/core/commands/dev.py`, `overlay/shared/**`, `overlay/overlay/index.html`, `overlay/overlay/overlay.css`, `overlay/overlay/main.js`, `hub/tests/overlay/**`.

**Spec**
1. `overlay/sink.py`: `OverlayHub` implements `OverlaySink`; keeps connected pages; `send(msg)` broadcasts to pages of matching kind; keeps the last `god_state` and replays it to new pages.
2. Routes via `http_routes`: `/ws` (first message must be `hello` with a valid dashboard token or overlay token `AIGOD_OVERLAY_TOKEN`; else close 4401), `/overlay/*` and `/dashboard/*` and `/tree/*` static from `overlay/`, `/media/<episode_id>/<path>` read-only from the episode folder (path traversal blocked).
3. Bridge to the event bus: forward events with importance ≥ 40 as `event` messages; send `god_state` every 2 s if `god_registry` and `mana_ledger` exist.
4. `overlay/shared/ws.js`: `connect({page, token, handlers})`; reconnect 1 s → 10 s backoff; logs to console only.
5. `overlay/overlay/`: the empty overlay page that later WPs fill. It creates one `<div>` layer per component (`#heads`, `#captions`, `#titles`, `#ticker`, `#charts`). On load it fetches `GET /overlay/components/` (served by the hub: a JSON list of every `overlay/overlay/components/*.js` file) and imports each module, plus the `.css` file with the same name if it exists. Drop-in: o02–o05 only add their own files to `components/`; nobody edits a shared list. Each module exports `mount(layerElement, ws)`.
6. `aigod dev fake-hub --replay FILE --speed 4`: runs only the overlay server, replays an events/cues JSONL file as overlay messages (speech cues become `speak_start/end`, `god_spoke` events too), for page development without the game.

**Acceptance**: websocket auth test (bad token closed), broadcast test, `/media` traversal test, component listing test; manual: `aigod dev fake-hub` serves an empty transparent page with no console errors.

---

**From o01 Gate 1 (2026-12-04)**: overlay routes are `WebSocket /ws`, `GET /overlay/components/`, `GET /media/<episode_id>/<path>` and static mounts `/overlay`, `/dashboard`, `/tree`, `/shared` (`/shared` holds modules all pages use, e.g. `ws.js`). Overlay messages are CONTRACTS §11; tokens §9.4.

## o02-talking-heads — God portraits that talk

| Field | Value |
|---|---|
| Phase | 2 |
| Role · depth | implementation · 3 |
| Target | Antigravity · Gemini 4 Hydrogen (thought_level=high) |
| Depends on | o01-overlay-server, c02-image-engine |
| Read | CONTRACTS.md §5.1, §11 (`god_state`, `speak_start`, `speak_end`) |

**Objective.** Show each god's portrait in a corner; when a god speaks, its portrait comes forward, bounces with the voice, shows the line's emotion, and the others dim.

**Write scope**: `overlay/overlay/components/heads.js`, `overlay/overlay/components/heads.css`, `hub/src/aigod/overlay/portraits.py`, `hub/tests/overlay/test_portraits.py`.

**Spec**
1. Layout: up to 4 gods along the bottom-left; 180 px portraits in a frame colored `color_hex`; name plate with name and title; mana bar (thin, below).
2. `speak_start`: swap to the emotion image; scale 1.15; brightness 100 % for the speaker, 55 % for others; bounce: if `audio_url` is given, play it muted (`volume = 0`, OBS records the game/hub audio separately) through a WebAudio `AnalyserNode` and map RMS to a 0–8 px vertical offset; else a 3 Hz sine bounce for `duration_s`.
3. `speak_end`: return to neutral after 300 ms.
4. `portraits.py`: serves `/portraits/<god_id>/<emotion>.png` from `data/gods/` (read-only), used in `god_state.portrait_urls`.

**Acceptance**: portrait route test (missing god → 404, traversal blocked); manual with `fake-hub --replay hub/tests/fixtures/overlay/two_gods.jsonl` (create that fixture): speaker highlight and dimming work.

---

## o03-captions-titles — Subtitles, lower thirds, title cards

| Field | Value |
|---|---|
| Phase | 2 |
| Role · depth | implementation · 2 |
| Target | Antigravity · Gemini 4 Hydrogen (thought_level=medium) |
| Depends on | o01-overlay-server |
| Read | CONTRACTS.md §11 (`subtitle`, `title_card`, `speak_start`) |

**Objective.** Show the spoken line as a subtitle, and show title cards for eras and chapters.

**Write scope**: `overlay/overlay/components/captions.js`, `overlay/overlay/components/captions.css`, `overlay/overlay/components/titles.js`, `overlay/overlay/components/titles.css`, `hub/src/aigod/overlay/titles.py`, `hub/tests/overlay/test_titles.py`.

**Spec**
1. Captions: on `speak_start` show `Name: text` bottom-center, max 2 lines of 42 chars (split by words), speaker name in god color; hide on `speak_end`. `subtitle` messages show plain text for `duration_s`.
2. Title cards: `era` style (full-width band, large serif, fades 0.6 s), `chapter` (smaller, top-left), `ending`.
3. `titles.py`: subscribes to events and sends `title_card` for `age_changed` ("The Age of Chaos begins", year below) and `prophecy_declared` (god name + prophecy text, `chapter` style).

**Acceptance**: `titles.py` tests (message content for age change and prophecy); manual replay shows captions without overlap with heads.

---

## o04-charts — Stat chart overlay (needs-refine)

| Phase 3 · implementation · 3 · Antigravity Hydrogen (high) · depends on o01, h12 |
|---|

**Objective.** Animated line charts (SVG drawn by hand, no chart library) of kingdom populations or war deaths over years, shown for a few seconds. Hub side `overlay/charts.py`: tool `show_chart(meta, ids[≤5], field, from_year?)` for director/narrator builds a `chart` message from h12 series. Follow the `dataviz` skill's color and labeling rules when refining.

---

## o05-ticker — News ticker

| Field | Value |
|---|---|
| Phase | 3 |
| Role · depth | implementation · 2 |
| Target | Antigravity · Gemini 4 Hydrogen (thought_level=medium) |
| Depends on | o01-overlay-server, h08-event-bus |
| Read | CONTRACTS.md §3.1, §11 (`ticker`, `god_state`, `clear`); this epic's context |

**Objective.** A bottom ticker that scrolls the latest events with importance ≥ 50 (year, short text, god color dot), max 8 items, updated by `ticker` messages.

**Write scope**: `hub/src/aigod/overlay/ticker/**` (package: `__init__.py`, `core.py`, `service.py`), `overlay/overlay/components/ticker.js`, `overlay/overlay/components/ticker.css`, `hub/tests/overlay/ticker/**`; for the contract change only: `hub/src/aigod/contracts/overlay.py` (`TickerItem` gains `year: int | None = None` (≥ 0) and `god_id: str | None = None`; nothing else), the regenerated `hub/schemas/TickerItem.json`, `TickerMessage.json`, `OverlayMessage.json` (`uv run python -m aigod.contracts.export_schemas`; no other schema may change) and `hub/tests/fixtures/contracts/valid/TickerItem.json`.

**Spec**
1. `ticker/core.py`: `TickerState(max_items=8, min_importance=50, max_text=90)`. `add(event) -> bool` keeps events with `importance >= min_importance`, newest first (by `seq`), drops duplicates by `seq`, keeps at most 8. Item text: the event `text` trimmed to 90 characters on a word boundary with `…`. `year` from the event (0 stays 0). `god_id` = `caused_by` when it is a god id (not `"nature"`, not null). `message() -> TickerMessage`.
2. `ticker/service.py` (`PRIORITY = 21`, after the overlay service (20)): a task that subscribes to the event bus (the same way `aigod.overlay.titles.run_titles` does; skip quietly when `event_bus` or `overlay_sink` is missing) and sends a `ticker` message to `overlay_sink` after each kept event, at most once per second (coalesce bursts; always send the latest state). On a new episode the state starts empty.
3. `ticker.js` (`export function mount(layer, ws)`, o01's component loader picks it up; do not edit `main.js`, `index.html` or `ws.js`): a bottom band 1920 wide, about 56 px high, above the stage bottom edge and below the caption zone (do not overlap o03 captions). Each item: god color dot (color from the latest `god_state` by `god_id`; neutral grey when absent or unknown), `Y<year>` (omitted when 0 or absent), text. Continuous right-to-left scroll with a CSS animation; the duration grows with content width so the speed is constant (about 120 px/s). A new `ticker` message replaces the list at the next loop start, without a jump. `clear` with `what: all` hides it. Transparent background outside the band. No external requests.
4. Escape all text (`textContent`, never `innerHTML` with event text).

**Acceptance**
- `core.py` tests: importance filter, newest-first order, 8-item cap, duplicate `seq`, text trimming, `year` 0, `god_id` rules (god, `nature`, null).
- Service test with an in-memory bus and a list sink: a burst of 20 events produces at most 2 messages within one second, and the last one holds the latest 8.
- Contract tests pass with the new optional fields (old messages without them still validate).
- Manual: `uv run aigod dev fake-hub --replay hub/tests/fixtures/overlay/two_gods.jsonl` shows the ticker scrolling with colored dots (human or browser check; note it in the report).
- `make check` passes.

**Commands**: `cd hub && uv run pytest -q tests/overlay/ticker tests/contracts`; `make check`.

---

## o06-dashboard — Control dashboard (needs-refine)

| Phase 5 · implementation · 3 · Antigravity Hydrogen (high) · depends on o01, h10, h06, h02 |
|---|

**Objective.** A local web page to watch and control an episode: gods (portrait, role, mana, last 5 actions, kill/revive), time controls, live event feed with filters, cost table (tokens/USD per god, budget bars), snapshot list with "branch", and approve/reject queue for `request_time_change`. Backend: CONTRACTS.md §12 in `hub/src/aigod/api/**`. Frontend in `overlay/dashboard/`.

---

**From x04 (2026-12-04)**: get the human identity from `GodRegistry.by_token(dashboard token)` or `GodRegistry.human_identity()`; never build a `GodIdentity` for the human yourself (the pipeline compares by identity).

## o07-family-tree — Dynasty tree page (needs-refine)

| Phase 5 · implementation · 3 · Antigravity Hydrogen (high) · depends on g08, o01 |
|---|

**Objective.** A page that draws a royal family tree (from `aigod_family_tree`) as an animated SVG layout (generations as rows), highlighting kings and living members, for use as a B-roll scene in OBS. Backend route `/api/family_tree?actor_id=` proxies the bridge.
