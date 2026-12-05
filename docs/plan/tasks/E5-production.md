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

## p04-timeline-export — Timeline for DaVinci Resolve

| Field | Value |
|---|---|
| Phase | 3 |
| Role · depth | implementation · 4 |
| Target | Codex · gpt-6.2-sol (reasoningEffort=high) |
| Depends on | p01-cue-clock, h13-highlights, p03-subtitles |
| Extras | `video` (OpenTimelineIO) for the `.otio` file only |
| Read | CONTRACTS.md §5.3 (Cue), §5.5 (Highlight), §10 (episode folder, `recording`); `aigod.studio.subtitles.export.read_cues` and `cue_end_rec` (p03); `aigod.contracts.studio.Highlight` |

**Objective.** One command turns an episode into an editable timeline: V1 = OBS recording, A1 = its audio, A2 = god voices (speech WAVs at cue times), A3 = music and SFX cues, chapter markers, highlight markers; plus a Resolve script that imports it.

**Write scope**: `hub/src/aigod/studio/timeline/**` (`__init__.py` exists), `hub/src/aigod/core/commands/timeline.py`, `hub/tests/studio/timeline/**`.

**Decisions (Opus refine)**
- OpenTimelineIO ≥ 0.16 no longer ships the FCPXML and CMX3600 adapters, and we add no dependency. So the WP builds its own neutral model and writes **`.fcpxml` and `.edl` with the standard library** (`xml.etree`, plain text). Only `.otio` uses the `video` extra (imported inside the function; skipped with a printed note when missing).
- Frame rate and size come from the recording with `ffprobe` (system binary, `shutil.which`); `--fps` overrides; without ffprobe or the file, fall back to 60 fps, 1920×1080 and print a warning.
- Subtitles: OTIO and EDL have no subtitle track. The Resolve script imports `exports/subtitles.srt` (p03) into the media pool and adds it to a subtitle track when the API allows; otherwise it prints the manual step.
- Speech audio is `audio/<cue_id>.wav` (§10); `Cue.audio_path` is used when set. Music/SFX clips use `Cue.audio_path` (p08 sets it); cues without an existing file are skipped and counted.

**Spec**
1. `model.py` (pure): `TimelineModel{name, fps: Fraction, width, height, duration_frames, tracks: [Track{name, kind: video|audio, clips: [Clip{media: Path, start_frame, source_in_frame, duration_frames, name}]}], markers: [Marker{frame, duration_frames, name, note, color: blue|red|green}]}`. Times convert with `frame = round(rec_time × fps)`. `rec_time` = video time (0 = recording start).
2. `probe.py`: `probe_media(path) -> MediaInfo{fps: Fraction, width, height, duration_s}` from `ffprobe -v error -select_streams v:0 -show_entries stream=r_frame_rate,width,height:format=duration -of json`; parses `60/1` and `30000/1001`. Raises `HubError(NOT_FOUND)` when ffprobe or the file is missing (the CLI turns that into the fallback + warning). Duration fallback without a recording: the largest cue end or highlight `end_rec`, plus 1 s.
3. `build.py`: `build_timeline(episode, store?, *, fps=None, rough_cut=False, pad_s=3.0) -> (TimelineModel, BuildReport)`. Reads `episode.json` `recording.file` (absolute path from OBS; may be missing), cues via p03's `read_cues` (prefers `cues.closed.jsonl`; open cues end at the last known rec time like p03), and `exports/highlights.json` (list of `Highlight`; missing file = none). Tracks: V1 and A1 = one clip of the recording, full length; A2 = one clip per speech cue whose WAV exists, duration from the WAV header (`wave` module) else `end - start`; A3 = `music` and `sfx` cues with an existing `audio_path`. Markers: `chapter` cues (blue, name = text), highlights with `start_rec` (red, name = title, duration = `end_rec − start_rec`, note = `score` and gods). `BuildReport` counts skipped cues by reason.
4. Rough cut (`roughcut.py`, pure): ranges = each highlight `[start_rec − pad, end_rec + pad]` and each speech cue `[start − 0.5, end + 0.5]`, clamped to `[0, duration]`, merged when they overlap or the gap is < 1.0 s, sorted. `remap(t)` maps a source time into the cut timeline (or None when outside every range). V1/A1 become one subclip per range, back to back; A2/A3 clips are trimmed to the ranges and remapped; markers outside every range are dropped. Output names get the suffix `_rough`.
5. Writers: `fcpxml.py` writes FCPXML 1.9 (`<fcpxml version="1.9">`, `<resources>` with one `<format>` (`frameDuration` as a rational, e.g. `1001/60000s`) and one `<asset>` per media file with `src` = `Path.as_uri()`, then `library/event/project/sequence/spine`; the recording is an `asset-clip` on the spine; A2 clips are connected clips at `lane="-1"`, A3 at `lane="-2"`; highlight markers are `<marker>`, chapters are `<chapter-marker>`; every time is a rational of whole frames). `edl.py` writes CMX3600 for V1 + A1 only (`TITLE:`, `FCM: NON-DROP FRAME`, one event per range, record and source timecodes at the integer timebase `round(fps)`), plus one `* LOC: <tc> <COLOR> <name>` comment per marker. `otio_writer.py` builds the same tracks with `opentimelineio` (`ExternalReference` per media) and writes `.otio`. All files UTF-8, LF, written atomically (copy p03's approach; p01's `atomic_write_text` is private).
6. `resolve_import.py`: a standalone script, **standard library only, no `aigod` imports** (it runs in Resolve's Python). The CLI copies it to `exports/resolve_import.py`. Usage: `python resolve_import.py <episode folder> [--rough]` or from Resolve's Workspace > Scripts. Steps: find the scripting module (`RESOLVE_SCRIPT_API` env, else Windows `%PROGRAMDATA%/Blackmagic Design/DaVinci Resolve/Support/Developer/Scripting/Modules`, macOS `/Library/Application Support/Blackmagic Design/DaVinci Resolve/Developer/Scripting/Modules`, Linux `/opt/resolve/Developer/Scripting/Modules`; set `RESOLVE_SCRIPT_LIB` when unset: Windows `C:/Program Files/Blackmagic Design/DaVinci Resolve/fusionscript.dll`, Linux `/opt/resolve/libs/Fusion/fusionscript.so`), `import DaVinciResolveScript`, `scriptapp("Resolve")`; create project `aigod_<episode_id>` (suffix `_2`, `_3`… when taken); `SetSetting("timelineFrameRate", …)` before import; `MediaPool.ImportMedia` for every media file; `MediaPool.ImportTimelineFromFile(<fcpxml>, {"timelineName": …, "importSourceClips": False})`; when the imported timeline has no markers, add them with `Timeline.AddMarker` from a sidecar `exports/timeline_markers.json` the CLI writes (`[{frame, duration_frames, color, name, note}]`); import `subtitles.srt` when present. Clear message and exit 2 when Resolve is not running or the module is missing. Pure helpers (`module_paths(platform, env)`, `project_name(existing, episode_id)`) are unit-tested; the flow is tested with a fake `resolve` object.
7. CLI `aigod timeline <episode> [--rough-cut] [--pad S] [--fps N] [--format all|otio|fcpxml|edl]` (default `all`; episode by id or folder like `aigod subtitles`). Writes `exports/timeline.{otio,fcpxml,edl}` (or `timeline_rough.*`), `exports/timeline_markers.json` and `exports/resolve_import.py`; prints the paths, the fps source (probe / `--fps` / fallback) and the skipped counts. Exit 1 with a clear message on `HubError`.

**Acceptance** (each a test; synthetic episode folders; no real Resolve, OBS or recording)
- Frame math: 60, 30 and 30000/1001 fps; rounding; `probe_media` parses ffprobe JSON (fake subprocess) and raises NOT_FOUND without ffprobe.
- Build: V1/A1/A2/A3 contents from a fixed episode; WAV duration from the header; skipped counts (no WAV, no audio_path, missing file); chapter and highlight markers; `cues.closed.jsonl` preferred; missing `highlights.json` and missing `recording.file` handled.
- Rough cut: range merge (overlap and < 1 s gap), clamping, `remap`, trimmed audio clips, dropped markers.
- FCPXML golden string for a small fixed model, and it parses with `xml.etree`; EDL golden string incl. `* LOC:` lines and timecodes at 30000/1001.
- `.otio` written and read back with `opentimelineio` (`pytest.importorskip("opentimelineio")`).
- `resolve_import.py`: module path per platform, project name suffixes, the flow against a fake Resolve (calls in order; AddMarker only when the timeline has none), exit 2 without Resolve; the file imports with no `aigod` on the path.
- CLI: default writes all files; `--format`; `--rough-cut`; unknown episode exit 1.
- `make check` passes.

**Commands**: `cd hub && uv run pytest -q tests/studio/timeline`; `make check`.

**Live check (human)**: run `aigod timeline` on a recorded episode, then `resolve_import.py` in Resolve Studio 21; the timeline lines up with the recording and voices.

---

**From p01 (2026-12-04)**: same crash fallback as p03: read `cues.jsonl` when `cues.closed.jsonl` is missing.

## p05-timelapse — Political map timelapse

| Field | Value |
|---|---|
| Phase | 3 |
| Role · depth | implementation · 3 |
| Target | Cursor · Grok 4.7 (high) → builds on Mistral Vibe DeepSeek V4.1 Flash (thinking=max) per the HANDOFF 2 user rule |
| Depends on | g10-camera-director, g11-ui-layers (also p07's capture helper and p02's OBS controller) |
| Read | CONTRACTS.md §2.9, §2.10, §3.1, §9.1 (`[obs.scenes]`), §10 (`images/`, `exports/`); `aigod.studio.thumbnails.capture.capture_atlas` (hide UI, fit world, kingdoms layer, full-size PNG, restore — reuse it, do not edit it); `aigod.studio.obs.controller` (`record_status`, `set_scene`, `current_scene`; container port `"obs_port"`); `aigod.studio.cues.service` (bus-follow pattern); p06's `studio/shorts/render.py` (ffmpeg run pattern: worker thread, cwd, timeout, UTF-8 decoding, no stdin) |

**Objective.** Every 10 in-game years, capture the whole political map as a PNG frame; afterwards render the frames into an MP4 with a year counter.

**Write scope**: `hub/src/aigod/studio/timelapse/**` (`__init__.py` exists), `hub/src/aigod/core/commands/timelapse.py`, `hub/tests/studio/timelapse/**`.

**Decisions (Opus refine)**
- Capturing changes the game view for about 1–2 s. While OBS is recording, the capture runs only behind the OBS scene preset `map` (switch to it, capture, switch back to the scene that was showing); without a `map` preset, or when the switch fails, the frame is skipped and counted. With OBS disabled or not recording, the capture runs directly.
- The year counter is burned with an ASS subtitle file (like p06), not `drawtext`, so there are no font paths.
- Constants, no config section: `EVERY_YEARS = 10`, `MIN_GAP_S = 20` wall seconds between captures.

**Spec**
1. `scheduler.py` (pure): boundary rule like p10 (first observed year > 0 sets the baseline; a capture when `year // 10` grows; year 0 never; a skipped decade still triggers on a later event).
2. `service.py` (`PRIORITY = 42`): follows the bus; on a boundary (and `MIN_GAP_S` passed, one capture at a time) runs `capture_frame`: decide by OBS state (above); call `capture_atlas(bridge)`; write `images/timelapse/<year:05d>.png` atomically; append `{year, file, wall_time, mode: direct|map_scene}` to `images/timelapse/frames.jsonl`; on skip append `{year, skipped: "recording_without_map_scene"|"scene_switch_failed"|"capture_failed", error?}`. Errors are logged, never raised; the scene is switched back in a `finally`.
3. `render.py`: `render_timelapse(episode, fps=4, hold_last_s=2.0) -> Path`: frames from `frames.jsonl` (non-skipped, files that exist, sorted by year); none → `HubError(NOT_FOUND)`. ffmpeg concat demuxer list (each frame `duration 1/fps`, the last repeated for `hold_last_s`), scaled to fit 1920×1080 with padding (`scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2`), an ASS file with one event per frame showing `Year <year>` bottom-right, `libx264 -pix_fmt yuv420p -crf 20`, output `exports/timelapse.mp4` (atomic: write to a temp name, then replace). Run like p06 (worker thread, cwd = temp folder, bare file names, timeout 600 s, UTF-8 replace decoding, stdin DEVNULL).
4. CLI `aigod timelapse render <episode> [--fps N] [--dry-run]` (episode by id or folder like `aigod subtitles`): prints the output path and frame count; `--dry-run` prints the ffmpeg command and the frame list. Exit 1 on `HubError`.

**Acceptance** (each a test; fake bridge, fake OBS controller, fake clock)
- Scheduler boundary rule cases.
- Capture modes: no OBS → direct; OBS not recording → direct; recording + `map` preset → scene switched and restored (also when the capture fails); recording without `map` → skipped and logged in `frames.jsonl`; scene switch failure → skipped.
- Frame file and `frames.jsonl` contents; one capture at a time; `MIN_GAP_S`.
- Render: concat list and ASS golden strings for 3 frames; ffmpeg args exact; no frames → NOT_FOUND; real ffmpeg end-to-end on 3 tiny generated PNGs, skipped without ffmpeg (output 1920×1080 by ffprobe).
- CLI `--dry-run` and exit codes.
- `make check` passes (E2 tests rule for config folders).

**Commands**: `cd hub && uv run pytest -q tests/studio/timelapse`; `make check`.

**Live check (human)**: run an episode through two decades with OBS recording and a `map` scene: two frames appear in `images/timelapse/`, the recording shows the map scene for a moment; `aigod timelapse render` makes a playable MP4.

---

## p06-shorts — Vertical highlight clips

| Field | Value |
|---|---|
| Phase | 3 |
| Role · depth | implementation · 3 |
| Target | Antigravity · Gemini 4 Hydrogen (thought_level=high) |
| Depends on | h13-highlights, p03-subtitles |
| Read | CONTRACTS.md §5.3 (Cue), §5.5 (Highlight), §10; `aigod.studio.subtitles` (p03: `read_cues`, `build_entries`, `split.py`) and `aigod.studio.characters.store.CharacterStore` (c01) |

**Objective.** Cut the top N highlights from the recording into 1080×1920 clips with burned-in captions and a 2 s title, using ffmpeg. Output `exports/shorts/*.mp4` and `exports/shorts/shorts.json`.

**Write scope**: `hub/src/aigod/studio/shorts/**` (`__init__.py` exists), `hub/src/aigod/core/commands/shorts.py`, `hub/tests/studio/shorts/**`.

**Decisions (Opus refine)**
- Crop is always centered. The recording does not store where a tile was on screen; the director (p12) centers the camera on highlights. A screen-position crop is a later follow-up.
- Captions and the title are one **ASS subtitle file** per short, burned in with ffmpeg's `subtitles` filter (libass). No `drawtext`, so no font paths. Run ffmpeg with `cwd` = the short's work folder and pass the ASS file by bare name, so Windows paths need no filter escaping.
- No LLM. Titles come from the highlight; descriptions from a template.

**Spec**
1. Selection (`select.py`, pure): read `exports/highlights.json` (list of `Highlight`; missing or empty → `HubError(NOT_FOUND, "no highlights; run aigod highlights first")`). Keep highlights with both `start_rec` and `end_rec`. Order by `score` desc, then `start_rec`, then `highlight_id`; take `top` (default 5, 1..20). Clip range: `[start_rec − 2.0, end_rec + 2.0]` clamped to `[0, duration]`; shorter than 15 s → extend both sides equally (clamped); longer than 60 s → keep the start, end at start + 60. Ranges may overlap (each short stands alone).
2. Probe (`probe.py`): the recording is `episode.json` `recording.file`; `ffprobe` gives width, height, duration. Missing ffmpeg/ffprobe or file → `HubError(NOT_FOUND)` with a clear message.
3. Crop (pure): source W×H → crop width `round_even(H × 9/16)` (or the full width when narrower), height H, x = `(W − cw) / 2` rounded to even; then `scale=1080:1920`. Filter string built by a pure function.
4. Captions (`ass.py`, pure): speech cues that overlap the clip, via p03's `read_cues` and `build_entries` (speaker names from character sheets), shifted to clip time (subtract clip start; clip to `[0, clip_len]`). ASS header with `PlayResX: 1080`, `PlayResY: 1920`, two styles: `Title` (top centre, large, bold, outline) and `Caption` (bottom centre, `MarginV` 300, outline). Line length for the vertical frame: at most 24 characters per line, 2 lines (reuse p03's `wrap_lines`-style rules with these values; do not edit p03). Title event `0:00:00.00 → 0:00:02.00` with the highlight title (≤ 60 chars, wrapped). Escape `{`, `}` and `\` in text; newlines as `\N`. Times `H:MM:SS.cc`.
5. ffmpeg (`render.py`): pure `ffmpeg_args(src, start, length, crop_filter, ass_name, out)` → `["ffmpeg", "-y", "-ss", f"{start:.3f}", "-i", src, "-t", f"{length:.3f}", "-vf", f"{crop},scale=1080:1920,subtitles={ass_name}", "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", out]`. Run with `subprocess.run` in a worker thread, timeout 600 s per short; a failure is reported for that short and the rest continue.
6. Output: `exports/shorts/<nn>_<slug>.mp4` (`nn` = rank 01.., slug = ASCII lowercase title, `[a-z0-9-]`, ≤ 40 chars, fallback `highlight-<id>`). `shorts.json` (atomic write): `[{rank, highlight_id, file, title, description, start_rec, end_rec, duration_s, score, gods: [god_id], ok, error?}]`. Description template: `"<title>. Years <start_year>–<end_year>. With <god names joined by ', '>."` (`Year <y>` when equal; no gods → drop that sentence). Work files go in a temp folder, removed after.
7. CLI `aigod shorts <episode> [--top N] [--dry-run]` (episode by id or folder like `aigod subtitles`): prints each output path and failures; `--dry-run` prints the selected ranges and the ffmpeg commands and writes nothing. Exit 1 on `HubError`; exit 1 when every short failed.

**Acceptance** (each a test; synthetic episodes)
- Selection order, top N, highlights without rec times skipped, range padding, 15 s minimum, 60 s maximum, clamping at 0 and at the duration.
- Crop math for 1920×1080, 2560×1440 and an odd width; filter string.
- ASS golden string: header, both styles, title event, shifted captions with speaker names, wrap at 24 × 2, escaping.
- `ffmpeg_args` exact list; ffmpeg run with a fake `subprocess.run` (one short fails, the others are written, `ok`/`error` in `shorts.json`).
- Real ffmpeg end-to-end on a 4 s `testsrc`/`sine` clip made by ffmpeg in a temp folder; skipped when `shutil.which("ffmpeg")` is None. Output is 1080×1920 (ffprobe).
- Slugs and description template; `--dry-run` writes nothing; missing highlights and missing recording exit 1.
- `make check` passes.

**Commands**: `cd hub && uv run pytest -q tests/studio/shorts`; `make check`.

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

## p08-music-sfx — Mood music and stingers

| Field | Value |
|---|---|
| Phase | 3 |
| Role · depth | implementation · 3 |
| Target | Mistral Vibe · Mistral Large 4 (thinking=high) |
| Depends on | p01-cue-clock, h08-event-bus |
| Read | CONTRACTS.md §3.1, §3.2, §5.3 (Cue), §10; `aigod.studio.cues.log.CueLog` (`add`, `close`) and `aigod.studio.cues.service` (how a service follows the bus: `container.add_task`, `bus.subscribe(filter)`, `contextlib.aclosing`) |

**Objective.** A mood state machine driven by events logs `music` cues (one track per mood from a user library) and `sfx` cues for stingers, so the editor (p04 track A3) gets a score. No music is generated or downloaded; no live playback in this WP.

**Write scope**: `hub/src/aigod/studio/music/**` (`__init__.py` exists), `hub/src/aigod/core/commands/music.py`, `hub/tests/studio/music/**`.

**Decisions (Opus refine)**
- No new config file or section: the rules below are module constants. Live playback is a later WP.
- Library: `<data_dir>/music/<mood>/*` and stingers in `<data_dir>/music/stingers/<stinger>.*`; extensions `.ogg`, `.mp3`, `.wav`, `.flac`. A missing or empty folder still logs the cue with `audio_path` null and `params.track_id` null.
- `Cue.audio_path` is relative to the episode folder (§5.3): `os.path.relpath(track, episode.path)` with forward slashes; when that fails (another drive on Windows) use the absolute path and log a warning once.

**Spec**
1. `moods.py` (pure): `Mood = peace | tension | war | disaster | wonder | ending`. `MoodMachine(start_rec)` starts in `peace`. `feed(event, rec) -> list[Change | Stinger]` and `tick(rec) -> list[Change]`. State: `active_wars` (+1 on `diplomacy_war_started` and `total_war_started`, −1 on `diplomacy_war_ended`, never below 0), a 90 s window of events with importance ≥ 60, and timed holds.
   - Base mood: `war` when `active_wars > 0`; else `tension` when the window's importance sum ≥ 150; else `peace`.
   - `disaster` on any `worldlog_disaster_*` event, `kingdom_destroyed`, or a `god_action` with `params.category == "disaster"`; held 60 s after the last such event.
   - `wonder` on `age_changed`, `prophecy_resolved` or `kingdom_new`; held 45 s.
   - `ending` on `episode_ended`; final, nothing changes it.
   - Priority: ending > disaster > wonder > war > tension > peace. Hysteresis: a mood lasts at least 30 s before a change to a lower-priority mood; a change to a higher-priority mood is immediate.
   - Stingers: `war_horn` on `diplomacy_war_started` / `total_war_started`; `bass_drop` on `kingdom_destroyed` and on `worldlog_disaster_*` with importance ≥ 80; `choir` on `prophecy_resolved` and `age_changed`. The same stinger at most once per 20 s.
2. `library.py`: `MusicLibrary(data_dir)` lists tracks per mood and stingers (sorted, re-scanned at most every 30 s). `pick(mood, episode_id, n, previous)`: deterministic (`random.Random(f"{episode_id}:{mood}:{n}")`), never the previous track of that mood when there are 2 or more.
3. `service.py` (`PRIORITY = 22`): needs the `cue_log`, `event_bus` and `episode` ports; when one is missing it logs once and does nothing. A task follows the bus (all events), calls `feed`, and every 5 s calls `tick`. On `Change`: close the open `music` cue at that rec time, then `cue_log.add("music", start_rec=rec, audio_path=…, params={"mood", "track_id", "reason_seq"})`. On `Stinger`: `cue_log.add("sfx", start_rec=rec, end_rec=rec + 3.0, audio_path=…, params={"stinger", "reason_seq"})`. `rec` = `event.rec_time` when set, else the cue log's current time. The first `music` cue (peace) is added when the service starts. A `cue_log` error is logged and the loop continues; a finished cue log stops the task.
4. CLI `aigod music` (`core/commands/music.py`): prints the library (tracks per mood and stingers, with the folder to fill) and exits 0; `--episode <id|folder>` also prints the mood timeline from that episode's `music` cues.

**Acceptance** (each a test; fake bus and temp folders)
- Mood rules: war count up and down, tension window, disaster and wonder holds, ending is final, priority order, 30 s hysteresis down and immediate up.
- Stingers per event type and the 20 s limit.
- Library scan, extensions, deterministic pick, no repeat, empty folder → null track.
- `audio_path` relative to the episode folder; the absolute fallback.
- Service: an event sequence produces the expected `music` and `sfx` cues in `cues.jsonl` (start, close, params); missing ports do nothing; a cue log error does not stop the loop.
- CLI output for a temp library and for an episode (E2 tests rule: `make_test_config_dir` or `write_test_importance`).
- `make check` passes.

**Commands**: `cd hub && uv run pytest -q tests/studio/music`; `make check`.

---

## p09-recaps — "Previously on" recaps

| Field | Value |
|---|---|
| Phase | 5 |
| Role · depth | implementation · 2 |
| Target | Antigravity · Gemini 4 Hydrogen (thought_level=medium) |
| Depends on | h13-highlights, c05-memory (also uses c01 character sheets and c03 TTS) |
| Read | CONTRACTS.md §5.1 (CharacterSheet voice), §5.5 (Highlight), §5.6 (`summary.md` sections), §9.1 `[tts]`, §9.2 (roles), §10; `aigod.studio.tts` (`create_tts_engine`, `TtsEngine.synthesize`, `default_voice`, `studio/tts/audio.py`), `aigod.memory.journal.store.JournalStore.summary_text`, `aigod.studio.characters.store.CharacterStore`, `aigod.core.commands.subtitles` (episode lookup pattern) |

**Objective.** Write a 60–90 s "Previously on…" script from an episode's highlights and the gods' summaries, and voice it with the narrator's voice.

**Write scope**: `hub/src/aigod/studio/recaps/**` (new package), `hub/src/aigod/core/commands/recap.py`, `hub/tests/studio/recaps/**`.

**Decisions (Opus refine)**: no LLM wiring (no model config yet): a deterministic template writes the script, behind a `RecapWriter` Protocol so a later WP can plug in an LLM. Output goes into the **source** episode's `exports/`; the next episode's editor places it at its start.

**Spec**
1. `facts.py`: `RecapFacts` from an episode folder: `episode_id`, the top 5 highlights by score (ties: earlier `start_year`, then `highlight_id`) from `exports/highlights.json` (missing → none), and for each god in `episode.json` `gods` with role `god`: its display name (character sheet `name`, else the id) and the first bullet of its `## Episode <episode_id> …` section in `summary.md` (c05; missing → none). Missing files count as empty, never fatal.
2. `script.py`: `RecapLine{kind: opener|highlight|god|closer, text}`. `TemplateWriter.write(facts) -> list[RecapLine]`: opener `"Previously, in the world of the gods…"`; one highlight line per highlight, `"In year <start_year>, <title>."` (`"Between year <a> and <b>, …"` when the years differ); one god line per god with a summary bullet, `"<Name>: <bullet without the leading '- '>."`; closer `"And now, the story continues."`. Budget 150–225 words (about 60–90 s at 150 words per minute): drop the lowest-score highlight lines, then god lines, until ≤ 225 words; fewer than 150 is allowed (reported). Text is cleaned (no Markdown, collapsed spaces). A custom writer that raises or returns nothing falls back to the template (logged).
3. `voice.py`: the narrator is the first enabled identity with role `narrator` in the config; its character sheet `voice` (engine, voice_id, speed, pitch). Without a narrator or sheet: `[tts].engine` with `default_voice(engine)`, speed 1.0, pitch 0. `render_audio(lines, engine, voice) -> (Path, timings)`: one `synthesize` call per line, joined with 0.4 s silence into one mono WAV (resample to the first line's rate with `resample_linear` when rates differ), written atomically to `exports/recap.wav`; `timings` = start and end seconds per line.
4. Outputs: `exports/recap.md` (the script, one paragraph per line), `exports/recap.json` (`{source_episode_id, words, duration_s, voice: {engine, voice_id}, lines: [{kind, text, start_s, end_s}]}`) and `exports/recap.wav`. All writes atomic.
5. CLI `aigod recap <episode> [--no-audio] [--engine E]` (episode by id or folder, like `aigod subtitles`): writes the files, prints the paths, word count and duration. `--no-audio` writes only `.md` and `.json` (times null). `--engine` overrides `[tts].engine` (tests use `null`). Exit 1 on `HubError`; an episode with no highlights and no summaries still writes the opener and closer and says so.

**Acceptance** (each a test; temp folders; the `null` TTS engine)
- Facts: highlight order and top 5; summary bullet parsing for the right episode section; missing files.
- Template: exact script for a fixed input; the word budget drops highlights first, then gods; the fallback on a raising writer.
- Voice choice: narrator sheet, no sheet, no narrator.
- Audio: joined WAV duration = sum of lines + 0.4 s gaps (±10 ms); timings; resampling when rates differ.
- Outputs and `--no-audio`; CLI with a temp config (E2 tests rule); unknown episode exit 1.
- `make check` passes.

**Commands**: `cd hub && uv run pytest -q tests/studio/recaps`; `make check`.

---

## p10-news — News segment writer

| Field | Value |
|---|---|
| Phase | 5 |
| Role · depth | implementation · 2 |
| Target | Antigravity · Gemini 4 Hydrogen (thought_level=medium) |
| Depends on | h08-event-bus, o05-ticker (also uses c04's speech queue and o03's title cards) |
| Read | CONTRACTS.md §3.1, §3.2, §5.2 (SpeechRequest), §9.2 (roles), §11 (`title_card`); `aigod.studio.speech.queue.SpeechQueue.enqueue` (rate limit, `RATE_LIMITED`), `aigod.studio.speech.service` (port `speech_queue`, PRIORITY 35), `aigod.overlay.ticker.core.trim_ticker_text`, `aigod.studio.cues.service` (how a service follows the bus) |

**Objective.** Every 10 in-game years, the narrator reads a short "WorldBox Nightly News" bulletin about the biggest recent events.

**Write scope**: `hub/src/aigod/studio/news/**` (new package), `hub/tests/studio/news/**`.

**Decisions (Opus refine)**
- No ticker push: o05 owns the ticker and would overwrite it on its next update, and its items already come from important events. The bulletin shows as a `title_card` and the narrator's speech (c04 makes the audio, cue, subtitles and `god_spoke`).
- No config section: `NEWS_EVERY_YEARS = 10`, `MIN_GAP_S = 120` (wall seconds), `MIN_IMPORTANCE = 50`, `MAX_HEADLINES = 3` are module constants. No LLM: a template behind a `NewsWriter` Protocol.

**Spec**
1. `bulletin.py` (pure): `pick_headlines(events, max=3)`: events with `importance >= 50`, a non-empty `text`, and `type` not in `{god_spoke, god_action, mana_changed, time_changed, snapshot_taken, character_needed, runner_stopped}`; order by importance desc, then newest (`seq` desc); one headline per `type` + first kingdom id (dedupe repeats). `TemplateNewsWriter.write(year, headlines) -> list[str]`: `"This is WorldBox Nightly News for year <year>."`, one line per headline (`trim_ticker_text(text, 200)`, ending with a period), `"Back to you, gods."`. Every line ≤ 280 characters. No headlines → no bulletin. A custom writer that raises or returns no lines falls back to the template (logged).
2. `service.py` (`PRIORITY = 40`, after speech): needs `event_bus` and `speech_queue`, and a narrator (first enabled identity with role `narrator`); otherwise logs once and does nothing. A task follows the bus and keeps the events since the last bulletin (at most 500, oldest dropped). On an event whose `year > 0` crosses a boundary (`year // 10` greater than at the last bulletin; the first observed year only sets the baseline, so a start mid-decade waits), and when at least `MIN_GAP_S` passed since the last bulletin (`clock.now_wall()`), it runs one bulletin: send `title_card {title: "WorldBox Nightly News", subtitle: "Year <boundary year>", duration_s: 4, style: "chapter"}` through `overlay_sink` when that port exists, then enqueue the lines in order as the narrator (`SpeechRequest(text, emotion=neutral)`). `enqueue` has a per-speaker rate limit: wait it out (sleep for the queue's limit, from its `RATE_LIMITED` error or a constructor value; retry each line at most 3 times) so the whole bulletin is queued; a line that still fails, or any other `HubError`, stops the bulletin and is logged. Then reset the event buffer. One bulletin runs at a time; a boundary during a running bulletin is skipped.
3. Nothing is written to disk by this WP (the speech queue writes cues and audio).

**Acceptance** (each a test; fake bus, fake speech queue, fake sink, fake clock)
- Headline filter, order, dedupe, max 3; template lines exact; 280-char bound; fallback writer.
- Boundary rule: baseline on the first year, a bulletin at the next decade, none at year 0, none within `MIN_GAP_S`, a skipped year still triggers.
- Service: title card then the narrator's lines in order; `RATE_LIMITED` retried; another error stops the bulletin; no narrator / no speech queue → no-op; no overlay sink → speech only; the buffer resets.
- `make check` passes (E2 tests rule for config folders).

**Commands**: `cd hub && uv run pytest -q tests/studio/news`; `make check`.

---

## p11-interviews — Unit interviews

| Field | Value |
|---|---|
| Phase | 5 |
| Role · depth | implementation · 2 |
| Target | Antigravity · Gemini 4 Hydrogen (thought_level=medium) |
| Depends on | g02-actor-editor, c03-tts-engine, g12-markers (also c04's speech pieces and p01's cue log) |
| Read | CONTRACTS.md §2.3 (`aigod_actor_get`, `ActorDetail`), §2.11 (`bubble` marker), §3.1, §5.3 (Cue), §8 (roles, errors), §10 (`audio/<cue_id>.wav`), §11 (`subtitle`); upstream `query_actors` (`in_rect`, `alive`, `limit`) in `docs/upstream/worldbox-mcp/command-reference.md`; `aigod.studio.speech.queue` (how c04 synthesizes, copies the WAV to `audio/<cue_id>.wav` and records the cue; copy the pattern, do not edit it), `aigod.studio.tts` (`tts_engine` port, `default_voice`, `wav_duration`), `aigod.studio.cues.log.CueLog`, `aigod.overlay.sink` |

**Objective.** On request, pick a living unit near a recent event, write 1–2 in-character lines from its traits, kingdom and that event, voice them with a generic voice, and show a speech bubble over the unit.

**Write scope**: `hub/src/aigod/studio/interviews/**` (new package), `hub/src/aigod/tools/interviews.py`, `hub/tests/studio/interviews/**`.

**Decisions (Opus refine; CONTRACTS §8.2 updated)**
- Tool-driven, not automatic: `interview_unit(event_seq?)` for director, narrator and human (registered in the existing group `speech` with explicit roles director, narrator, human, like `show_chart`; free, acting=False). The director decides when an interview fits.
- Upstream `query_actors` and `get_tile` return no actor ids (decided 2026-12-04 after the builder's question). The unit comes first from the event's own living actors (real id via `aigod_actor_get`); only when none is alive, from a `query_actors` row near the event, which has no id: then `actor_id` is null, traits are empty, and the bubble is placed at the row's `x`/`y`.
- No LLM: lines come from templates keyed by the event type family and the unit's traits, behind an `InterviewWriter` Protocol.
- Generic voice: the `tts_engine` port with `default_voice(config.tts.engine)`; one voice per species family is a later idea. The speech cue has `god_id` null and `params.speaker` = the unit's name, `params.actor_id`.

**Spec**
1. Event choice (`pick.py`): `event_seq` given → that event from the bus's recent events (`NOT_FOUND` if gone); else the newest event in the last 50 with `x`/`y` set, `importance >= 40`, and a type not in `{god_action, god_spoke, mana_changed, time_changed, snapshot_taken}`. None → `NOT_FOUND "no recent event to ask about"`.
2. Unit choice: (a) the living actors among `event.actor_ids` (read each with `aigod_actor_get`; `BAD_ARGS` not found = dead, skip), pick one with `random.Random(event.seq)`; (b) else `query_actors {in_rect: {x, y, w: 17, h: 17} centred on the event (clamped at 0), alive: true, limit: 200}` (the fake's and upstream's rect shape; upper bound exclusive), prefer rows with a `kingdom_id`, pick with `random.Random(event.seq)`; the result is an `IdlessUnit{name, species_id (= asset_id), kingdom_id?, x, y}` with `actor_id` null and no traits. None → `NOT_FOUND "nobody lives near there"`.
3. Lines (`writer.py`, pure): `TemplateInterviewWriter.write(actor: ActorDetail, kingdom_name: str|None, event) -> list[str]` (1–2 lines, each ≤ 140 chars): an opener chosen by the event family (war, disaster, death of a ruler, new kingdom/city, other) and a second line coloured by one of the unit's traits from a small table (e.g. `brave`, `coward`, `greedy`, `wise`; unknown traits → neutral). Deterministic for `(event.seq, actor.id)`. A custom writer that raises or returns nothing → template (logged).
4. Voice and output (`service.py` holds an `InterviewService`, `PRIORITY = 41`, port `interviews`): synthesize the joined lines once; copy to `audio/<cue_id>.wav`; add a `speech` cue (`god_id` null, `text`, `x`/`y` of the unit, `params {speaker, actor_id, event_seq, duration_s}`); send an overlay `subtitle {text, speaker, duration_s}` when the `overlay_sink` exists; show `aigod_marker_show {kind: bubble, actor_id (or x, y for an id-less unit), text: first line (≤120), color_hex: "#FFFFFF", duration_s: min(duration, 20)}` (marker errors logged). No `god_spoke` event (it is not a god). One interview at a time (`RATE_LIMITED` while one runs) and at most one per 20 wall seconds.
5. Tool `interview_unit(event_seq?)` returns `{actor_id (null for an id-less unit), name, kingdom_id?, lines, cue_id, duration_s, event_seq}`. Missing `tts_engine`, `cue_log` or `bridge` → `NOT_FOUND` naming the missing piece.

**Acceptance** (each a test; fake bridge, `null` TTS engine, fake sink)
- Event choice: given seq, newest qualifying, exclusions, none → NOT_FOUND.
- Unit choice: event actors first (dead ones skipped); fallback rect clamped, kingdom rows preferred, id-less unit with the bubble at x/y; deterministic pick; empty area → NOT_FOUND.
- Writer: exact lines for fixed inputs per event family and trait; length bounds; fallback.
- Output: WAV at `audio/<cue_id>.wav`, the speech cue fields, the subtitle message, the bubble marker (and its error ignored); no `god_spoke`.
- Limits: concurrent call → RATE_LIMITED; 20 s spacing with a fake clock; roles (a god is refused).
- `make check` passes (E2 tests rule for config folders).

**Commands**: `cd hub && uv run pytest -q tests/studio/interviews`; `make check`.
