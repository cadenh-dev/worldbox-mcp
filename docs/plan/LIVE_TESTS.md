# Live tests (run by a human, with the game running)

Agents cannot run these. A human runs them and pastes results into STATUS.md.

## Setup (every session)

1. BepInEx 5 (x64) is unpacked into `C:\Program Files (x86)\Steam\steamapps\common\worldbox` and WorldBoxBridge 0.6.0 is in `BepInEx/plugins/`. On Windows no Steam launch option is needed.
2. Start WorldBox. Load or generate a world. Close the welcome window.
3. Check `BepInEx/LogOutput.log` contains:
   - `[Info: WorldBoxBridge] listening on http://127.0.0.1:8723`
   - `Unlock Everything 1.0.0 loaded`
   - (after f04) `AiGodBridge … registered N commands into WorldBoxBridge`
4. In the repo: `cd hub && uv run aigod livecheck --list`.

## f05 — baseline (before any of our code)

Run from a Claude Code session in this repo (the `worldbox` MCP server is registered there):
- [ ] `worldbox_health` → note `worldbox_version` (expected 0.51.2 on this machine, experimental mode on; upstream tested 0.51.2).
- [ ] `worldbox_capabilities` → 29 commands.
- [ ] `worldbox_list_powers` → count. `worldbox_list_actors` → count.
- [ ] `worldbox_get_world_state`, `worldbox_list_kingdoms` return data.
- [ ] `worldbox_invoke_power` with a harmless power (for example `tree` or `rain`) at a visible spot → `accepted: true`, visible in game.
- [ ] `worldbox_invoke_power` with `radius: 5` and with `pulses: 30, x2, y2` (drag).
- [ ] `worldbox_spawn` 3 humans → they appear.
- [ ] `worldbox_screenshot` → image returned.
- [ ] `worldbox_pause` / `worldbox_resume` / `worldbox_set_speed x5`.
- [ ] `worldbox_save_world folder=aigod_test` then `worldbox_load_world folder=aigod_test`.
- [ ] Unlocks: open the creature, trait and equipment tabs; nothing is locked.
Record failures with the exact error JSON.

## Per C# WP

Each C# WP adds `hub/livecheck/checks/<wp>.py`. Run `uv run aigod livecheck <wp-id>`. It prints PASS/FAIL per step and asks you to confirm visual steps (y/n). Paste the summary into STATUS.md.

| WP | What you will see |
|---|---|
| f04 | `aigod_ping` answers with plugin and game version, also at the main menu (`world_loaded=false`); `aigod_world_time` at the main menu returns `GAME_REJECTED`, not `GAME_CRASH`; with a world loaded, its year matches the game; the log shows `AiGodBridge root alive` after the first frame (startup MonoBehaviours survive; g10 and g12 depend on it) |
| g01 | Start a war with the god power; the event appears in `aigod_events_since` within 2 s |
| g02 | A unit's name and traits change; the unit window shows them |
| g05 | A law toggles in the laws window; the age changes |
| g06 | A war starts and ends between two chosen kingdoms; an alliance forms |
| g10 | The camera glides to a point and follows a unit; shake is visible |
| g11 | The UI hides and returns; map layers toggle |
| g12 | A colored sigil, a label and a speech bubble appear over the map and vanish on time |
| g13 | The ASCII grid matches the map shape |

## Milestones

- **M0:** f05 passed; f04 live-verified.
- **M1:** Two MCP clients connect to `http://127.0.0.1:8730/mcp` with different god tokens. Both cast powers. `mana_status` drops. `recent_events` shows the other god's action. `episodes/<id>/decisions.jsonl` has all actions.
- **M2:** Record 20 minutes with OBS running the overlay page. Check: camera glides, UI clean, portraits animate while voices play, subtitles match audio.
- **M3:** `uv run aigod export <episode_id> --resolve` creates a timeline that opens in DaVinci Resolve with aligned tracks.
- **M4:** Unattended 300-year scenario. Check cost report ≤ cap, no crashes, prophecies resolved.
- **M5:** Live stream test with chat votes; benchmark report renders.
