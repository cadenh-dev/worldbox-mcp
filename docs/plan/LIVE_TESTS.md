# Live tests (run by a human, with the game running)

Agents cannot run these. A human runs them and pastes results into STATUS.md.

## Setup (every session)

1. BepInEx 5 (x64) is unpacked into the game folder and WorldBoxBridge 0.6.0 is in `BepInEx/plugins/`. Windows (`win_x64` build): no Steam launch option is needed. Linux (native build, `linux_x64` BepInEx): set the Steam launch option `"<game folder>/run_bepinex.sh" %command%`. Run live checks on both OSes before a milestone.
2. Start WorldBox. Load or generate a world. Close the welcome window.
3. Check `BepInEx/LogOutput.log` contains:
   - `[Info: WorldBoxBridge] listening on http://127.0.0.1:8723`
   - `Unlock Everything 1.0.0 loaded`
   - (after f04) `AiGodBridge … registered N commands into WorldBoxBridge`
   - (after f04) `AiGodBridge root alive` once the world has loaded, and no `AiGodBridge root destroyed` line during play

The game has no main menu: boot runs straight into world generation. The bridge already answers during the boot loading screen, so checks that need "no world" must start before the game does.
4. In the repo: `cd hub && uv run aigod livecheck --list`.

## f05 — baseline (before any of our code)

Run from a Claude Code session in this repo (the `worldbox` MCP server is registered there):
- [ ] `worldbox_health` → note `worldbox_version` (expected 0.51.2 on this machine, experimental mode on; upstream tested 0.51.2).
- [ ] `worldbox_capabilities` → 31 commands (29 upstream plus `aigod_ping` and `aigod_world_time`). For a pure upstream baseline, move `BepInEx/plugins/AiGodBridge.dll` out first; then 29.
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
| f04 | Start `aigod livecheck f04` before the game (it waits for the bridge). During boot loading, `aigod_ping` says `world_loaded=false` and `aigod_world_time` returns `GAME_REJECTED`, not `GAME_CRASH` (if the world is already up, the check records this step as skipped). After the world loads, ping says `world_loaded=true`, ping and world_time give the same year, and it matches the game. The log shows `AiGodBridge root alive` after the world loads and no `root destroyed` line (startup MonoBehaviours survive; g10 and g12 depend on it) |
| g01 | Start a war with the god power; the event appears in `aigod_events_since` within 2 s |
| g02 | A unit's name and traits change; the unit window shows them |
| g05 | A law toggles in the laws window; the age changes |
| g06 | A war starts and ends between two chosen kingdoms; an alliance forms |
| g10 | The camera glides to a point and follows a unit; shake is visible |
| g11 | The UI hides and returns; map layers toggle |
| g12 | A colored sigil, a label and a speech bubble appear over the map and vanish on time |
| g13 | The ASCII grid matches the map shape |
| g07 | A plot started for a leader at war shows in the plots window and is cancelled at the end |
| g08 | Kingdom, city, culture and family facts match the game's windows; the king's family tree looks right |
| g09 | A new book appears in a library and its renamed title shows in the tooltip |
| g14 | A kingdom and a city are renamed and recolored on the map and banners, then restored |
| g04 | The check spawns its own human (you confirm its id in Unit Info); it walks about 20 tiles (the check reports the distance after 10 s) and stops; you kill only the spawned human and a second spawned human's attack on it is refused. No existing unit is ordered or killed |
| g03 | A sword is equipped on a king and shows in the unit window (held-item sprite too); the slot is then restored with a new item of the original asset (the original item object cannot come back). Optional: equipping an animal returns `GAME_REJECTED` |
| x20 | After `make deploy` (game closed first). `uv run aigod livecheck x20`: the kingdom window of the first living kingdom shows a `Patron god` row and the religion window a `Worshipped by` row; after `{}` both rows are gone; a 97-character value is `BAD_ARGS` and the old rows stay. With the hub running and ignis's patron kingdom known: the kingdom window shows "Patron god: Ignis" and the religion window of that kingdom's religion "Worshipped by: Ignis" (plus mira if she shares it); switching tabs and selections shows one row, never two; `adopt_religion` moves the religion row within about 5 s while the window is open; loading another world removes the rows until the hub resends (about 5 s after the load); an unlabeled kingdom shows no row; the vanilla `deity` row stays; `LogOutput.log` has no AiGodBridge errors |
| g15 | No livecheck module (not in the WP scope); call the bridge by hand. In a world with at least one religion, `aigod_religion_stats` lists it; `followers` equals the religion window's member count (and `aigod_meta_get` population); `temples` equals the finished, standing temples you count on the map for that religion (a temple's religion is its city's religion); `religion_id` of a dead or unknown religion gives `BAD_ARGS` |

## Hub checks against real game data

Run with the game closed or a world saved, on a read-only copy of `stats.s3db` (never edit the real file).

| WP | What to confirm |
|---|---|
| h12 | After 60+ game years: `history_summary()` and `history_summary(kingdom_id=<a kingdom that fought>)` match the in-game history; `WorldYearly1` `wars_started`, `cities_created`, `cities_destroyed` are per-year flows (not monotonic); world `wars_ended` and `peaces_made` agree with the log; whether `diplomacy_war_started` rows name only the attacker in `kingdom_id`; `history_summary` takes under 2 s on a large log; `stats_series` on a long-lived kingdom's population returns at most 200 points with a plausible interval |
| p07 | With the game running and a world loaded after an episode: `aigod thumbnail <episode>` writes `images/atlas.png` (whole map, kingdom colors, no UI) and `images/thumbnail.png` (1280x720, highlight scene, two portraits or color discs, readable title); afterwards the UI, map layers and camera are back as they were |

## Audience, tools and overlay checks (added 2026-12-05)

Run with `aigod serve` and a world loaded. Secrets come from the environment (CONTRACTS §9.4); check the hub log never shows them.

| WP | What to confirm |
|---|---|
| h16b | Through MCP as a god: `unequip` a unit's weapon (the unit window shows the empty slot; 5 mana spent); `recolor_kingdom` a kingdom (map and banner color change; an index past the palette is BAD_ARGS and costs nothing); `list_plots` while a plot runs (it is listed with its progress) |
| a04 | `uv sync --extra stt`; `uv run aigod voice --list-devices` lists the microphone; `uv run aigod voice --device <n>`: Enter starts and stops recording, a spoken line is spoken by the human god (overlay caption, `cues.jsonl`); silence sends nothing; Ctrl+C exits at once and the terminal works normally afterwards. With a model in `models.toml` and its key: `--mode command --voice-model <id>`, ask for an action, check the printed plan, answer `n` (nothing happens), then `y` (it runs). Once on Linux if a Linux PC is available |
| a01 | Register a Twitch app; set `TWITCH_TOKEN` (bot user token with `user:read:chat`), `TWITCH_CLIENT_ID`, `TWITCH_CLIENT_SECRET` and optionally `TWITCH_REFRESH_TOKEN`; `uv sync --extra audience`; in hub.toml `[audience] enabled = true`, `platforms = ["twitch"]`, `twitch_channel = "<login>"`. Chat `!vote 1`, `https://spam.invalid`, `see http​://x.y` (zero-width), plain text, and a line from a name in `banned_users`: `events.jsonl` gets cleaned `audience_message` rows (importance 10, URLs gone, user = display name) for the allowed lines only. Disconnect the network for 2 minutes and reconnect: the adapter logs one warning and resumes. No token in the hub log, and no `.tio.tokens.json` file appears |
| a02 | With an active live stream: `[audience] platforms = ["youtube"]`, `youtube_video_id = "<id or URL>"` and `YOUTUBE_API_KEY`; chat `!vote 1` and plain lines: cleaned `audience_message` rows appear (polled every 5 s or slower); no key in the log (httpx request lines show `key=<redacted>`). Unset the key (pytchat fallback): the same works, or a clear warning recommends the official mode. Point `youtube_video_id` at an ended stream in pytchat mode: the adapter stops with "not live (replay)" and publishes no old chat |
| a03 | With chat enabled (a01 or a02) and the overlay open: as the human (dashboard or `POST /api/human/act`) call `poll_open` with two `cast` options at two places; vote `!vote 1` and `!vote 2` from two accounts: the poll card (top left) shows live bars and a countdown; at close the winning power fires in WorldBox, `mana.jsonl` has an `audience` reserve line (pool start 100), `decisions.jsonl` has a row with `god_id` `audience`, and `events.jsonl` has `audience_vote_result` with `executed` true. Repeat with no votes: nothing fires and the card says "No votes". Open a third poll whose option costs more than the pool: `poll_open` is refused naming the option (also covers a05) |
| x13 | In a browser or OBS: stop and restart the hub while the overlay is open (reconnect delays grow, no storm); delete a portrait file and restore it (the head recovers within 60 s); send 8 era titles quickly (at most 5 wait); open the family tree with `?refresh=5`, then stop the hub (the last tree stays with a "stale" note; `?refresh=1` refreshes every 5 s) |
| o08 | In OBS with a live episode: each card shows its patron kingdom name under the name plate (a renamed kingdom updates within about 10 s) and the god's last 3 actions with green/red dots; cast a major power and its cooldown chip counts down to zero and disappears; portraits do not jump when rows appear; the overlay uses the bundled Pixelify Sans font and stepped frames, text stays readable over the map, speech audio from the page stays silent; hang or close the game briefly: cards keep updating mana and keep the last kingdom names |
| r08 | Episode with one god whose patron kingdom has a religion and `[religion] enabled = true`: after 2 in-game years, `mana.jsonl` has `religion` lines that match the formula using the numbers from `aigod_religion_stats` (min(15, followers // 50 + cities + 2 * temples), split between gods of the same religion, clamped to max); `religion_status` shows the religion and `mode: auto`; `adopt_religion` to another religion costs 20 mana, publishes `religion_adopted` (via tool), and a second call right after is `RATE_LIMITED` with no mana spent; an unknown id is `BAD_ARGS` with no mana spent; when the patron kingdom converts, an auto god follows (event via auto); a prayer from a kingdom without a patron goes to the god of its religion |
| o09 | In OBS with r08 running: a god with a religion shows a small pixel shield in the portrait frame's top-right corner, filled with the religion's color, with the first letter readable (dark ink on light colors, light ink on dark) and the full name on hover in a browser; the frame has a light tint of the religion color; when the patron kingdom converts (or the god calls `adopt_religion`) the badge flashes once and changes color; a god without a religion shows no badge and no tint; portraits do not move. Note which OBS version you use: on a browser source older than Chromium 111 the frame stays the god's color (no tint) |
| x14 | With one runner god (needs a model; after h17 a `cli_mcp` god works): speak as the human (dashboard or `aigod voice`); `events.jsonl` has `god_spoke` with `caused_by` `human` and importance 45, and the god's next turn reacts to the line. Another god's speech stays at 35. The human line also shows in the dashboard event feed (expected) |
| x15 | With r08 running: (1) after an `adopt_religion`, stop the hub and start it again with `aigod serve --episode <folder>`: `religion_status` keeps `mode: fixed` and `next_adopt_year`, and no new `religion_adopted` appears; `religion.json` is in the episode folder. (2) Go to the main menu and load the same world: no new `religion_adopted`. (3) Load an older save of the same world and let it pass the old year: no second `regen` or `religion` line in `mana.jsonl` for the replayed years. Note: if the hub polled while the save was loading (the bridge answers `GAME_REJECTED`), the load counts as a new world and the replayed years pay again by design (CONTRACTS 4.2); record which case you saw (a `regen poll skipped: GAME_REJECTED` debug line) |
| x18 | With ignis on `cli_mcp` (Claude Haiku) and mira `mcp_external`: after two wakes the dashboard cost panel shows ignis `subscription`, tokens in/out and cache read/write, `Wakes 2`, a `~$… notional · not billed` line and billed `$0.0000` with no budget bar; mira shows `external` with `—`. Compare one `harness_usage.jsonl` row with that wake's CLI JSON (run one wake by hand with the same command if needed): note whether the `modelUsage` sum or `usage` is larger and that the row took the `modelUsage` sum. A wake stopped by `max_actions_per_wake` shows as "without usage" (by design: the process is killed before it prints). Kill ignis from the dashboard: its row turns `—` billing but keeps its tokens, wakes and notional. No claude.exe stays running after a wake; no result text appears in the hub log |
| x19 | With ignis on `cli_mcp` and the overlay open in OBS or a browser: an acting call with an intent shows the thought above ignis's card for about 30 s (2 lines max, then fades) and a bubble in the god's color at the action's tile in the game (`[thoughts]` defaults); a tool without a tile shows the card thought but no bubble; reload the overlay, and separately stop and restart the hub while it is open: no old thought shows after either; set `bubbles = false` in hub.toml and restart: the in-game bubble stops, the card thought stays; mira (external) now passes `intent` with her acting calls (the tool description asks for it). Two quick casts by one god show two bubbles at their own tiles |
| x16 | Open the overlay in a full-screen browser on a 1440p or 4K window and on a 16:10 window: all cards and the ticker are visible, the stage is centered with even transparent bars, no scrollbars; OBS at 1920x1080 looks as before |
| x17 | Restart the hub and watch the auto camera: event shots start wider than before (speech 20, king killed 25, default 35); `[director] zoom_scale = 1.0` gives the old framing |
| h17 | One-time: `CLAUDE_CONFIG_DIR=<god profile folder> claude /login` with the subscription. Fill models.toml with a `claude-cli:sonnet` cli table (env_set CLAUDE_CONFIG_DIR) and one gods.toml god with `mode = "cli_mcp"`, `think_every_s = 300`, `max_calls_per_episode = 3`. Start the hub with the world loaded: within one wake the god calls tools (`decisions.jsonl` rows with `via: mcp`), so Claude Code expanded `${AIGOD_TOKEN_<ID>}` in the MCP config (an UNAUTHORIZED instead: report it; D-18 fallback). The hub log lists stripped variable names only; no claude.exe keeps running after a wake or after hub shutdown. After 3 wakes: `runner_stopped` with reason `call_cap`; restart the hub on the same episode: no new wake. A second god with `mode = "mcp_external"`: connect an interactive Claude Code session to /mcp with its token; its calls are logged and charged mana. a04: `aigod voice --mode command --voice-model claude-cli:sonnet` plans one call, runs it only after y |

## Milestones

- **M0:** f05 passed; f04 live-verified.
- **M1:** Two MCP clients connect to `http://127.0.0.1:8730/mcp` with different god tokens. Both cast powers. `mana_status` drops. `recent_events` shows the other god's action. `episodes/<id>/decisions.jsonl` has all actions.
- **M2:** Record 20 minutes with OBS running the overlay page. Check: camera glides, UI clean, portraits animate while voices play, subtitles match audio.
- **M3:** `uv run aigod export <episode_id> --resolve` creates a timeline that opens in DaVinci Resolve with aligned tracks.
- **M4:** Unattended 300-year scenario. Check cost report ≤ cap, no crashes, prophecies resolved.
- **M5:** Live stream test with chat votes; benchmark report renders.
