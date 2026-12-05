# E7 — Audience, lore and evaluation (Python)

## Epic context

These WPs come last (Phases 4–5). They add outside input (stream chat, votes, the user's microphone), long-lived lore (books, names, a wiki), and a benchmark that compares models on the same scenario.

All WPs here were **needs-refine** (HANDOFF.md §6). l01-l03 and v01 were expanded before they launched, and a01-a05 on 2026-12-05 after the user's audience decisions (Twitch through twitchio 3.3.2; YouTube official API with a pytchat fallback; `!favor` an event only; voice say plus confirmed command mode; the `audience` identity as its own WP, a05).

Shared rules:
- Audience input becomes events with `source = "audience"` (CONTRACTS.md §3.1). Audience input never calls game tools directly. It goes through a god or the rules (votes) and the normal tool pipeline, so mana and cooldowns still apply.
- Chat text is untrusted. Never pass raw chat text to an LLM as instructions. Quote it as data, cap it at 200 chars, and strip URLs.
- Secrets come from `TWITCH_TOKEN` and `YOUTUBE_API_KEY` (CONTRACTS.md §9.4). Never log them.
- Network adapters use the `audience` extra. Tests use recorded fixtures and need no network.

Contract additions that these WPs need are listed under "Refine questions". The design unit proposes them. The parent adds them to CONTRACTS.md before the implementation unit starts.

---

## a01-twitch — Twitch chat adapter

| Field | Value |
|---|---|
| Phase | 5 |
| Role · depth | implementation · 3 |
| Target | Antigravity · Gemini 4 Hydrogen (high) |
| Depends on | h08-event-bus |
| Extras | `audience`, only to read the locked twitchio 3.3.2 source (`uv sync --extra audience`). Tests pass without it; `make check` (`uv sync --locked`) removes it again |
| Read | CONTRACTS.md §3.1, §3.2 (`audience_message` and "Audience events"), §9.1 (`[audience]`), §9.4 (Twitch variables); `aigod.contracts.config` (`HubConfig`; `ImagesConfig.model` for the `""` → null pattern; `TimectlConfig` for an optional section with defaults); `aigod.events.bus.InMemoryEventBus.publish_hub` (importance comes from `importance.toml` when `importance` is None); `aigod.core.testing` (`make_test_config_dir`, `write_test_importance`, `FixedClock`); `aigod.studio.news.service` (service `provide`, `PRIORITY`, `container.add_task`, shutdown hook); `hub/tests/contracts/test_models.py` (every contract model needs a valid fixture; committed schemas must match `make schemas`) |

**Objective.** Read Twitch chat for the configured channel, clean and rate-limit each message, parse `!` commands, and publish each accepted message as an `audience_message` event.

**Write scope**:
- `hub/src/aigod/contracts/config.py`: only the new `AudienceConfig` model and the `HubConfig.audience` field.
- `hub/schemas/AudienceConfig.json` (new) and `hub/schemas/HubConfig.json` (regenerated with `make schemas`; no other schema file may change), `hub/tests/fixtures/contracts/valid/AudienceConfig.json` (new).
- `hub/src/aigod/audience/common.py`, `hub/src/aigod/audience/twitch/**`.
- `hub/tests/audience/test_audience_common.py`, `hub/tests/audience/twitch/**`, `hub/tests/contracts/test_audience_config.py`.
- `config/hub.toml`: append one commented-out `[audience]` example block (every added line starts with `#`).
- Not `hub/src/aigod/audience/__init__.py`.

**Decisions (Opus refine; user decisions 2026-12-05; CONTRACTS §3.2, §9.1, §9.4 updated)**
- twitchio 3.3.2 (the locked version) over EventSub WebSockets. No dependency change. Required secrets: `TWITCH_TOKEN`, `TWITCH_CLIENT_ID`, `TWITCH_CLIENT_SECRET`; optional `TWITCH_REFRESH_TOKEN` (§9.4). Never log them and never put them in an exception message or `repr`.
- a01 owns `AudienceConfig` with every `[audience]` key of §9.1, including the YouTube keys that a02 reads, so a02 does not touch the contracts. `HubConfig.audience: AudienceConfig = Field(default_factory=AudienceConfig)`: the section is optional and its defaults keep chat off. `${ENV}` in values already expands at load (`aigod.core.config`); add nothing for it.
- `audience/common.py` is shared with a02 (chat model, cleaning, command parsing, filter, publisher). a02 imports it and does not change it.
- `!favor` and `!pray` are parsed like any command and have no effect (user decision): they are only events.
- twitchio is imported only inside the function that connects. Tests use a fake chat source and, for the wiring test, a fake `twitchio` module installed with `monkeypatch.setitem(sys.modules, ...)`.
- No game or MCP tool calls. The event's `year` and `game_time` are read best-effort from `aigod_world_time` (both 0 when the bridge fails or is absent; consumers treat 0 as unknown). Read the year at most once per second (cache it), so a chat burst does not flood the bridge.

**Spec**
1. `contracts/config.py`: `AudienceConfig(ContractModel)` exactly as §9.1: `enabled: bool = False`; `platforms: list[Literal["twitch", "youtube"]] = []` (no repeats); `command_prefix: str = "!"` (1..4 characters, no whitespace); `user_cooldown_s: float = 5.0` (finite, ≥ 0); `banned_users: list[str] = []`; `twitch_channel: str | None = None` (`""` and blank normalize to None); `youtube_video_id: str | None = None` (`""` and blank normalize to None; stored as written, a02 parses it); `youtube_mode: Literal["auto", "official", "pytchat"] = "auto"`; `youtube_poll_interval_s: float = 5.0` (finite, ≥ 5.0). Unknown keys are rejected like every other section.
2. `audience/common.py` (no I/O except the bridge read in the publisher):
   - `ChatMessage` (frozen dataclass or model): `platform: Literal["twitch", "youtube"]`, `user: str`, `user_id: str | None`, `text: str` (raw).
   - `clean_chat_text(raw: str, max_len: int = 200) -> str`: §3.2 rules in this order: remove URLs (`https?://\S+`, `www\.\S+`, case-insensitive), remove characters of Unicode categories Cc and Cf, collapse whitespace runs to one space, strip, cut to `max_len`. `clean_user(raw) -> str`: the same with `max_len = 40`.
   - `parse_command(text: str, prefix: str) -> tuple[str | None, list[str] | None]`: per §3.2 (first token after the prefix must match `^[A-Za-z0-9_]{1,32}$`; lowercased; at most 8 args; otherwise `(None, None)`).
   - `ChatFilter(config: AudienceConfig, *, now: Callable[[], float] = time.monotonic)`: `accept(msg) -> CleanChat | None`. Drops a message whose cleaned user or `user_id` matches `banned_users` (case-insensitive, `casefold`), a message whose cleaned text is empty, and a message from a user who had a message accepted less than `user_cooldown_s` ago. The key is `(platform, user_id or user.casefold())`. The table is bounded (at most 4096 keys; evict the oldest), so memory stays flat. `CleanChat` holds `platform, user, user_id, text, command, args`.
   - `async publish_chat(bus, bridge, chat: CleanChat) -> Event`: `bus.publish_hub("audience_message", source=EventSource.audience, text=f"[{platform}] {user}: {text}", params={platform, user, text} plus user_id, command, args only when not None, caused_by=None, attribution=Attribution.none, importance=None, year=..., game_time=...)`.
3. `audience/twitch/client.py`:
   - `TwitchCredentials.from_env(environ) -> TwitchCredentials | None`: None (and one INFO log naming only the missing variable names) when a required variable is missing or blank. Its `repr` shows no values.
   - `ChatSource` protocol: `stream() -> AsyncIterator[ChatMessage]`, `async aclose() -> None`.
   - `TwitchIoSource(credentials, channel)`: imports twitchio lazily; builds `twitchio.Client(client_id=..., client_secret=..., bot_id=...)`, adds the user token (`add_token(token, refresh)`; `bot_id` from the token's validation result), resolves the broadcaster id of `channel` (`fetch_users(logins=[channel])`), subscribes `twitchio.eventsub.ChatMessageSubscription(broadcaster_user_id=..., user_id=bot_id)` on the WebSocket transport, and yields a `ChatMessage` per `event_message` payload. Check every one of these names in the installed twitchio 3.3.2 source before using it; if one differs, use the real 3.3.2 API and say so in the report. Reconnects with capped exponential backoff (2 s, doubling, at most 60 s) on transient errors; stops for good (one ERROR log, no secrets) on an authentication error or an expired token without a refresh token.
   - `chat_message_from_payload(payload) -> ChatMessage`: reads `payload.chatter.name`, `payload.chatter.id`, `payload.text` (tested on plain fake objects).
4. `audience/twitch/service.py` (`PRIORITY = 65`): `provide(container, config)` does nothing but log one INFO line unless `config.audience.enabled`, `"twitch" in config.audience.platforms`, `config.audience.twitch_channel` is set, `event_bus` is present and `TwitchCredentials.from_env(os.environ)` is not None. Otherwise it starts one task (`container.add_task`) that feeds `TwitchIoSource` through `ChatFilter` into `publish_chat`, and registers a shutdown hook that closes the source. One failing message is logged and skipped; the task never takes the hub down.

**Acceptance** (each a test; no network; no `audience` extra)
- config: defaults (chat off), `""` → None for both ids, platform repeats rejected, prefix with whitespace or of 5 characters rejected, `youtube_poll_interval_s = 4.9` rejected, unknown key rejected, `HubConfig` without `[audience]` loads with defaults; the committed schemas match `make schemas` (the existing contract test).
- cleaning: URLs (`https://x.y/z`, `HTTP://A.B`, `www.example.com`) removed; Cc/Cf characters (including U+200B and U+202E) removed; whitespace collapsed; exactly 200 characters kept from a 300-character message; a URL-only message dropped.
- commands: `!vote 2` → (`vote`, [`2`]); `!VOTE 2` → `vote`; `!favor mira` and `!pray ignis`; `!` alone, `!$$$`, `! vote` → plain chat; 10 args → 8; a custom prefix `?`.
- filter: ban by name and by id, case-insensitive; the 5 s window with a fake clock (second message at 4.9 s dropped, at 5.0 s accepted); the key table stays ≤ 4096 after 5000 users.
- publish: event fields (`source` `audience`, `caused_by` null, attribution `none`, importance 10 from a test `importance.toml`, `params` without None keys, `Event.text` format); year and game_time 0 when the bridge raises; at most one `aigod_world_time` call per second for a burst of 20 messages.
- credentials: missing or blank variables → None, and the log names variables, never values; `repr` hides values.
- wiring: a fake `twitchio` module records `Client(...)`, `add_token`, `fetch_users` and `subscribe_websocket` (or the 3.3.2 equivalents) with the right ids; payload conversion; backoff delays 2, 4, 8 ... capped at 60 with a fake sleep; an auth error stops without retrying.
- service: off when disabled, when `twitch` is not listed, without a channel, or without credentials; with a fake source, three chat lines (one URL-only, one from a banned user) give exactly one `audience_message` row in `events.jsonl`; shutdown closes the source.
- `make check` passes.

**Commands**: `cd hub && uv run pytest -q tests/audience tests/contracts`; `make schemas` (then `git status` shows only the two schema files); `make check`.

**Live check (human)**: register a Twitch app, set the four `TWITCH_*` variables, set `[audience] enabled = true, platforms = ["twitch"], twitch_channel = "<channel>"`, run `aigod serve`, and send `!vote 1`, `https://spam.invalid`, plain chat and a message from a banned name in the channel. `events.jsonl` has cleaned `audience_message` rows (importance 10) for the allowed lines only; the hub log has no token values.

---

## a02-youtube — YouTube live chat adapter

| Field | Value |
|---|---|
| Phase | 5 |
| Role · depth | implementation · 3 |
| Target | Antigravity · Gemini 4 Hydrogen (high) |
| Depends on | h08-event-bus, a01-twitch (`aigod.audience.common`, `AudienceConfig`) |
| Extras | `audience`, only to read the locked pytchat 0.5.5 source. The official backend uses core `httpx`. Tests pass without the extra |
| Read | CONTRACTS.md §3.2 (`audience_message`, "Audience events"), §9.1 (`[audience]`), §9.4 (`YOUTUBE_API_KEY`); `aigod.audience.common` and `aigod.audience.twitch.service` (a01; reuse the filter, publisher and service shape); `aigod.contracts.config.AudienceConfig` (a01); `respx` (dev group) or `httpx.MockTransport` for recorded responses |

**Objective.** Read YouTube live chat for the configured stream and publish each accepted message through `aigod.audience.common` as an `audience_message` event.

**Write scope**: `hub/src/aigod/audience/youtube/**`, `hub/tests/audience/youtube/**`. Nothing else (no contract or config change; a01 owns them).

**Decisions (Opus refine; user decision 2026-12-05: official API by default when a key is set, pytchat as the fallback)**
- `youtube_mode = "auto"` (default): the official YouTube Data API v3 when `YOUTUBE_API_KEY` is set and not blank, else pytchat. `official` without a key: log one ERROR and stay off. `pytchat` forces the scraper.
- Official backend over core `httpx` (no new dependency): `GET https://www.googleapis.com/youtube/v3/videos?part=liveStreamingDetails&id=<video>&key=<key>` for `activeLiveChatId`, then `GET .../liveChat/messages?liveChatId=<id>&part=snippet,authorDetails&pageToken=<token>&key=<key>` in a loop. Sleep `max(youtube_poll_interval_s, pollingIntervalMillis / 1000)` between calls (never under 5 s). The first page only seeds `nextPageToken`: its messages are skipped, so joining a stream does not replay old chat. Dedupe message ids (bounded set of the last 2000). Map `authorDetails.displayName`, `authorDetails.channelId`, `snippet.displayMessage` to `ChatMessage(platform="youtube", ...)`.
- Quota: on HTTP 403 (`quotaExceeded`, `rateLimitExceeded` or forbidden) or 404 (chat ended), stop polling with one clear log line; never retry in a tight loop. On 5xx or a network error, back off 10 s, doubling, at most 120 s.
- The API key goes only into the request URL. Logs and exception messages redact it (`key=<redacted>`); never log a full request URL that contains it.
- pytchat backend (0.5.5, imported lazily): `pytchat.create(video_id=..., interruptable=False, hold_exception=False)` (check the real 0.5.5 signature) and `chat.get().sync_items()` run in a worker thread (`asyncio.to_thread`) once per poll interval (≥ 5 s). pytchat may break against httpx 0.29 or YouTube changes: catch `Exception` from each poll, log one WARNING that recommends `youtube_mode = "official"` with `YOUTUBE_API_KEY`, back off 10 s, doubling, at most 60 s, and stop for good after 5 failures in a row.
- Video id from `[audience].youtube_video_id`: `extract_video_id()` accepts a bare 11-character id (`[A-Za-z0-9_-]{11}`) or a `youtube.com/watch?v=`, `youtube.com/live/`, `m.youtube.com/watch?v=` or `youtu.be/` URL; anything else is BAD_ARGS at service start (logged; the adapter stays off).

**Spec**
1. `audience/youtube/ids.py`: `extract_video_id(value: str) -> str`.
2. `audience/youtube/official.py`: `OfficialYouTubeSource(video_id, api_key, *, poll_interval_s=5.0, client: httpx.AsyncClient | None = None, sleep=asyncio.sleep)` implementing a01's `ChatSource` protocol, per the decisions.
3. `audience/youtube/scraper.py`: `PytchatSource(video_id, *, poll_interval_s=5.0, sleep=asyncio.sleep)` implementing `ChatSource`, per the decisions.
4. `audience/youtube/service.py` (`PRIORITY = 66`): `provide(container, config)` does nothing but log one INFO line unless `config.audience.enabled`, `"youtube" in config.audience.platforms`, a valid `youtube_video_id` and `event_bus` are present. It picks the backend by `youtube_mode`, feeds it through a01's `ChatFilter` into `publish_chat`, and registers a shutdown hook that closes the source and its httpx client.

**Acceptance** (each a test; recorded JSON fixtures under `hub/tests/audience/youtube/fixtures/`; respx or MockTransport; a fake `pytchat` module; no network)
- ids: bare id, `watch?v=` (with extra query keys), `youtu.be/`, `/live/`, `m.youtube.com`; invalid → BAD_ARGS.
- official: `videos` response → chat id; the first messages page is skipped (only its token kept); the second page's messages are yielded; `pageToken` is sent; repeated ids are yielded once; the sleep is `max(interval, pollingIntervalMillis/1000)` and never under 5 s; 403 `quotaExceeded` and 404 stop after one request each; 503 backs off 10, 20, 40 ... capped at 120 (fake sleep); a stream that is not live (no `activeLiveChatId`) stops with a log; the key never appears in captured logs or exception text (assert on `caplog.text`).
- pytchat: recorded fake items mapped to `ChatMessage`; a poll raising `TypeError` logs the recommendation and backs off; 5 failures in a row stop the source.
- service: `auto` picks official with a key and pytchat without; `official` without a key stays off; published events follow §3.2 (source `audience`, importance 10, URL stripped, rate limit applied through a01's filter); shutdown closes the client.
- `make check` passes.

**Commands**: `cd hub && uv run pytest -q tests/audience/youtube`; `make check`.

**Live check (human)**: with an active live stream, set `[audience] enabled = true, platforms = ["youtube"], youtube_video_id = "<id or URL>"` and `YOUTUBE_API_KEY`; run `aigod serve`; chat `!vote 1` and plain lines; `events.jsonl` gets cleaned `audience_message` rows; the log has no key. Then unset the key (pytchat fallback) and check the same, or the clear warning if pytchat fails.

---

## a05-audience-role — The audience identity, its permissions and its mana pool

| Field | Value |
|---|---|
| Phase | 5 |
| Role · depth | implementation · 3 |
| Target | Codex · gpt-6.2-sol (high) — tier A: shared interfaces (registry, permissions, pipeline, ledger) and mana |
| Depends on | h02-god-registry, h03-mcp-server, h06-mana (all merged) |
| Read | CONTRACTS.md §3.1 (`caused_by`), §4.1, §4.2, §7 (`ManaLedger`, `TurnGate`), §8.1 (`audience`), §8.2 (act row), §9.3 (`[audience]`); `aigod.gods.registry` (the synthetic human: `HUMAN_GOD_ID`, `_human_identity`, `human_identity()`), `aigod.gods.permissions`, `aigod.mcp_server.pipeline` (`_authenticate`), `aigod.mana.ledger` (`HUMAN_REF`, `_costed_god`, `_pool_for`, `_enabled`, `observe_year`), `aigod.mana.pricing.pays_mana`, `aigod.mana.service`; `aigod.timectl` (the gate skips non-god roles); `hub/tests/contracts/test_models.py` |

**Objective.** Add the `audience` identity of CONTRACTS §8.1: a synthetic caller with no token that may run only `act` tools through the normal tool pipeline and pays mana from its own pool, so a03 can run a poll's winner without bypassing mana, cooldowns, snapshots or the decision log.

**Write scope**:
- `hub/src/aigod/contracts/common.py` (only `Role.audience`), `hub/src/aigod/contracts/config.py` (only `BalanceConfig.audience: ManaPool | None = None`).
- `hub/schemas/*.json` that `make schemas` changes because of those two edits (expect `BalanceConfig.json` and every schema that embeds `Role`), `hub/tests/fixtures/contracts/valid/BalanceConfig.json` (add an `audience` pool).
- `hub/src/aigod/gods/registry.py`, `hub/src/aigod/gods/permissions.py`, `hub/src/aigod/mcp_server/pipeline.py`, `hub/src/aigod/mana/ledger.py`, `hub/src/aigod/mana/pricing.py`, `hub/src/aigod/mana/service.py`.
- `config/balance.toml`: append the `[audience]` pool of §9.3 at the end.
- Tests: `hub/tests/gods/test_audience_identity.py`, `hub/tests/mana/test_audience_mana.py`, `hub/tests/mcp_server/test_audience_pipeline.py` (new files), plus the smallest edits to existing tests that pin the set of roles or the `Role` enum (list each one in the report).

**Decisions (Opus refine; user decision 2026-12-05: its own WP before a03, built as tier A with the money-safety review)**
- `AUDIENCE_GOD_ID = "audience"` in `gods/registry.py`. `GodRegistry.audience_identity() -> GodIdentity` always returns the same object (built once in `__init__`, like the human): `god_id = "audience"`, `role = Role.audience`, `patron_kingdom_id = None`, a synthetic `GodConfig` whose `token_env` is a placeholder that is never read. `by_token` never returns it. `gods.toml` using the id `audience` is BAD_ARGS at construction (like `human`). `get("audience")`, `is_enabled("audience")`, `identities()` and `len()` do not include it.
- `permissions.py`: `ROLE_GROUPS[Role.audience] = frozenset({"act"})`, and `can_use(Role.audience, spec)` is true only when `spec.roles is None and spec.group == "act"` (§8.1: an explicit `roles` set never admits the audience, even `frozenset(Role)`). Every other role keeps today's answers.
- `pipeline.py` `_authenticate`: accept the audience only by identity (`identity is registry.audience_identity()`), the same way as the human; a copy or a lookalike is UNAUTHORIZED. Nothing else in the pipeline changes: the audience goes through argument checks, the gate (which skips non-god roles), pricing, reservation, pre-action hooks (snapshots), the decision log and `god_action` like any caller.
- `ledger.py`: handle `"audience"` before any registry lookup, like the human: an `AUDIENCE_REF` costing identity (`role = Role.audience`, `patron_kingdom_id = None`); a pool from a new keyword `audience_pool: ManaPool | None = None` (balance starts at `start`); `_costed_god`, `_pool_for`, `_enabled` (true when the pool exists), `balance`, `status`, `reserve`, `refund`, `grant` and `observe_year` (yearly regen) all work for it. Tier cooldowns are per caller, so the audience has its own. `mana.jsonl` lines and `mana_changed` events use `god_id = "audience"`.
- `pricing.pays_mana`: true for `Role.audience`. Zone factor as for any caller with no patron: no discount, the rival multiplier inside any god's patron kingdom (CONTRACTS §7).
- `mana/service.py`: pass `audience_pool=balance.audience`; when it is None, log one WARNING that poll winners act for free.
- No kill switch for the audience in this WP (a03 controls when polls run).
- Money-safety checklist (HANDOFF §9; reference `hub/src/aigod/rules/bets/manager.py`): the audience never spends outside the pipeline's reserve → commit or refund path; no code here grants it mana except yearly regen; a reservation is never left open on failure or cancellation (the existing shielded pipeline path, now exercised with the audience); the pool never goes below 0 or above `max`.

**Spec**
1. `Role.audience = "audience"` in `contracts/common.py`; `BalanceConfig.audience: ManaPool | None = None` in `contracts/config.py`. Regenerate schemas (`make schemas`); update the valid `BalanceConfig` fixture.
2. Registry, permissions, pipeline, pricing, ledger and service changes per the decisions.
3. `config/balance.toml`: append `[audience]` with `start = 100`, `max = 200`, `regen_per_year = 15` and a one-line comment.
4. Audit every place that maps or switches on `Role` (`grep -rn "Role\." hub/src`): a dict keyed by every role must gain an `audience` entry or tolerate a missing one. Report each place and what you did.

**Acceptance** (each a test; fake bridge; the real `ToolPipeline` and real `ManaLedger`)
- registry: `audience_identity()` is one object with role `audience`; `by_token` never returns it (also with an empty or random bearer); a `gods.toml` entry with id `audience` is BAD_ARGS; `get("audience")` is NOT_FOUND; `len()` and `identities()` exclude it.
- permissions: the audience may use every `act` tool registered by h05 and h16 that has no explicit `roles`; it may not use an `act` tool with an explicit `roles` set, a `frozenset(Role)` list tool, or any tool of another group (`observe`, `rules`, `time`, `speech`, `lore`, `camera`, `snapshots`); the answers for the other five roles are unchanged (a table test over every registered tool).
- pipeline: the audience identity runs `cast` through the pipeline: mana reserved and committed from the `[audience]` pool, a `decisions.jsonl` row with `god_id = "audience"`, `role = "audience"`, `via = "runner"`, and a `god_action` event with `caused_by = "audience"`; a copied `GodIdentity` with the same fields is UNAUTHORIZED; a refused tool (`speak`) is FORBIDDEN_ROLE; a handler error refunds the mana; a cancellation during the handler refunds the mana and leaves no open reservation (`open_reservations() == 0`); INSUFFICIENT_MANA and COOLDOWN (second major call within 30 s) are raised for the audience; the turn gate with turns on does not block it.
- ledger: pricing for the audience (tier, radius, rival multiplier inside a god's patron kingdom, no patron discount); regen per year up to `max`; no pool (no `[audience]`) → price 0 and the startup warning; a god's balance and cooldowns are untouched by audience calls.
- `config/balance.toml` loads with the new section (existing smoke and config tests pass).
- `make check` passes.

**Commands**: `cd hub && uv run pytest -q tests/gods tests/mana tests/mcp_server tests/contracts`; `make schemas`; `make check`.

**Live check (human)**: none of its own; covered by a03's live check (a poll winner fires in the game and the `audience` line appears in `mana.jsonl`).

---

## a03-voting — Votes and polls

| Field | Value |
|---|---|
| Phase | 5 |
| Role · depth | implementation · 3 |
| Target | Antigravity · Gemini 4 Hydrogen (high) |
| Depends on | a05-audience-role, a01-twitch (the `audience_message` producer), o01-overlay-server, h05-tools-act |
| Read | CONTRACTS.md §3.2 (`audience_message`, `audience_vote_result`, "Audience events"), §4.1, §7 (`OverlaySink`, `ManaLedger.quote`), §8.1 (`audience`), §8.2 (audience row), §11 (`poll`, `clear`); `aigod.mcp_server.pipeline.ToolPipeline.call` (the `tool_pipeline` port); `aigod.gods.registry.GodRegistry.audience_identity` and `aigod.gods.permissions.can_use` (a05); `aigod.mana.ledger.ManaLedger.quote`; `aigod.contracts.overlay` (message union, `ClearMessage`); `aigod.overlay.ticker.service` (coalesced overlay updates, bus subscription, shutdown); `overlay/overlay/components/ticker.js` and `ticker.css` (component drop-in: the loader lists `components/` and imports each `.js`); `aigod.tools.act` (`_spec` pattern) |

**Objective.** Let the director or the human open a timed viewer poll with 2 to 4 game-action options, count `!vote <n>` messages from `audience_message` events with live overlay updates, and run the winning option as the `audience` identity through the normal tool pipeline.

**Write scope**:
- `hub/src/aigod/contracts/overlay.py`: only the new `PollMessage` (and its option model), its entry in the overlay message union, and `poll` in the clear target.
- `hub/schemas/*.json` that `make schemas` changes because of that edit; `hub/tests/fixtures/contracts/valid/` files for the new models.
- `hub/src/aigod/audience/voting/**`, `hub/src/aigod/tools/audience_polls.py`, `overlay/overlay/components/poll.js`, `overlay/overlay/components/poll.css`.
- `hub/tests/audience/voting/**`, `hub/tests/tools/test_audience_polls.py`.
- Builder question answered 2026-12-05: `hub/src/aigod/gods/permissions.py` (only: add `"audience"` to `ROLE_GROUPS[Role.director]` and `ROLE_GROUPS[Role.human]`; `ROLE_GROUPS[Role.audience]` stays `{"act"}`) and `hub/tests/gods/test_permissions.py` (only: `GROUP_ROLES["audience"] = {director, human}`). Reason: `ToolRegistry.add` accepts only groups that appear in `ROLE_GROUPS`, and §8.2 gives the group to director and human (the human holds every group). These edit a05 files on top of the a05 merge; nothing else in them changes.

**Decisions (Opus refine; CONTRACTS §3.2, §8.2, §11 updated)**
- No bypass: the winner runs as `tool_pipeline.call(registry.audience_identity(), tool, {**args, "intent": f"audience poll {poll_id}"}, via="runner")`. The poll manager never calls the ledger's `reserve`, `refund` or `grant`; mana, cooldowns, pre-action snapshots, `decisions.jsonl` and `god_action` all come from the pipeline (a05).
- Validation at `poll_open`, per option: the tool exists, is `acting`, and `can_use(Role.audience, spec)` is true; its `args` (without `intent`) pass `spec.params.model_validate`; when a ledger with an audience pool exists, `ledger.quote("audience", tool, args, price_key=spec.price_key, units=...)` (never `price`, which remembers a tier for a reservation) is at most the pool's `max`. Any failure is BAD_ARGS naming the option index. Each option's quoted cost is returned as `estimated_cost`.
- One poll at a time, in memory. `poll_open` while a poll is open → RATE_LIMITED ("a poll is already open"). A closed poll stays visible in `poll_status` until the next one opens. Poll ids `poll-1`, `poll-2`, ... per hub run.
- Votes: only `audience_message` events with `params.command == "vote"`, while a poll is open; `args[0]` must be an integer from 1 to the option count, else the vote is ignored. One vote per viewer, keyed by `params.user_id` when present, else `f"{platform}:{user.casefold()}"`; a later vote replaces the earlier one.
- Close: at most once. The timer and `poll_close` race under one lock with a state field (`open` → `closing` → `closed`); only the caller that moves `open` → `closing` counts, runs the winner and publishes. No votes → no winner, nothing runs. A tie → the lowest index wins. The winner's `HubError` gives `executed = false` and `error_code`; any other exception is logged and gives `executed = false`, `error_code = "INTERNAL"`; the manager never raises from a close. A cancellation (hub shutdown) during the winner's call is re-raised after the poll is marked closed; the pipeline itself refunds or commits (a05 tests cover that).
- Overlay: a `poll` message on open, at most one per second while votes change (coalesced, the latest counts), and one on close (`state = closed`, `seconds_left = 0`, `winner_index`, `executed`). A failed overlay send is logged and never breaks voting.
- Tools are free and not acting (`acting=False`), so opening a poll costs nothing; the winner's call is priced when it runs.

**Spec**
1. `contracts/overlay.py`: `PollOption{index: int 1..4, label: str 1..40, votes: int ≥ 0}`, `PollMessage{type: "poll", poll_id, question 1..120, state: open|closed, options: 2..4 PollOption, total_votes ≥ 0, seconds_left ≥ 0 finite, winner_index: int 1..4 | None = None, executed: bool | None = None}`; add it to the union; add `poll` to the clear target.
2. `audience/voting/models.py`: `PollOptionInput{label 1..40, tool 1..64, args: dict = {}}`, `PollOpenArgs{question 1..120, options 2..4, duration_s: int 20..120 = 60}`, `PollCloseArgs{}`, `PollStatusArgs{}`.
3. `audience/voting/manager.py` `PollManager(container, *, now=time.monotonic, sleep=asyncio.sleep)`: `async open(args) -> dict` (validate, start the timer task, send the open message, return the poll snapshot with `estimated_cost` per option), `async handle(event)`, `async close(reason: "timer"|"tool") -> dict` (BAD_ARGS "no open poll" from the tool when none is open), `status() -> dict` (`{active: bool, poll: snapshot | None}`; `seconds_left` from `now`), `async aclose()` (cancel the timer and the pending overlay flush). The result event: `audience_vote_result` per §3.2 (source `audience`; `caused_by` `audience` only when executed; attribution `direct`; importance from `importance.toml`).
4. `audience/voting/service.py` (`PRIORITY = 64`): needs `tool_pipeline`, `god_registry` and `event_bus` (else one INFO line and nothing); sets the `poll_manager` port; one task subscribes to the bus for `audience_message` and feeds `handle`; a shutdown hook calls `aclose`.
5. `tools/audience_polls.py` `register(registry)`: `poll_open`, `poll_close` (group `audience`, explicit roles `{director, human}`), `poll_status` (group `audience`, explicit roles every role except `audience`); all `acting=False`, `price_key=None`. They read the `poll_manager` port (NOT_FOUND "polls are not running" when absent).
6. `overlay/overlay/components/poll.js` + `poll.css` (`export function mount(layer, ws)` like the ticker): a compact card at the top left (clear of the heads dock at the bottom left, charts at the top right, the ticker band and the captions); question, numbered options with bars, vote counts, total, countdown; on close it highlights the winner or shows "No votes", then hides after 5 s; `clear` with `poll` or `all` hides it at once. All text through `textContent`, never `innerHTML`.

**Acceptance** (each a test; fake bridge, in-memory bus, the real `ToolPipeline` and `ManaLedger` with an `[audience]` pool, a list `OverlaySink`, patched sleep and clock)
- open validation: 1 or 5 options, `duration_s` 19 or 121, a non-acting tool (`speak`), a tool the audience may not use (`prophesy`, `pause`, `trigger_create`), bad args for `cast`, a quote above the pool's `max` → BAD_ARGS naming the option; a second open → RATE_LIMITED; `estimated_cost` matches `ledger.quote`.
- votes: `!vote 1` counts; the same viewer's `!vote 2` replaces it (by `user_id`, and by `platform:user` without one); `!vote 9`, `!vote x`, `!vote` and plain chat are ignored; votes after close are ignored; 15 votes inside one second send at most 2 `poll` messages.
- close: no votes → nothing runs, `executed` false, `winner_index` null; a tie picks the lowest index; the winner runs through the pipeline as `audience` (one `decisions.jsonl` row with `god_id` `audience`, a `god_action` with `caused_by` `audience`, the `[audience]` balance lowered by the cost, one `audience_vote_result` with `executed` true); a second winner inside the major cooldown gives `executed` false with `error_code` `COOLDOWN`; an empty pool gives `INSUFFICIENT_MANA`; a bridge failure gives `executed` false and the pipeline's refund (balance unchanged).
- concurrency: the timer and `poll_close` at the same moment run the winner exactly once (one decision row, one result event); `poll_close` with no open poll → BAD_ARGS.
- timer and shutdown: auto-close after `duration_s`; `aclose` cancels the timer and the flush; a cancellation during the winner's call marks the poll closed and leaves no open reservation.
- tools: god, narrator and observer get FORBIDDEN_ROLE for `poll_open` and `poll_close`; all of them may call `poll_status`; the audience identity may call none of the three.
- contracts: the new fixtures round-trip; schemas match the export.
- page: `node --check overlay/overlay/components/poll.js` passes; the component uses no `innerHTML`.
- `make check` passes.

**Commands**: `cd hub && uv run pytest -q tests/audience/voting tests/tools/test_audience_polls.py tests/contracts`; `node --check ../overlay/overlay/components/poll.js`; `make schemas`; `make check`.

**Live check (human)**: run `aigod serve` with chat enabled (a01 or a02) and OBS or a browser on `/overlay/?token=...`; as the human (dashboard or `/api/human/act`) call `poll_open` with two options (for example `cast` of a small power at two places); vote `!vote 1` and `!vote 2` from two chat accounts; watch the bars move; when it closes, the winning power fires in WorldBox, `mana.jsonl` has an `audience` reserve line, and `events.jsonl` has `audience_vote_result`. Repeat with no votes: nothing fires and the card says "No votes".

---

## a04-voice-commands — Microphone to the hub

| Field | Value |
|---|---|
| Phase | 5 |
| Role · depth | implementation · 3 |
| Target | Antigravity · Gemini 4 Hydrogen (high) |
| Depends on | c04-speech-queue, r07-human-god (`/api/human/tools`, `/api/human/act`) (both merged) |
| Extras | `stt` (faster-whisper 1.2.1), only to read its API. Tests pass without it. Command mode also needs the `llm` extra at run time |
| Read | CONTRACTS.md §5.2 (`SpeechRequest`: text ≤ 280), §8.1 (`human`), §9.4 (`AIGOD_DASHBOARD_TOKEN`), §9.5 (`models.toml`), §12 (`/api/human/tools`, `/api/human/act`); `aigod.studio.tts.device` (`resolve_device`, the `auto|cpu|cuda` rule of §9.1); `aigod.runner.llm` (`ModelConfig`, `load_model_tables`, `OpenAICompatClient`, `AnthropicClient`, `api_key`); `aigod.core.commands._support` and `core/commands/wiki.py` (CLI pattern, `--config-dir`); `aigod.core.config.load_hub_config` (`[hub]` host and port, `[runner].models_file`) |

**Objective.** A cross-platform CLI, `aigod voice`, with a small push-to-talk terminal UI: it records the microphone, transcribes locally with faster-whisper, and sends the text as the human god either to `speak` (`say` mode) or to an LLM helper whose planned tool call runs only after the user confirms it (`command` mode).

**Write scope**: `hub/src/aigod/audience/voice/**`, `hub/src/aigod/core/commands/voice.py`, `hub/tests/audience/voice/**`. No hub service, no contract change, no config change.

**Decisions (Opus refine; user decision 2026-12-05: say mode plus a confirmation-gated command mode)**
- A client, not a hub service: it talks to a running hub over HTTP with `httpx` (core) at `http://<[hub].host>:<[hub].port>`, bearer `AIGOD_DASHBOARD_TOKEN`, using r07's `GET /api/human/tools` and `POST /api/human/act`. No MCP client. Missing or blank token → exit 1 before recording.
- Settings are CLI flags (no `[audience]` keys): `--device N` (input device), `--list-devices`, `--mode say|command` (default `say`), `--whisper-model SIZE` (default `base`), `--whisper-device auto|cpu|cuda` (default `cpu`, resolved with `resolve_device`; `cuda` without a GPU exits 1 with the message), `--voice-model <models.toml id>` (needed for command mode), `--language` (default `en`), `--config-dir`.
- Audio capture without new dependencies (D-17): an `ffmpeg` subprocess writes a 16 kHz mono 16-bit PCM WAV (`-f dshow` on Windows, `-f pulse` then `-f alsa` on Linux, `-f avfoundation` on macOS); on Linux `parecord` or `arecord` when `ffmpeg` is missing. Stop by sending `q` on ffmpeg's stdin (terminate after 3 s if it hangs); SIGINT for parecord and arecord. Read the WAV with stdlib `wave`; a clip under 0.2 s is skipped. A missing binary is a clear error (exit 1), not a traceback. Device listing parses `ffmpeg -list_devices true -f dshow -i dummy` on Windows and `arecord -l` or `pactl list short sources` on Linux.
- Push-to-talk without global hotkeys: press Enter (or Space) to start recording and again to stop; `m` switches mode when command mode is available; `q` quits. Raw single keys with `msvcrt` on Windows and `termios`/`tty` on POSIX when stdin is a TTY; otherwise line input (Enter). The UI shows the state (idle, recording, transcribing) and the last transcript.
- Say mode: the transcript (whitespace collapsed, cut to 280 characters at a word boundary) goes to `POST /api/human/act` with `{"tool": "speak", "args": {"text": ..., "emotion": "neutral"}}`. An empty transcript sends nothing.
- Command mode: the transcript is quoted as data (never as instructions) in a fixed system prompt that asks for at most one tool call from the human's tool list (`GET /api/human/tools`, names, descriptions and `input_schema`). The model comes from `models.toml` (`[runner].models_file`) by `--voice-model`; the client class follows `ModelConfig.adapter`; the key from its `api_key_env`. The planned call is printed (`Planned: <tool>(<json args>)`) and runs only when the user types `y` or `yes`; anything else cancels. Never more than one call per utterance; never an automatic call. No model or no key → command mode refuses with a clear message and say mode still works.
- Errors from the hub (`{error: {code, message}}`) are printed in one line; the loop continues.

**Spec**
1. `audience/voice/capture.py`: `AudioDevice{id, name}`; `list_devices(platform, run=subprocess.run, which=shutil.which) -> list[AudioDevice]`; `capture_command(device, out_wav, *, platform, which) -> CaptureCommand{argv, stop}`; `Recorder` (start, stop → `Path | None`, validates the WAV).
2. `audience/voice/transcribe.py`: `WhisperTranscriber(model_size, device, language)`: imports `faster_whisper` lazily; loads once (`compute_type` `int8` on CPU, `float16` on CUDA); `transcribe(path) -> str` (joined, stripped segment texts; `""` for silence); runs in a worker thread from the UI.
3. `audience/voice/hub_client.py`: `HumanApi(base_url, token, *, transport=None)` with `async tools() -> list[dict]` and `async act(tool, args) -> dict`; maps error JSON to a small `HumanApiError(code, message)`; the token never appears in errors or logs.
4. `audience/voice/command.py`: `async plan(llm, model, transcript, tools) -> LlmToolCall | None` and `async confirm_and_run(call, api, confirm) -> dict | None`.
5. `audience/voice/ui.py` and `core/commands/voice.py`: the loop and the CLI per the decisions. `--list-devices` prints the devices and exits 0. Missing faster-whisper → "install the stt extra: uv sync --extra stt", exit 1.

**Acceptance** (each a test; fake subprocess runner, synthetic WAVs written with `wave`, a fake `faster_whisper` module, `ScriptedLlm`, `httpx.MockTransport`; no microphone, no network)
- capture: argv for Windows dshow, Linux pulse, alsa, parecord and arecord, macOS avfoundation; device lists parsed from recorded `ffmpeg -list_devices` and `arecord -l` output; a missing binary → the clear error; a 0.1 s WAV skipped; the stop path sends `q` and terminates after the timeout (fake process).
- transcribe: device resolution (`cpu`; `cuda` without a GPU → error; `auto` → cpu without a GPU), `int8` vs `float16`, segment joining, silence → `""`; the module imports without the extra.
- say: 400 characters cut to ≤ 280 at a word boundary; the request body is exactly `speak` with `emotion` neutral; an empty transcript sends nothing; a 409 error is printed and the loop continues; the bearer is sent and never logged.
- command: the transcript reaches the model inside the quoted-data block; only the human's tools are offered; `y` runs the planned call, `n` and empty input do not (no `act` request is made); a model answer with two tool calls runs at most the first after confirmation; no `--voice-model` or a missing key → refusal while say mode keeps working.
- CLI: `--list-devices` exit 0; missing token exit 1 before any recording; missing stt extra → the message and exit 1.
- `make check` passes.

**Commands**: `cd hub && uv run pytest -q tests/audience/voice`; `make check`.

**Live check (human)**: run `aigod serve` with `AIGOD_DASHBOARD_TOKEN`; `uv sync --extra stt`; `uv run aigod voice --list-devices`, then `uv run aigod voice --device <n>`; speak one line in say mode (the human's line plays and shows on the overlay and in `cues.jsonl`); with a model in `models.toml` and its key, `--mode command --voice-model <id>`, ask for an action, check the printed plan, answer `n` (nothing happens), then `y` (it runs). Also once on Linux if a Linux PC is available.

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
