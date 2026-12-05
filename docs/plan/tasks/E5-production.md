# E5 — Recording and video production (Python)

## Epic context

Recording model: DECISIONS D-04 and ARCHITECTURE.md §6. OBS records the whole episode. The hub keeps one episode clock; every cue carries `rec_time`. After the episode, exporters build edits from `cues.jsonl`, `events.jsonl`, `exports/highlights.json` and the audio stems.

External tools: OBS (obs-websocket v5), ffmpeg (system binary; check with `shutil.which("ffmpeg")` and skip tests if missing), OpenTimelineIO (extra `video`), DaVinci Resolve (scripting API; the user's Resolve is Studio 21). Agents never start these programs; tests use fakes.

Phase 2 WPs (p01, p02, p12) are fully specified. Phase 3+ WPs are **needs-refine**.

---

## p01-cue-clock — Episode clock and cue log

| Field | Value |
|---|---|
| Phase | 2 |
| Role · depth | implementation · 3 |
| Target | Mistral Vibe · GLM 5.3 (thinking=max) |
| Depends on | h01-hub-skeleton |
| Read | CONTRACTS.md §5.3, §7 (Clock), §10; DECISIONS D-04, D-15 |

**Objective.** Keep one recording clock for the episode and log every production cue with `rec_time`.

**Write scope**: `hub/src/aigod/studio/cues/**`, `hub/tests/studio/cues/**`.

**Spec**
1. `clock.py`: `EpisodeClock` (implements `Clock`, replaces h01's `SystemClock` via `service.py` with a higher PRIORITY number so it is provided later and overrides): `start_recording(at_wall: datetime)`, `stop_recording()`, `rec_time()` = monotonic seconds since start (None when not recording); persists `recording.started_wall` in `episode.json`; supports pause segments if OBS pauses (`pause()`/`resume()` subtract paused time).
2. `log.py`: `CueLog.add(kind, start_rec=None (= now), end_rec=None, **fields) -> Cue` (ids `c000001`…), `close(cue_id, end_rec=None)`, writes `cues.jsonl` (append, then a final `cues.closed.jsonl` rewrite at episode end with all end times filled).
3. Chapters: subscribe to the event bus; for events with importance ≥ 80 add a `chapter` cue with the event text (max one per 60 s of recording).
4. Provide `cue_log` and `clock` ports.

**Acceptance**: clock tests with a fake monotonic source (start, pause, resume); cue ids; chapter rate limit; closed file has no open cues.

---

**Decisions after Gate 2 (2026-12-04)**: the cue service runs at `PRIORITY = 1` (after core, before the bridge) so every service sees the recording clock; consumers still look the clock up lazily. `start_recording` after a stop raises `BAD_ARGS` (one recording segment per episode). `stop_recording()` returns the final rec time and `finish()` falls back to it. Atomic file writes use a unique temp name in the same folder and retry `os.replace` on Windows sharing errors.

## p02-obs — OBS control

| Field | Value |
|---|---|
| Phase | 2 |
| Role · depth | implementation · 3 |
| Target | Cursor · Grok 4.7 (reasoning_effort=high) |
| Depends on | p01-cue-clock |
| Read | CONTRACTS.md §7 (ObsPort), §9.1 `[obs]`, §10 |
| Extras | `obs` (tests must not need it) |

**Objective.** Start and stop OBS recording with the episode, sync the clock, switch scenes and mark chapters.

**Write scope**: `hub/src/aigod/studio/obs/**`, `hub/src/aigod/core/commands/record.py`, `hub/tests/studio/obs/**`.

**Spec**
1. `ObsController` (implements `ObsPort`) over obs-websocket v5 (`obsws-python`): connect with `OBS_PASSWORD`; `start_record()` → on the `RecordStateChanged` "started" event call `clock.start_recording(now)`; `stop_record()` returns the output file path and stores it in `episode.json.recording.file`; `set_scene(name)`; `record_status()`.
2. Chapter markers: if OBS supports `CreateRecordChapter` (OBS 30.2+ with Hybrid MP4), call it on `chapter` cues; otherwise only the cue log has them.
3. Scene presets from hub.toml `[obs.scenes]` (`main`, `map`, `credits`); tool `set_scene` for director/human (in `tools/` is out of scope here: expose a function; p12 wires the tool).
4. CLI `aigod record start|stop|status`.
5. `FakeObs` in `hub/tests/fakes/fake_obs.py` (this WP owns that file).

**Acceptance**: with `FakeObs`: clock starts on the started event, not on the request; stop stores the file path; chapter calls only when supported.

---

**From p01 (2026-12-04)**: call `end = clock.stop_recording()` then `cue_log.finish(end)` (or `finish()` with no argument, which uses the stored final time). p02 owns recovery after a hub restart mid-recording: rebuild the recording clock from `recording.started_wall` in `episode.json`, or mark the recording as interrupted. Write `episode.json` only through h01's `Episode` API.

## p12-director — Director behaviors and camera tools

| Field | Value |
|---|---|
| Phase | 2 |
| Role · depth | implementation · 3 |
| Target | Cursor · Grok 4.7 (reasoning_effort=high) |
| Depends on | g10-camera-director, g11-ui-layers, h08-event-bus, p01-cue-clock |
| Read | CONTRACTS.md §2.9, §2.10, §3, §5.3, §8.2 (camera row); DECISIONS D-11 |

**Objective.** Give the director role camera tools, and an automatic mode that flies the camera to important events.

**Write scope**: `hub/src/aigod/director/**`, `hub/src/aigod/tools/camera.py`, `hub/tests/director/**`.

**Spec**
1. Tools (director, human): `camera_move(x, y, zoom?, duration_s?)`, `camera_follow(actor_id)`, `camera_fit()`, `ui_clean(on)`, `set_scene(name)` (if p02 present). Each logs a `camera` cue.
2. Auto-director (on unless a director god is connected and has acted in the last 120 s): subscribes to events with importance ≥ 60 and `x`/`y`; picks at most one target per 12 s; prefers higher importance, then recency; glides there (2.5 s, zoom by event type table in `director/shots.py`), holds 8 s, then returns to a wide shot after 30 s of no events. Speech with `focus` gets priority for the length of the line.
3. Never move the camera while a human has moved it in the last 10 s (read `aigod_camera_get.moving` and position changes not caused by us).
4. Publish director decisions as `camera` cues only (no events).

**Acceptance**: auto-director picks the right target from a scripted event stream (`FixedClock`); hold and cooldown timing; human-override backoff.

---

**From g11 (2026-12-04)**: camera follow clears the clean plate; re-apply `main_hidden` after a follow when it was set (CONTRACTS 2.10). Re-apply it through g11's `UiState.SetMainHidden(true)` (C#) or `aigod_ui_set {main_hidden: true}` (hub), never by writing `Config.ui_main_hidden` directly: g11's clean-plate flag would stay off and the unhide button would come back.

## p03-subtitles — SRT/VTT export

| Field | Value |
|---|---|
| Phase | 3 |
| Role · depth | implementation · 2 |
| Target | Mistral Vibe · Mistral Large 4 (thinking=high) |
| Depends on | p01-cue-clock (c04 writes the speech cues; c01 has the names) |
| Read | CONTRACTS.md §5.1, §5.3 (Cue), §10 (episode folder) |

**Objective.** Export speech cues as `.srt` and `.vtt`, with speaker names, split at 42 chars × 2 lines, min 1 s per subtitle.

**Write scope**: `hub/src/aigod/studio/subtitles/**` (`__init__.py` exists), `hub/src/aigod/core/commands/subtitles.py`, `hub/tests/studio/subtitles/**`. (Decision: each exporter has its own CLI command so WPs do not share one file: `aigod subtitles` here; p04 and p06 add their own.)

**Spec**
1. Input: `cues.closed.jsonl` when it exists, else `cues.jsonl` (read with `aigod.core.episode.JsonlReader`). Only `kind == speech` cues with non-empty `text`, sorted by `start_rec` then `cue_id`. A cue without `end_rec` lasts `max(MIN_S, 0.06 s × len(text))`. Times are `rec_time` seconds = video time (0 = recording start).
2. Speaker: the character sheet `name` (c01 `CharacterStore` in `data_dir`), else the `god_id`, else none.
3. Splitting (pure functions in `split.py`): words wrap to lines of at most `LINE_CHARS = 42`, at most `MAX_LINES = 2` per subtitle; a longer text becomes several subtitles that share the cue's time in proportion to their characters; a single word longer than 42 is hard-split. Each subtitle lasts at least `MIN_S = 1.0`; when that would overlap the next subtitle, the next one starts later (shift, never drop), and no subtitle ends after the next one starts (keep a 0.05 s gap).
4. Writers (`srt.py`, `vtt.py`): SRT `HH:MM:SS,mmm --> HH:MM:SS,mmm`, the speaker as `Name: ` at the start of the first line of each cue's first subtitle (counted in the 42); VTT `WEBVTT` header, `HH:MM:SS.mmm`, speaker as a `<v Name>` voice tag (not counted), text escaped (`&`, `<`, `>`). UTF-8, LF line endings, written atomically to `exports/subtitles.srt` and `exports/subtitles.vtt`.
5. CLI `aigod subtitles <episode> [--format srt|vtt|both]` (default both; episode by id or folder like `aigod episode show`); prints the paths; exit 1 with a clear message on `HubError`; an episode with no speech writes valid empty files and says so.

**Acceptance** (each a test; synthetic episode folders)
- Wrap at 42 × 2; long text split across subtitles with proportional times; overlong word hard-split.
- Minimum 1 s and no overlap (shift rule, 0.05 s gap); a missing end_rec.
- SRT and VTT exact output for a fixed input (golden strings), incl. speaker prefix / voice tag and escaping.
- Speaker names from character sheets with the god_id fallback.
- `cues.closed.jsonl` preferred over `cues.jsonl`; non-speech cues ignored.
- CLI writes both files; `--format`; empty episode; unknown episode exit 1.
- `make check` passes.

**Commands**: `cd hub && uv run pytest -q tests/studio/subtitles`; `make check`.

---

**From p01 (2026-12-04)**: if the hub crashed before `finish`, `cues.closed.jsonl` does not exist; fall back to `cues.jsonl` and treat open cues as ending at the last known rec time.

## p04-timeline-export — Timeline for DaVinci Resolve (needs-refine)

| Phase 3 · implementation · 4 · Codex sol (high) · depends on p01, h13, p03 · extras `video` |
|---|

**Objective.** One command turns an episode into an editable timeline: track V1 = OBS recording, A1 = game audio, A2 = god voices (WAV stems at cue times), A3 = music/SFX (p08), subtitles track, chapter markers, highlight markers.

**Scope sketch**: `studio/timeline/**`. Build an OpenTimelineIO timeline, export `.otio` and `.fcpxml` (OTIO adapter) and `.edl` fallback. `resolve_import.py`: a Resolve scripting script (run by the user inside Resolve or via the DaVinci MCP server) that creates a project, imports media and the FCPXML, and adds markers. Option `--rough-cut`: keep only highlight ranges (+ padding) and speech.

**Refine questions**: frame rate source (read from the recording with ffprobe); Resolve Studio scripting module path on Windows.

---

**From p01 (2026-12-04)**: same crash fallback as p03: read `cues.jsonl` when `cues.closed.jsonl` is missing.

## p05-timelapse — Political map timelapse (needs-refine)

| Phase 3 · implementation · 3 · Cursor Grok 4.7 (high) · depends on g10, g11 |
|---|

**Objective.** Every N in-game years, briefly: hide UI, fit world, enable the kingdom layer, take a full-size screenshot, restore the view; then render frames to an MP4 with a year counter (ffmpeg drawtext). Frames in `images/timelapse/`. Must not disturb recording: only run while recording is paused or into a separate OBS scene, or when no recording is active (refine).

---

## p06-shorts — Vertical highlight clips (needs-refine)

| Phase 3 · implementation · 3 · Antigravity Hydrogen (high) · depends on h13, p03 |
|---|

**Objective.** Cut the top N highlights from the recording into 1080×1920 clips (crop around the highlight's screen position when known, else center; burned-in captions from speech in range; title card first 2 s) with ffmpeg. Output `exports/shorts/*.mp4` plus a `shorts.json` with titles and descriptions.

---

## p07-thumbnails — Thumbnails and map atlas

| Field | Value |
|---|---|
| Phase | 3 |
| Role · depth | implementation · 2 |
| Target | Antigravity · Gemini 4 Hydrogen (thought_level=medium) |
| Depends on | g10-camera-director, g11-ui-layers, c02-image-engine, h13-highlights |
| Read | CONTRACTS.md §2.9 (camera), §2.10 (UI), §4.1, §5.1, §5.5, §10; docs/upstream/worldbox-mcp/command-reference.md (`screenshot`) |

**Objective.** End-of-episode political map (full size, kingdom layer on, UI hidden) and a 1280×720 thumbnail composed with Pillow: best highlight screenshot + the two most active gods' portraits + a short title.

**Write scope**: `hub/src/aigod/studio/thumbnails/**` (`compose.py`, `capture.py`, `__init__.py` exists), `hub/src/aigod/core/commands/thumbnail.py`, `hub/tests/studio/thumbnails/**`.

**Spec**
1. `compose.py` (pure, no bridge): `compose_thumbnail(screenshot: bytes, gods: list[GodArt], title: str) -> bytes` returns a 1280×720 PNG. The screenshot is scaled to cover and center-cropped; a dark gradient over the bottom 40 %; up to two round portraits (about 260 px) at the bottom left and bottom right, each with a 6 px ring in the god's `color_hex`; a god without a portrait file gets a filled `color_hex` disc (CONTRACTS 5.1 fallback); the title (1..60 chars, at most 2 lines, word-wrapped, centered, white with a dark outline) between them, font from `ImageFont.load_default(size=...)` (Pillow ≥ 10.1; no font files). `GodArt = {god_id, name, color_hex, portrait_path: Path | None}`. Deterministic: the same inputs give the same bytes. Bad screenshot bytes or a decompression bomb → `BAD_ARGS` (as c02 handles it).
2. `capture.py` (async, uses the bridge port only):
   - `capture_atlas(bridge) -> bytes`: read `aigod_ui_get` and `aigod_camera_get`; set `main_hidden=true` and `layers={"kingdoms": true}`; `aigod_camera_fit_world(duration_s=0.5)`; wait `SETTLE_S` (1.0 s, a module constant the tests patch); `screenshot(max_dimension=0, format="png")`; then always restore the previous UI state (`main_hidden` and every layer) and camera (`aigod_camera_move` to the saved x, y, zoom with `duration_s=0`) in `finally`.
   - `capture_highlight(bridge, x, y) -> bytes`: same save and restore; UI hidden, all map layers off; `aigod_camera_move(x, y, duration_s=0)`; settle; `screenshot(max_dimension=1920, format="jpg")`.
   - Read the image bytes from the bridge result the way the fake bridge's `screenshot` handler returns them (look at `hub/tests/fakes/` and `aigod.bridge.client`; do not depend on unmerged h04 code). Bridge errors pass through as `HubError`.
3. Choosing content (pure helpers, tested): the best highlight is the first entry of `exports/highlights.json` that has `x` and `y` (if the file is missing, build highlights with `aigod.highlights` from `events.jsonl`); none → `NOT_FOUND` "no highlight with a place". The two most active gods: most `ok` ActionRecords in `decisions.jsonl` (ties by god_id), only ids with a character sheet or a gods.toml entry; names and colors from `CharacterStore` (c01), else the god id and a neutral grey. Title: `--title` or the highlight's `title`, cut to 60 chars on a word boundary.
4. CLI `aigod thumbnail <episode> [--title TEXT] [--no-atlas]` (module discovered by the CLI loader; do not edit cli.py): connects to the bridge from hub config like the other bridge CLI commands, captures, composes, writes `episodes/<id>/images/thumbnail.png` and (unless `--no-atlas`) `images/atlas.png` atomically. Prints the paths. Exit 1 with a clear message on `HubError`.

**Acceptance** (each a test; fake bridge and synthetic images only)
- compose: output 1280×720 PNG; deterministic bytes; portrait and color-disc fallback; 0, 1 or 2 gods; long title wraps to 2 lines and is cut; bad bytes → `BAD_ARGS`.
- capture: the exact call order and args for atlas and highlight; UI and camera restored after success and after a screenshot error (patched `SETTLE_S`).
- content: best highlight with a place; missing highlights.json builds them; most active gods and ties; `NOT_FOUND` without a placed highlight.
- CLI end to end with the fake bridge: both files written.
- `make check` passes.
- Live (LIVE_TESTS row, human): the atlas shows the whole map with kingdom colors and no UI; the thumbnail looks right.

**Commands**: `cd hub && uv run pytest -q tests/studio/thumbnails`; `make check`.

---

## p08-music-sfx — Mood music and stingers (needs-refine)

| Phase 3 · implementation · 3 · Mistral Vibe Mistral Large 4 (high) · depends on p01, h08 |
|---|

**Objective.** A mood state machine (peace, tension, war, disaster, wonder, ending) driven by events; logs `music` cues (track id per mood from a user-supplied library in `data/music/<mood>/*.ogg`) and `sfx` cues for stingers (war horn on war start, bass drop on cataclysm). Optional live playback. No music is generated or downloaded by the hub.

---

## p09-recaps — "Previously on" recaps (needs-refine)

| Phase 5 · implementation · 2 · Antigravity Hydrogen (medium) · depends on h13, c05 |
|---|

**Objective.** Write a 60–90 s recap script from the last episode's highlights and god summaries, and voice it with the narrator voice.

---

## p10-news — News segment writer (needs-refine)

| Phase 5 · implementation · 2 · Antigravity Hydrogen (medium) · depends on h08, o05 |
|---|

**Objective.** Every N in-game years, write a short "WorldBox Nightly News" bulletin from recent events, voice it with the narrator, and push headlines to the ticker.

---

## p11-interviews — Unit interviews (needs-refine)

| Phase 5 · implementation · 2 · Antigravity Hydrogen (medium) · depends on g02, c03, g12 |
|---|

**Objective.** Pick a random notable unit near a recent event, write 1–2 in-character lines from its traits, kingdom and recent events, voice them with a generic voice, and show a bubble over the unit.
