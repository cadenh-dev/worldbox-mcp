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

## o04-charts — Stat chart overlay

| Field | Value |
|---|---|
| Phase | 3 |
| Role · depth | implementation · 3 |
| Target | Antigravity · Gemini 4 Hydrogen (thought_level=high) |
| Depends on | o01-overlay-server, h12-stats-reader |
| Read | CONTRACTS.md §5.3, §8.2 (`show_chart` row), §8.3, §11 (`chart`, `clear`); this epic's context |

**Objective.** Animated line charts (SVG drawn by hand, no chart library) of kingdom populations or war deaths over years, shown for a few seconds on stream.

**Write scope**: `hub/src/aigod/overlay/charts/**` (package), `hub/src/aigod/tools/charts.py`, `overlay/overlay/components/charts.js`, `overlay/overlay/components/charts.css`, `hub/tests/overlay/charts/**`.

**Spec**
1. Tool `show_chart(meta, ids, field, from_year=None, to_year=None, title=None, duration_s=8.0)` in `tools/charts.py` (`register(registry)`, group `history` (it reads h12 stats; no new group in `ROLE_GROUPS`) with explicit `roles` director, narrator, human; not acting, free). `ids`: 1..5 distinct ints. `duration_s`: 3..20. `title`: 1..60 chars; default `"<Field> of <meta>s"` with `_` replaced by spaces and the first letter upper-cased.
2. `charts/core.py`: `build_chart(reader, meta, ids, field, from_year, to_year, names) -> ChartMessage`. Series data from h12 `StatsReader.series` (the `stats_reader` port; read in a worker thread like `tools/history.py`); max 200 points per series as the reader returns them. A series with no points is left out; when all are empty → `NOT_FOUND` "no stats for that field and span". Reader errors pass through (`BAD_ARGS`, `NOT_FOUND`); no `stats_reader` port → `NOT_FOUND` "stats database not available". `chart_id` = `chart-<n>` (counter per hub run).
3. Colors (dataviz rules: categorical identity, fixed order, never cycled; validated dark steps for up to 5 adjacent line series): series *i* in the order of `ids` gets slot *i* of `#3987e5`, `#d95926`, `#199e70`, `#c98500`, `#d55181`. Color follows the entity within a call: the order of `ids` decides, not the value rank.
4. Series names: for meta `Kingdom`, the kingdom name from the bridge (the command the observe tools use to read a kingdom; one call per id, run concurrently); any error or other metas → `"<Meta> <id>"`. Names are cut to 24 chars.
5. The tool sends the message to `overlay_sink` (missing port → `NOT_FOUND` "overlay not available"), and when the `cue_log` port exists adds an `overlay` cue (CONTRACTS 5.3: `start_rec` now, `end_rec` = start + `duration_s` when the clock has a `rec_time`, `text` = title, `params = {chart_id, meta, field, ids}`). Returns a small result: `{chart_id, title, series:[{name, color_hex, points: <count>, first_year, last_year}]}`. Never return the points.
6. `charts.js` (`export function mount(layer, ws)`; do not edit `main.js`, `index.html`, `ws.js`): on `chart`, draw an SVG panel in the upper-right area (about 720×405 at 1920×1080; must not cover o02 heads, o03 captions or the o05 ticker band) on a dark panel `#1a1a19` at 90 % opacity with 12 px corner radius. Inks: title `#f0efec`, labels `#c3c2b7`, axis and tick text `#898781`, gridlines `#2c2c2a` hairlines, baseline `#383835`. One y-axis only, starting at 0, 4 to 5 "nice" ticks with compact numbers (1.2k, 3.4M); x-axis years, 4 to 6 ticks. Lines 2 px, round joins; no markers except an 8 px dot at each series' last point. Legend row under the title (swatch + name, text in ink color, never in the series color); with ≤ 4 series also a direct label (name) at each line end, nudged apart so labels do not overlap. A single series: no legend, the title names it. Draw-in animation with `stroke-dasharray`/`stroke-dashoffset` over 1.2 s, fade in 0.3 s, hold, fade out 0.4 s at `duration_s`. A new `chart` replaces the current one; `clear` with `what: chart` or `all` hides it. All text via `textContent` or SVG text nodes, never `innerHTML` with data. No hover layer: this is a non-interactive video overlay.
7. Pure JS helpers (nice ticks, compact number format, label de-overlap) live in `charts.js` as exported functions so a later browser test can import them.

**Acceptance**
- `core.py` tests with a fake stats reader: colors by `ids` order, empty series dropped, all empty → `NOT_FOUND`, 6 ids or duplicates → `BAD_ARGS`, default title text, name fallback on a bridge error, names cut to 24.
- Tool test with the fake bridge, a list overlay sink and a cue log: one `chart` message that validates as `ChartMessage`, one `overlay` cue with the params, a small result without points; missing `stats_reader` and missing `overlay_sink` errors; roles (god is refused with `FORBIDDEN_ROLE`).
- Manual: fake hub replay or a hand-sent `chart` message shows the panel, draw-in, legend and end labels (browser or OBS look; note it in the report).
- `make check` passes.

**Commands**: `cd hub && uv run pytest -q tests/overlay/charts`; `make check`.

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

## o06-dashboard — Control dashboard

| Field | Value |
|---|---|
| Phase | 5 |
| Role · depth | implementation · 3 |
| Target | Antigravity · Gemini 4 Hydrogen (thought_level=high) |
| Depends on | o01-overlay-server, h10-decision-log, h06-mana, h02-god-registry (also h07 timectl, c01 character sheets) |
| Read | CONTRACTS.md §3.1, §4.1, §9.4 (`AIGOD_DASHBOARD_TOKEN`), §11 (`god_state`, hello `page: "dashboard"`), §12 (all rows, incl. the o06 additions); `aigod.contracts.api` (ApiState, ApiGod, ApiTime, ApiEvents, ApiDecisions, ApiCosts, ControlRequest: they exist); `aigod.overlay.tokens.accepted_token`, `aigod.overlay.routes` (the `/dashboard` static mount), `core/service.py` (`http_routes`); `aigod.decisions.log.DecisionLog.costs`; `aigod.timectl.arbiter.TimeArbiter` (`pending`, `resolve`, `apply_direct`; port `timectl`); `aigod.gods.registry.GodRegistry` (`identities`, `is_enabled`, `disable`, `enable`, `human_identity`); `aigod.mana` (port `mana_ledger`: balance); `aigod.studio.characters.store.CharacterStore`; o07's `hub/src/aigod/overlay/tree/route.py` (error JSON and token pattern) |

**Objective.** A local page to watch and control an episode: gods, time controls, live events, decisions, costs and the time-request queue. Backend `/api/*` (§12) plus the page in `overlay/dashboard/`.

**Write scope**: `hub/src/aigod/api/**` (new package: routes + service), `overlay/dashboard/**`, `hub/tests/api/**`, and one scoped exception: `hub/src/aigod/contracts/api.py` **only** to add `ApiGod.enabled` and the `ApiTimeRequest(s)` models below, with `hub/schemas/**` and `hub/tests/fixtures/contracts/**` regenerated (`make schemas`). Not `/api/human/act` (r07), not `overlay/shared/**`, not `overlay/routes.py`.

**Decisions (Opus refine; CONTRACTS §12 updated)**
- Auth: `Authorization: Bearer <AIGOD_DASHBOARD_TOKEN>` only (the overlay token is refused), checked with `accepted_token(…, page=dashboard)`. No token configured → every `/api` route answers 503 `{error: {code: "UNAUTHORIZED", message: "AIGOD_DASHBOARD_TOKEN is not set"}}`. Errors are JSON `{error: {code, message}}`: 400 `BAD_ARGS`, 401 `UNAUTHORIZED`, 404 `NOT_FOUND`, 409 `GAME_REJECTED`, 503 `BRIDGE_UNAVAILABLE`, 500 otherwise.
- `ApiGod` gains `enabled: bool = True` (the dashboard shows revive only for disabled gods). New route `GET /api/time_requests` → `{requests: [{request_id, god_id, action, speed_id?, reason?, wall_time}]}` (oldest first, from `timectl.pending()`).
- No snapshots panel here (§12 has no snapshot route; a later WP can add one with h11's tool).
- Paging for events and decisions reads the JSONL files (`events.jsonl`, `decisions.jsonl`) with `JsonlReader` in a worker thread: records with `seq > after`, oldest first, `limit` of them, `has_more` when more exist. Do not use `DecisionLog.query` for paging (it returns the newest `limit`).

**Spec**
1. `api/routes.py` + `api/service.py` (`PRIORITY = 22`, appends the routes to `http_routes`): `GET /api/state` (gods: every identity from the registry incl. disabled, with `enabled`; `name` and `color_hex` from the character sheet, else the god id and `#888888`; `mana`/`mana_max` from the ledger, 0 for roles without mana; `patron_kingdom_id`; `time`: from `aigod_world_time` plus the timectl state, and when the bridge fails the last known year from the newest event with year 0 = unknown and `paused` false; `episode`: `episode.json`), `GET /api/events`, `GET /api/decisions` (both `after` ≥ 0, `limit` 1..500, validated with `AfterQuery`), `GET /api/costs` (`DecisionLog.costs()` per god → `usd`, `tokens_in`, `tokens_out` (0 when absent) and `budget_usd` from the god's `runner.budget_usd`), `GET /api/time_requests`, `POST /api/control` (validated with `ControlRequest`): `pause`/`resume`/`speed` → `timectl.apply_direct(action, speed_id, by="human")`; `kill_god`/`revive_god` → `registry.disable`/`enable` (unknown god 404; the human cannot be killed: 400); `approve`/`reject` → `timectl.resolve(request_id, approve, by="human")` (unknown 404). Returns `{ok: true, result?}`.
2. Page `overlay/dashboard/index.html`, `dashboard.js`, `dashboard.css` (plain ES modules, no external requests, readable dark theme, works at 1280 px wide and up). Token from `?token=` moved to `sessionStorage` and removed from the URL; every fetch sends the Bearer header; 401 shows a token prompt (never echoes the token). Panels: gods (portrait from the `god_state` websocket message via `overlay/shared/ws.js` with `page: "dashboard"`, name, role, mana bar, enabled state, last 5 actions from `/api/decisions` filtered client-side, kill/revive buttons with a confirm), time (year, paused, speed select with the 10 upstream speed ids, pause/resume), time-request queue with approve/reject, live event feed (from the websocket `event` messages, newest first, at most 200 kept; filters: min importance, type substring, god), cost table with budget bars. REST polling every 2 s for state, costs and time requests; pause polling while the tab is hidden.

**Acceptance** (each a test; Starlette TestClient, fake bridge, temp config folders with `write_test_importance`)
- Auth: no token configured → 503; missing or wrong token → 401; the overlay token → 401; the dashboard token → 200.
- `/api/state` contents incl. a disabled god, sheet name/color fallback, mana 0 for a narrator, the time fallback when the bridge fails.
- `/api/events` and `/api/decisions` paging (`after`, `limit`, `has_more`, bounds 400), oldest first.
- `/api/costs` sums and `budget_usd`; `/api/time_requests` lists a pending request.
- `/api/control`: each action calls the right port with `by="human"`; unknown god / request 404; killing the human 400; bad body 400.
- Contract: `ApiGod.enabled` and the time-request models validate; schemas and fixtures regenerated and the contract tests pass.
- Static: `GET /dashboard/` serves `index.html`; `dashboard.js` and `dashboard.css` are served.
- `make check` passes.

**Commands**: `cd hub && uv run pytest -q tests/api`; `make schemas`; `make check`.

**Live check (human)**: open `http://127.0.0.1:8730/dashboard/?token=…` during an episode: gods and mana update, pause/resume and speed work, a god's time request can be approved, kill and revive a god.

---

**From x04 (2026-12-04)**: get the human identity from `GodRegistry.by_token(dashboard token)` or `GodRegistry.human_identity()`; never build a `GodIdentity` for the human yourself (the pipeline compares by identity).

## o07-family-tree — Dynasty tree page

| Field | Value |
|---|---|
| Phase | 5 |
| Role · depth | implementation · 3 |
| Target | Antigravity · Gemini 4 Hydrogen (thought_level=high) |
| Depends on | g08-meta-reads, o01-overlay-server |
| Read | CONTRACTS.md §2.7 (`aigod_family_tree`, `aigod_meta_get` kingdom `extra.king_id`), §11 (hello `page: "tree"`), §12 (new `/api/family_tree` row); `hub/src/aigod/overlay/routes.py` (the `/tree` static mount), `overlay/tokens.py` (`accepted_token`), `core/service.py` (`http_routes`), `overlay/shared/ws.js`; the fake handler `hub/tests/fakes/handlers/aigod_metaobjects.py` |

**Objective.** A page that draws a royal family tree as an animated SVG (generations as rows), highlighting kings and living members, for an OBS B-roll scene.

**Write scope**: `hub/src/aigod/overlay/tree/**` (new package: route + service), `overlay/tree/**` (the page; the `/tree` static mount already exists), `hub/tests/overlay/tree/**`. Not `overlay/routes.py`, not `overlay/shared/**`.

**Decisions (Opus refine; CONTRACTS §12 updated)**
- Route `GET /api/family_tree?actor_id=&kingdom_id=&up=&down=`, bearer = dashboard token or overlay token (`Authorization: Bearer …`, or `?token=` for an OBS browser source). Exactly one of `actor_id` or `kingdom_id`; `kingdom_id` resolves to that kingdom's king (`aigod_meta_get` `extra.king_id`; no king → 404 with a JSON error). `up` 0..6 (default 3), `down` 0..4 (default 2). Returns the bridge's `{nodes, edges}` plus `{root_id, kingdom_id?}`. Bridge errors map to JSON `{error: {code, message}}` with 400 (`BAD_ARGS`, `OUT_OF_BOUNDS`), 404 (`NOT_FOUND`, unknown actor), 503 (bridge unavailable), 502 otherwise. Responses cached 10 s per query.
- The page needs no websocket: it fetches once and refreshes every 30 s (`?refresh=` seconds, 0 = never).

**Spec**
1. `hub/src/aigod/overlay/tree/route.py` (route factory) and `service.py` (`PRIORITY = 21`, after the overlay service; appends the route to `http_routes`; needs the `bridge` port). Token check with `accepted_token` for page `tree` (dashboard or overlay token); missing or wrong token → 401 JSON. Arguments validated (types and ranges) → 400 JSON.
2. `hub/src/aigod/overlay/tree/layout.py` (pure, mirrored in JS): generations from the edges (root = 0, parents negative, children positive); within a row order by parent position, then actor id; x spacing 220 px, y spacing 160 px; returns positions used by tests. The page has the same algorithm in `overlay/tree/layout.js` (an ES module). JS is not run in tests: the Python copy pins the rules, and the reviewer checks that the JS follows them.
3. Page `overlay/tree/index.html` + `tree.js` + `tree.css` + `layout.js`: URL `?token=&actor_id=|kingdom_id=&up=&down=&refresh=`. 1920×1080, transparent background, scaled with CSS `transform` for other sizes. SVG: nodes as rounded cards (name; a crown mark for `is_king`; living members full color, dead greyed with a † mark), edges as elbow lines parent→child. Entry animation: rows fade in top to bottom (CSS keyframes, 150 ms stagger); on refresh, new nodes fade in and removed ones fade out. Fonts from `overlay/shared/fonts/` if present, else system sans-serif; no external requests. Error state: a small centered message (no token, 401, 404) that never shows the token.
4. Up to 80 nodes drawn; beyond that, keep the nodes closest to the root by generation and show "+N more".

**Acceptance** (each a test; fake bridge; Starlette test client)
- Route: actor_id path; kingdom_id → king; kingdom without king → 404; both/neither id → 400; range errors; bridge error mapping; 401 without or with a wrong token, 200 with either token type and with `?token=`; cache hit within 10 s makes no second bridge call.
- Layout: generations for a 3-generation fixture with two parents per child; row order; positions; the 80-node cut keeps the nearest generations.
- Static: `GET /tree/` serves `index.html`, and `tree.js`, `layout.js`, `tree.css` exist (served 200).
- `make check` passes (E2 tests rule for config folders).

**Commands**: `cd hub && uv run pytest -q tests/overlay/tree`; `make check`.

**Live check (human)**: open `http://127.0.0.1:8730/tree/?token=…&kingdom_id=<id>` in a browser or OBS: the tree draws, kings and the living are marked, and it animates in.
