# E2 — Hub core (Python)

## Epic context

The hub is one Python process (`uv run aigod serve`). Read ARCHITECTURE.md §3–§5 for its packages, the tool call pipeline and the event flow.

**Drop-in wiring (defined by h01 and h03, used by everyone):**
- **Services.** A package that provides a service has a module `aigod/<pkg>/service.py` with `PRIORITY: int` (lower runs first) and `def provide(container: ServiceContainer, config: HubConfig) -> None`. The composition root (`aigod/core/app.py`, h01) imports every `aigod.*.service` module and calls `provide` in priority order. Port names are the Protocol names from CONTRACTS.md §7 in snake case (`bridge_port`, `event_bus`, `mana_ledger`, …). Background tasks: `provide` may call `container.add_task(coro_factory)`; the app starts them on serve. `container.config_dir: Path | None` is the config directory the CLI resolved (`--config-dir`, `AIGOD_CONFIG_DIR`, ...); services read other config files (`gods.toml`, `balance.toml`, ...) from it. `None` only in tests that build the app without the CLI. Cleanup: `container.add_shutdown_hook(fn)` registers a zero-argument callable, sync or async; on shutdown the app cancels background tasks, then calls the hooks in reverse order (awaiting async results; one failure is logged and does not stop the rest).
- **Tests.** Test folders under `hub/tests/` have no `__init__.py` (helpers are imported by bare name, e.g. `from cues_support import ...`), so every test module and helper basename must be unique across `hub/tests/`: prefix it with the package (`test_gods_service.py`, `events_support.py`), never a bare `test_service.py` or `support.py`. `conftest.py` files are exempt (pytest loads them per folder). Tests never assert the exact set of tools a role sees (tool packages add tools); assert what must and must not be listed. A test that builds a hub app needs a config folder with `gods.toml` and `importance.toml` (the events service reads it): use `aigod.core.testing.make_test_config_dir(tmp_path)`, or call `write_test_importance(folder)` next to your own `gods.toml`.
- **Tools.** A tool group is a module `aigod/tools/<group>.py` with `def register(registry: ToolRegistry) -> None` (h03 defines `ToolRegistry` and `ToolSpec`).
- **CLI.** A subcommand is a module `aigod/core/commands/<name>.py` with `def register(subparsers)` (f01).

**ToolSpec** (h03):
```python
@dataclass(frozen=True)
class ToolSpec:
    name: str                       # CONTRACTS.md §8.2
    group: str                      # observe, act, time, mana, events, history, speech, memory, rules, camera, snapshots, lore
    description: str                # shown to models; 1–3 sentences; say what it costs
    params: type[BaseModel]         # pydantic args model; acting tools include `intent: str | None`
    roles: frozenset[Role] | None   # None: use the CONTRACTS §8.2 group table (h02 can_use); a set overrides it; an empty set is rejected at registration
    acting: bool                    # True: goes through mana, snapshot hook, decision log
    price_key: str | None           # balance.toml key, or "power" to price by power_id
    handler: Callable[[ToolContext, BaseModel], Awaitable[ToolResult]]
    cost_units: Callable[[BaseModel], int] | None = None   # macros: number of stamps/segments; mana multiplies by it

@dataclass
class ToolResult:
    data: dict                      # compact JSON
    images: list[bytes] = ()        # PNG/JPEG; sent as MCP image content
```
`ToolContext` gives `god: GodIdentity`, `container`, `episode`, `clock`, and `bridge` (shortcut).

**Testing:** use the `bridge` / `fake_world` fixtures from f03. Use `FixedClock`. Never open real sockets in unit tests except where the WP says so (h03 integration test).

---

## h01-hub-skeleton — Config, bridge client, episodes, app root, CLI

| Field | Value |
|---|---|
| Phase | 0 |
| Role · depth | implementation · 3 |
| Target | Cursor · Grok 4.7 (reasoning_effort=high) |
| Depends on | f02-contracts |
| Read | ARCHITECTURE.md; CONTRACTS.md §7, §9, §10; `docs/upstream/worldbox-mcp/protocol.md` |

**Objective.** Build the hub's base: config loading, a bridge client, episode folders with JSONL writers, the service container and app root, and the CLI (`serve` placeholder, `episode`, `livecheck`).

**Write scope**: `hub/src/aigod/core/**` (except `cli.py` main structure from f01: extend it), `hub/src/aigod/bridge/**`, `hub/tests/core/**`, `hub/tests/bridge/**`.

**Spec**
1. `core/config.py`: `load_hub_config(path="config/hub.toml")`, `load_gods(path)`, `load_balance(path)`, `load_importance(path)`, `load_scenario(path)` → contract models. Expand `~` and `${ENV}`. Relative `episodes_dir` and `data_dir` resolve against the repo root (the parent of the config dir), never the working directory, so `aigod` gives the same folders from `hub/` and from the root. Search order for the config dir: `--config-dir`, `$AIGOD_CONFIG_DIR`, `./config`, `../config`.
2. `bridge/client.py`: `HubBridgeClient` implements `BridgePort` with httpx per protocol.md. Token: env named by `bridge.token_env`; if empty, read `token` from `<game.dir>/BepInEx/config/WorldBoxBridge.cfg` (INI-like `key = value` under `[Bridge]`; the file may start with a UTF-8 BOM, so read it as `utf-8-sig`). `BUSY` → retry 3 times (0.2, 0.5, 1.0 s). Connection refused → `HubError(BRIDGE_UNAVAILABLE)`. Bridge errors → `HubError(code mapped: GAME_REJECTED stays, UNKNOWN_ASSET/BAD_ARGS/OUT_OF_BOUNDS → BAD_ARGS, others → INTERNAL)` with `detail.bridge_code`, `detail.did_you_mean`. Never log the token.
3. `core/episode.py`: `Episode.create(episodes_dir, slug, scenario_id=None)` makes the folder (CONTRACTS.md §10) and `episode.json`; `Episode.open(path)`. `JsonlWriter(path)`: async `append(model)` (one line, flushed, serialized with `model_dump_json`); safe for concurrent tasks (asyncio.Lock). `JsonlReader` iterates models.
4. `core/clock.py`: `SystemClock` implements `Clock`; `rec_time()` returns None until `start_recording(at_wall)` is called. `FixedClock` for tests (in `aigod.core.testing`).
5. `core/container.py`: `ServiceContainer` (CONTRACTS §7) + `add_task`.
6. `core/app.py`: `build_app(config) -> HubApp` imports `aigod.*.service` modules, calls `provide` by priority, returns the container and a Starlette app with `/healthz` only (h03 mounts `/mcp`, o01 mounts `/ws` and static, via their own services adding routes through `container.get("http_routes")`, a list h01 creates). `run(config)` starts uvicorn on `hub.host:hub.port` and the background tasks.
7. Provide `bridge_port` (`HubBridgeClient`), `clock`, `episode` (created at serve time unless `--episode` given), `http_routes` in `core/service.py` and `bridge/service.py`.
8. CLI commands (`core/commands/`): `serve` (`--episode-slug`, `--config-dir`), `episode new|list|show`, `livecheck [--list] [wp...]` (loads `hub/livecheck/checks/*.py` by file path with `importlib.util.spec_from_file_location`, because `livecheck` is not part of the installed `aigod` package, runs `run(bridge, ask)`, prints a table, exit code 1 on any failure; `ask` prompts y/n on the terminal), `bridge ping` (calls `health` and `aigod_ping`).

**Acceptance**
- Tests: config loading with env expansion; token from cfg file fixture; BUSY retry (respx or fake app returning 503 then 200); error mapping table; JSONL append from 50 concurrent tasks gives 50 valid lines; service discovery runs `provide` in priority order (test with a temp package).
- `uv run aigod episode new --slug test` creates a folder with a valid `episode.json`.
- `uv run aigod livecheck --list` lists check modules (f04's if merged).

**Commands**: `make check-py`.

---

## h02-god-registry — Gods, tokens, roles, permissions

| Field | Value |
|---|---|
| Phase | 1 |
| Role · depth | implementation · 3 |
| Target | Cursor · Grok 4.7 (reasoning_effort=high) |
| Depends on | h01-hub-skeleton |
| Read | CONTRACTS.md §8.1, §8.2, §9.2; DECISIONS D-09, D-11 |

**Objective.** Load gods from `gods.toml`, map bearer tokens to god identities, and decide which roles may use which tool groups.

**Write scope**: `hub/src/aigod/gods/**`, `hub/tests/gods/**`.

**Spec**
1. `GodIdentity` (frozen): `god_id`, `role`, `patron_kingdom_id: int | None`, `config: GodConfig`.
2. `GodRegistry`: loads `GodsFile`; token per god from `token_env`; a god whose env var is missing is **disabled** (warning; it cannot authenticate). Lookup `by_token(token)` uses `hmac.compare_digest` against every token. Dashboard token from `AIGOD_DASHBOARD_TOKEN` maps to a synthetic `human` identity `god_id="human"`.
3. `resolve_patrons(bridge)`: for `patron_kingdom = "auto"`, assign the largest kingdom (by population from `list_kingdoms`) not already claimed, in gods.toml order. Store on identities. Publishes nothing (h08 not required). h02's service runs it in a background task once the bridge answers, and again after every `aigod_world_loaded` event when an `event_bus` exists. A missing or invalid `gods.toml` stops `serve` with a clear `HubError`; there is no gods-less mode.
4. `permissions.py`: `ROLE_GROUPS: dict[Role, frozenset[str]]` from CONTRACTS.md §8.2 (as data), plus `can_use(role, spec: ToolSpec) -> bool` (a tool's own `roles` wins over the group table when set).
5. Kill switch: `disable(god_id)` / `enable(god_id)` at runtime (dashboard uses it).
6. `service.py` provides `god_registry`.

**Acceptance**: tests for token lookup (right, wrong, disabled), auto patrons with the fake world (4 kingdoms, 2 gods → largest two), permission table matches CONTRACTS §8.2 row by row.

---

## h03-mcp-server — Multi-tenant MCP server and call pipeline

| Field | Value |
|---|---|
| Phase | 1 |
| Role · depth | implementation · 4 |
| Target | Codex · gpt-6.2-sol (reasoningEffort=high) |
| Depends on | h02-god-registry |
| Read | ARCHITECTURE.md §4; CONTRACTS.md §4.1, §7, §8; DECISIONS D-09 |

**Objective.** Serve all tools over MCP Streamable HTTP at `/mcp` with per-god bearer auth, and run every call through the pipeline in ARCHITECTURE.md §4.

**Write scope**: `hub/src/aigod/mcp_server/**`, `hub/src/aigod/tools/__init__.py`, `hub/src/aigod/tools/_registry.py`, `hub/src/aigod/tools/meta.py`, `hub/tests/mcp_server/**`.

**Spec**
1. `tools/_registry.py`: `ToolSpec`, `ToolResult`, `ToolContext`, `ToolRegistry` (add, get, list_for(identity)); `load_all()` imports every module in `aigod/tools/` except `_*.py` and calls `register`.
2. `mcp_server/pipeline.py`: `async def call(identity, tool_name, raw_args, via, *, usage: CallUsage | None = None) -> ToolResult` implementing steps 1–10. `CallUsage` (defined in `mcp_server/pipeline.py`) carries `model, tokens_in, tokens_out, usd` from the runner (h14) into the `ActionRecord`. h03's `provide` creates `pre_action_hooks` as an empty list; other services append `async hook(ctx, spec, params)` to it and never replace it. Once `ledger.commit` succeeds the action counts: nothing after it refunds (balance, record and publish are best-effort and logged). Steps use container ports if present and skip cleanly if absent: `turn_gate` (h07), `mana_ledger` (h06), `pre_action_hooks` (a list; h11 adds one), `decision_log` (h10), `event_bus` (h08). Errors are `HubError`; the pipeline refunds reserved mana on any failure after step 5.
3. `mcp_server/server.py`: MCP server using the `mcp` 2.x SDK (read its docs/source in the installed package for the current low-level server API and Streamable HTTP transport). Auth: Starlette middleware reads `Authorization: Bearer`, resolves `GodIdentity`, stores it in a contextvar; unauthenticated → HTTP 401. `list_tools` returns only tools the caller may use, with JSON schemas from the params models (`intent` described). `call_tool` → pipeline; `ToolResult.images` become image content; `HubError` → tool error content `{"error": {"code", "message", "detail"}}` with `isError: true`.
4. MCP prompts: expose `aigod/prompts` packs if the `prompt_packs` port exists (h15 provides it); otherwise none.
5. `tools/meta.py`: `whoami` (identity, role, patron, mana if available), `help` (short how-to-play text built from the caller's tool list).
6. `service.py`: provides `tool_registry` and mounts `/mcp` via `http_routes`.
7. The runner (h14) calls `pipeline.call(..., via="runner")` directly; make that the public API.

**Acceptance**
- Unit: pipeline order verified with spy ports (auth → role → turn → price → reserve → hooks → execute → commit/refund → record → respond); refund on handler error; role filtering of `list_tools`.
- Integration (real socket, random port): start the app with the fake bridge, connect with the `mcp` SDK client using two different tokens, list tools (different sets for `god` and `observer`), call `whoami`, call a tool with a wrong token → 401.

---

## h04-tools-observe — Observation tools

| Field | Value |
|---|---|
| Phase | 1 |
| Role · depth | implementation · 3 |
| Target | Cursor · DeepSeek V4.1 Flash (reasoning_effort=max) |
| Depends on | h03-mcp-server, f03-fake-bridge |
| Read | CONTRACTS.md §2, §8.2 (observe row); `docs/upstream/worldbox-mcp/command-reference.md` |

**Objective.** Give gods compact, token-cheap ways to see the world.

**Write scope**: `hub/src/aigod/tools/observe.py`, `hub/src/aigod/tools/_shaping.py`, `hub/tests/tools/test_observe.py`.

**Spec**
1. `world_overview`: year, age, speed, paused, map size, population, top 8 kingdoms (id, name, population, cities, at_war_with, patron god if any), active wars (≤ 10), the caller's mana. Target ≤ 1,500 characters of JSON.
2. `map_summary(layer=terrain|kingdom|biome)`: `aigod_map_grid` with a cell size so rows ≤ 48; include the legend with names.
3. `list_kingdoms`, `list_cities(kingdom_id?)`, `kingdom_detail(id)`, `list_wars`, `list_alliances`, `list_meta(type)`, `family_tree(actor_id)`: paginated, compact (drop color fields, round floats).
4. `find_actors(kingdom_id?, species?, notable_only=true, near?:{x,y,r}, limit≤50)`: notable = kings, city leaders, favorites, top-kills. Uses `query_actors` + `aigod_actor_get` only for notable rows.
5. `actor_detail(id)`: `aigod_actor_get`.
6. `look(x?, y?, zoom?)`: optional camera move (only if the caller's role has the camera group), then `screenshot` with `max_dimension=1024`, returned as an image.
7. `catalog(kind=powers|actors|traits|items|laws|ages|plots|war_types, filter?)`: cached per episode; `filter` is a substring.
8. `_shaping.py`: reusable helpers (truncate lists with a `more` count, round, drop nulls).

**Acceptance**: each tool tested against the fake world; size budget test (`world_overview` JSON ≤ 1,500 chars with the fixture); tools missing a bridge command (fake handler absent) return `HubError(INTERNAL, "bridge command missing: …")`, not a crash.

---

## h05-tools-act — Acting tools and brush macros

| Field | Value |
|---|---|
| Phase | 1 |
| Role · depth | implementation · 3 |
| Target | Cursor · Grok 4.7 (reasoning_effort=high) |
| Depends on | h03-mcp-server, f03-fake-bridge |
| Read | CONTRACTS.md §2.3–§2.5, §8.2 (act row), §9.3; command-reference.md (`invoke_power`, `spawn`, `paint_tile`) |

**Objective.** Let gods change the world through priced, logged tools, including multi-point brush macros.

**Write scope**: `hub/src/aigod/tools/act.py`, `hub/src/aigod/tools/_macros.py`, `hub/tests/tools/test_act.py`, `hub/tests/tools/test_macros.py`.

**Spec**
1. Tools (all `acting=True`, accept `intent`): `cast(power_id, x, y, radius?, pulses?, to?:{x,y})` → `invoke_power`; `cast_path(power_id, points[2..32], radius?)`; `cast_area(power_id, shape: rect|circle, x, y, w?, h?, r?, radius=3, density=1.0)`; `spawn(actor_id, x, y, count≤50)`; `paint(tile_id, x, y, radius?)`; `edit_actor(actor_id, name?, favorite?, add_traits?, remove_traits?)`; `set_law(law_id, enabled)`; `set_age(age_id, when)`; `start_war`, `end_war`, `make_alliance`, `dissolve_alliance`, `incite_rebellion(city_id)`.
2. `_macros.py` (pure functions, tested): `path_segments(points, max_pulses=200)` → list of `(x, y, x2, y2, pulses)` with pulses = clamp(2 × segment length, 1, 200); `area_stamps(shape, …, radius, density)` → list of points on a grid with spacing `radius × 1.5 / density`, clipped to the shape, max 64 stamps (reject above with `BAD_ARGS`).
3. `price_key`: `cast*` tools use `"power"` (h06 prices by power id, radius and pulses). `cast_path` and `cast_area` set `ToolSpec.cost_units` to a function returning the segment or stamp count, so mana multiplies the per-call price.
4. Results are compact: `{ok, accepted_count, via?, year}`.

**Acceptance**: macro tests (segment pulses, stamp grid, 64 cap); each tool hits the right bridge command with the right args (assert on `fake_world.power_log` and handler logs); bad power id surfaces `BAD_ARGS` with suggestions.

---

## h06-mana — Mana ledger and balance

| Field | Value |
|---|---|
| Phase | 1 |
| Role · depth | implementation · 3 |
| Target | Cursor · Grok 4.7 (reasoning_effort=high) |
| Depends on | h03-mcp-server |
| Read | CONTRACTS.md §4.2, §7 (ManaLedger), §9.3; DECISIONS D-10 |

**Objective.** Price every acting tool, keep each god's mana, regenerate it per in-game year, and apply cooldowns.

**Write scope**: `hub/src/aigod/mana/**`, `hub/src/aigod/tools/mana.py`, `hub/tests/mana/**`.

**Spec**
1. `pricing.py` (pure): `price(tool_name, price_key, args, balance, owner_at:(x,y)->kingdom_id|None, god) -> int`. Power tier: first matching glob in `power_tiers`, else `moderate`. Add `radius_cost_per_unit × (radius-1)`, `pulses_cost_per_10 × ceil(pulses/10)`, multiply by `spec.cost_units(args)` if the spec has it (macros). Patron discount if (x, y) is in the god's patron kingdom; rival multiplier if in another god's patron kingdom. Round up. Free roles: `human` unless `human_uses_mana`.
2. `ownership.py`: background task refreshing `aigod_map_grid(layer=kingdom, cell=4)` every 10 s into a lookup; `owner_at(x, y)`.
3. `ledger.py`: `ManaLedger` implementation; balances start at `mana.start`, capped at `mana.max`; `reserve` fails with `HubError(INSUFFICIENT_MANA, detail={needed, balance})`; cooldowns per tier (`COOLDOWN`, detail `retry_after_s`); every change appends a `ManaEntry` to `mana.jsonl` and publishes `mana_changed` if `event_bus` exists.
4. Regen: background task polls `aigod_world_time` every 2 s; for each new in-game year add `regen_per_year` to every enabled god (cap at max).
5. `tools/mana.py`: `mana_status` → `{balance, max, regen_per_year, cooldowns:{tier: seconds_left}, price_examples: {…5 common actions…}}`.
6. `service.py` provides `mana_ledger` and the two background tasks.

**Acceptance**: pricing table tests (each modifier, globs order, rounding); reserve/commit/refund sequence; cooldown; regen across a year boundary with the fake world's `advance`.

---

**From h03 (2026-12-04)**: `price` takes `price_key` and `units` from the pipeline (CONTRACTS §7). Handle `god = "human"` before any registry lookup (`registry.get("human")` raises `NOT_FOUND`).

**From h03 review (2026-12-04)**: `commit` is all-or-nothing; `refund` of an already-committed reservation raises instead of crediting twice. `balance(god)` answers for every role, including observers and `"human"` (whoami and prompts call it).

## h07-time-control — Time arbitration

| Field | Value |
|---|---|
| Phase | 1 |
| Role · depth | implementation · 2 |
| Target | Mistral Vibe · DeepSeek V4.1 Flash (thinking=high) · low-context tier |
| Depends on | h03-mcp-server |
| Read | DECISIONS D-11; CONTRACTS.md §8.2 (time row) |

**Objective.** Control pause and speed through roles, and optional turn-taking.

**Write scope**: `hub/src/aigod/timectl/**`, `hub/src/aigod/tools/time.py`, `hub/tests/timectl/**`.

**Spec**: tools `pause`, `resume`, `set_speed(speed_id)` (director, human); `request_time_change(action, speed_id?, reason)` for others: queued for the director (visible via `recent_events` as `time_changed` requests); with no director present, applied automatically at most once per 30 real seconds. Optional turn mode (`[timectl] turns = true` in hub.toml): round-robin over enabled gods, 1 acting call per turn, turn passes on the call or after 60 s; provides the `turn_gate` port (`check(identity, spec)` raises `NOT_YOUR_TURN`).

**Acceptance**: rate limit test with `FixedClock`; turn rotation test; director-only enforcement.

---

**From h03 (2026-12-04)**: the turn gate implements CONTRACTS §7 `TurnGate`; the turn passes in `settled(identity, spec, ok)`, which the pipeline calls once per call.

**From h03 review (2026-12-04)**: the pipeline calls `settled` only for calls that passed `check`; a rejected out-of-turn call never reaches `settled`.

## h08-event-bus — Events: poll, normalize, attribute, publish

| Field | Value |
|---|---|
| Phase | 1 |
| Role · depth | implementation · 3 |
| Target | Cursor · Grok 4.7 (reasoning_effort=high) |
| Depends on | h01-hub-skeleton, f03-fake-bridge |
| Read | ARCHITECTURE.md §5; CONTRACTS.md §2.2, §3, §7 (EventBus); DECISIONS D-16 |

**Objective.** Turn the game's chronicle and hub actions into one ordered event stream with text, importance and attribution.

**Write scope**: `hub/src/aigod/events/**`, `hub/tests/events/**`, `hub/tests/fakes/handlers/aigod_chronicle.py` **only if g01 has not merged yet** (then coordinate: create it; g01 will extend it).

**Spec**
1. `bus.py`: in-memory `EventBus`: `publish(event)` assigns hub `seq`, appends to `events.jsonl`, fans out to subscribers. Subscriber queues are bounded (1,000); overflow drops the oldest and counts drops. `subscribe(filter)` returns an async iterator; `EventFilter` = types (glob), min_importance, kingdom_ids, near (x, y, r), sources.
2. `poller.py`: background task calling `aigod_events_since(cursor)` every `poll_interval_s`; stores the cursor in `episode.json` (`state.chronicle_cursor`) so a restart does not duplicate; logs a warning when `dropped > 0`.
3. `normalize.py` (pure): RawEvent → Event; `text` from `templates.py` (one template per WorldLog id using `special1..3`; generic fallback); importance from `ImportanceConfig` (glob support for `worldlog_disaster_*`); `rec_time` from the clock.
4. `attribution.py` (pure + small state): keep the last 200 `god_action` events; for each new game event apply D-16 and the `[attribution]` table; direct attribution for disaster events that match the power the god cast within 60 game-seconds.
5. Hub events: `publish_hub(type, **fields)` helper for other packages.
6. `service.py` provides `event_bus` and the poller task.

**Acceptance**: normalization tests for 5 WorldLog ids; attribution tests (in range → heuristic; out of range → none; disaster match → direct); restart does not duplicate (cursor persisted); overflow drop counting.

---

## h09-subscriptions — Event tools for gods

| Field | Value |
|---|---|
| Phase | 1 |
| Role · depth | implementation · 3 |
| Target | Cursor · DeepSeek V4.1 Flash (reasoning_effort=max) |
| Depends on | h08-event-bus, h03-mcp-server |
| Read | CONTRACTS.md §3, §8.2 (events row) |

**Objective.** Let gods receive the events they care about without re-reading the world.

**Write scope**: `hub/src/aigod/tools/events.py`, `hub/src/aigod/events/subscriptions.py`, `hub/tests/tools/test_events_tools.py`.

**Spec**: `subscribe(filter)` → `subscription_id` (max 5 per god); `unsubscribe(id)`; `wait_events(subscription_id?, timeout_s ≤ 60, max ≤ 50)` returns buffered events or waits (long poll); `recent_events(after_seq?, limit ≤ 50, min_importance=40)`. Events returned to models are compact: `seq, type, year, text, x, y, caused_by, importance`. Per-god buffers survive between calls (bounded 500).

**Acceptance**: wait returns immediately when events are buffered; times out with an empty list; filter by importance and `near`; two gods have independent buffers.

---

## h10-decision-log — Action records

| Field | Value |
|---|---|
| Phase | 1 |
| Role · depth | implementation · 2 |
| Target | Mistral Vibe · GLM 5.3 (thinking=high) · low-context tier |
| Depends on | h03-mcp-server |
| Read | CONTRACTS.md §4.1 |

**Objective.** Record every acting call (who, what, why, cost, result, timing) to `decisions.jsonl`, and offer queries.

**Write scope**: `hub/src/aigod/decisions/**`, `hub/tests/decisions/**`.

**Spec**: provides the `decision_log` port the pipeline calls (`record(ActionRecord)`), an in-memory index (by god, by tool), `query(god_id?, after_seq?, limit)`, `costs()` summary (mana per god, USD/tokens per god when the runner fills them). Does NOT publish `god_action`: the pipeline (h03, x04) already publishes it with `year`, `game_time`, `x`, `y` (CONTRACTS 3.2). Implements CONTRACTS §7 `DecisionLog` (`next_seq()` sync, `record` async).

**Acceptance**: records written with all fields; query filters; `next_seq` continues after a restart and skips a torn last line; nothing published.

---

**From h03 (2026-12-04)**: implement CONTRACTS §7 `DecisionLog` including sync `next_seq()`; the pipeline uses it instead of reading `decisions.jsonl`. Resume after a torn last line.

**From h03 review (2026-12-04)**: `seq` is allocated before the call; cancelled calls leave a gap and no record. Readers tolerate gaps.

## h11-snapshots — Periodic and safety saves

| Field | Value |
|---|---|
| Phase | 1 |
| Role · depth | implementation · 3 |
| Target | Cursor · Grok 4.7 (reasoning_effort=high) |
| Depends on | h05-tools-act, h08-event-bus |
| Read | CONTRACTS.md §5.4, §9.1, §9.3 (`[destructive]`); DECISIONS D-04; command-reference.md (`save_world`, `load_world`, `get_ui_state`) |

**Objective.** Save the world every N in-game years and before destructive powers, and let the director branch from a snapshot.

**Write scope**: `hub/src/aigod/snapshots/**`, `hub/src/aigod/tools/snapshots.py`, `hub/tests/snapshots/**`.

**Spec**
1. Save names rotate: `aigod_<episode_id>_<slot>` with `slot = n % keep` so old saves are overwritten (the hub never deletes game files).
2. Periodic: on each year boundary where `year % every_years == 0`.
3. Pre-destructive: a `pre_action_hooks` entry; when the tool is `cast*` and `power_id` matches `[destructive].powers`, save first (skip if the last save is < 2 in-game years old). Refuse while `world_loading`.
4. `snapshots` tool: list; `branch_from(snapshot_id, slug)`: director/human only; loads the save and starts a **new** episode whose `episode.json` records `branched_from: {episode_id, snapshot_id}`.
5. Publish `snapshot_taken`.

**Acceptance**: rotation math; pre-destructive hook fires only for matching powers; branch creates a new episode folder.

---

## h12-stats-reader — Reader for the game's stats database

| Field | Value |
|---|---|
| Phase | 1 |
| Role · depth | implementation · 3 |
| Target | Mistral Vibe · GLM 5.3 (thinking=max) |
| Depends on | h01-hub-skeleton |
| Read | GAME_API.md §4; DECISIONS D-05; CONTRACTS.md §8.2 (history row) |

**Objective.** Read history series and summaries from a copy of `stats.s3db`.

**Write scope**: `hub/src/aigod/stats/**`, `hub/src/aigod/tools/history.py`, `hub/tests/stats/**`, `hub/tests/fixtures/stats/**`.

**Spec**
1. `snapshot_copy(path) -> Path`: copy to a temp file (retry 3× if the copy is partial or locked; check SQLite header and `PRAGMA quick_check`). Re-copy at most every 5 s; reuse otherwise.
2. `StatsReader`: `tables()`, `series(meta, id, field, interval=auto, from_year?, to_year?)` → `[(year, value)]` (auto interval: smallest table whose row count for the span ≤ 200), `latest(meta, id)` → dict, `top(meta, field, n)`, `log_messages(after_timestamp)`.
3. `years.py`: port of the year formula in GAME_API.md §4, tested with known values (t=0 → 1, t=59.9 → 1, t=60 → 2, t=125 → 3).
4. Fixture: build a small SQLite file in tests with the real column names for `KingdomYearly1`, `KingdomYearly10`, `WorldYearly1`, `WarYearly1`, `WorldLogMessage` (do not commit the user's real database).
5. Tools: `stats_series(meta, id, field, from_year?, to_year?)` (≤ 200 points), `history_summary(kingdom_id?)` (population change, wars, cities created/destroyed over the last 50 years).

**Acceptance**: tests with the fixture DB; copy retry test with a truncated file.

---

## h13-highlights — Highlight scoring

| Field | Value |
|---|---|
| Phase | 2 |
| Role · depth | implementation · 3 |
| Target | Cursor · Grok 4.7 (reasoning_effort=high) |
| Depends on | h08-event-bus, h12-stats-reader |
| Read | CONTRACTS.md §3, §5.5 |

**Objective.** Rank the most dramatic moments of an episode with time ranges and places, for the director and the editor.

**Write scope**: `hub/src/aigod/highlights/**`, `hub/src/aigod/tools/highlights.py`, `hub/tests/highlights/**`.

**Spec**: cluster events by time (≤ 3 in-game years apart) and place (≤ 40 tiles); score = sum(importance) × (1 + 0.3 × distinct gods involved) + stat shock bonus (population drop > 30 % in a kingdom within the window, from h12) + god speech bonus. Output `Highlight` list sorted by score; `title` from the top event text. `rec_time` range from event `rec_time`s with 10 s padding. Tool `highlights(limit=10)`; CLI `aigod highlights <episode_id>` writes `exports/highlights.json`.

**Acceptance**: clustering and scoring tests with a synthetic event list; deterministic output.

---

## h14-runner — In-process AI god loops

| Field | Value |
|---|---|
| Phase | 4 |
| Role · depth | implementation · 4 |
| Target | Codex · gpt-6.2-sol (reasoningEffort=high) |
| Depends on | h03-mcp-server, h09-subscriptions |
| Read | CONTRACTS.md §4.1, §7 (LlmClient), §9.2; DECISIONS D-09; DECISIONS O-03 |
| Extras | `llm` |

**Objective.** Run gods inside the hub with any OpenAI-compatible model (DeepSeek, OpenAI, Gemini via compatible endpoints, Anthropic adapter), with routine/major model routing and hard budgets.

**Write scope**: `hub/src/aigod/runner/**`, `hub/tests/runner/**`.

**Spec**
1. `llm.py`: `LlmClient` implementations: `OpenAICompatClient(base_url, api_key_env, model)` and `AnthropicClient`. Tool calling with JSON schemas from `ToolRegistry.list_for(identity)`. Token usage returned per call. Price table per model in `config/models.toml` (create an example file in this WP's scope: `hub/src/aigod/runner/models.example.toml`; the parent copies it to `config/`).
2. `loop.py`: one task per runner-enabled god: every `think_every_s`: build context (persona prompt from h15 if present, `whoami`, `wait_events` since last turn, short journal tail from c05 if present), call the **routine** model; escalate to the **major** model when a new event has importance ≥ 70 or the god's turn is a "big decision" (prophecy, war); execute returned tool calls through `pipeline.call(via="runner")`, max 6 tool calls per turn; record tokens/USD into the ActionRecord.
3. Budgets: per god `budget_usd`; stop the god at 100 % (`BUDGET_EXCEEDED`, event published), warn at 80 %. Episode-wide cap in hub.toml `[runner] episode_budget_usd`; refuse to start without it.
4. Backoff on 429/5xx; never retry a tool call that already executed.
5. `ScriptedLlm` fake for tests (returns preset tool calls).

**Acceptance**: with `ScriptedLlm` + fake bridge: a god casts, waits, speaks; escalation picks the major model; budget stop; no duplicate tool execution on LLM retry.

---

**From c01 (2026-12-04)**: `character_needed` is published once at hub start and the bus has no replay: when building a god's prompt, check `CharacterStore.exists(god_id)` and ask the god to call `create_character` first if it has no sheet; do not rely on the event alone.

## h15-persona-prompts — Persona prompt packs

| Field | Value |
|---|---|
| Phase | 1 |
| Role · depth | implementation · 2 |
| Target | Antigravity · Gemini 4 Hydrogen (thought_level=medium) |
| Depends on | h04-tools-observe, h05-tools-act |
| Read | CONTRACTS.md §8, §9.2; DECISIONS O-06 |

**Objective.** Write reusable system prompts for god personalities and expose them as MCP prompts and runner personas.

**Write scope**: `hub/src/aigod/prompts/**`, `hub/tests/prompts/**`.

**Spec**
1. Packs (Markdown with a TOML header: id, title, roles): `benevolent_gardener`, `chaotic_trickster`, `historian_narrator` (narrator role), `balance_tester`, `disaster_director` (director role), `rival_patron` (protects its patron kingdom, competes with other gods).
2. Every pack has the same sections: Identity; Goals; How the world works (mana, tiers, cooldowns, patron discount — generated from the live balance config with placeholders like `{mana.max}`); How to act well (observe → decide → act → pass `intent`); Speaking rules (≤ 2 sentences, in character, PG-13, no slurs, no real people); Tool tips (which tools to prefer, `wait_events` instead of polling).
3. `render(pack_id, identity, balance) -> str`; `prompt_packs` port listing packs for MCP prompts. The port follows the `PromptPacks` Protocol in CONTRACTS §7 (sync; h03 fetches the balance before calling `render`).

**Acceptance**: every pack renders with the example configs; no unreplaced `{...}`; length ≤ 6,000 characters each.

---

## h16-tools-act-extra — Acting tools for Phase 4 commands

| Field | Value |
|---|---|
| Phase | 4 |
| Role · depth | implementation · 2 |
| Target | Cursor · DeepSeek V4.1 Flash (reasoning_effort=high) |
| Depends on | h05-tools-act, g03-actor-equipment, g04-actor-orders, g07-plots, g14-kingdom-mutators |
| Read | CONTRACTS.md §2.3, §2.6, §2.13, §8.2 |

**Objective.** Add the `equip`, `order_actor`, `start_plot`, `cancel_plot` and `rename` tools.

**Write scope**: `hub/src/aigod/tools/act_extra.py`, `hub/tests/tools/test_act_extra.py`.

**Spec**: same patterns as h05. Prices from `[tool_tiers]` (add missing keys to your report; the parent updates `config/balance.toml`).

---

## h16b-tools-act-gaps — unequip, recolor_kingdom, list_plots

| Field | Value |
|---|---|
| Phase | 4 (follow-up) |
| Role · depth | implementation · 2 |
| Target | Mistral Vibe · DeepSeek V4.1 Flash (thinking max) — h16's Cursor DeepSeek route under the 2026-12-04 rule |
| Depends on | h16-tools-act-extra, g03-actor-equipment, g07-plots, g14-kingdom-mutators (all merged) |
| Read | CONTRACTS.md §2.3 (`aigod_actor_unequip`), §2.6 (`aigod_plots_list`), §2.7 (`MetaSummary`), §2.13 (`aigod_kingdom_set` `color_index`), §8.2 (act and observe rows), §9.3 (`[tool_tiers]`); `aigod.tools.act_extra` (h16: imports `_spec`, `_bridge`, `_reply`, `_args` from `aigod.tools.act`), `aigod.tools.observe` (`ToolSpec` for an observe tool, paging), `hub/tests/tools/test_act_extra.py` (test patterns, mana tests through the pipeline); fake handlers `hub/tests/fakes/handlers/aigod_equipment.py`, `aigod_kingdoms.py`, `aigod_plots.py` |

**Objective.** Add the three hub tools h16 left open: `unequip` and `recolor_kingdom` (acting) and `list_plots` (observe).

**Write scope**: `hub/src/aigod/tools/act_gaps.py` (new), `hub/tests/tools/test_act_gaps.py` (new). Nothing else: `config/balance.toml` already prices `unequip` and `recolor_kingdom` (minor), and the fake handlers already implement the three bridge commands. If a fake handler lacks a behavior you need, stop and report; do not edit `hub/tests/fakes/**`.

**Decisions (Opus refine; user decision 2026-12-05; CONTRACTS §8.2, §9.3 updated)**
- `unequip(actor_id ≥ 0, slot: weapon|helmet|armor|boots|ring|amulet)` → `aigod_actor_unequip`; acting, priced by name (`[tool_tiers] unequip = "minor"`); answer `{ok, accepted_count: 1, equipment, year}` like `equip`. Emptying an empty slot succeeds (the bridge changes nothing) and is charged like any accepted call.
- `recolor_kingdom(kingdom_id ≥ 0, color_index ≥ 0)` → `aigod_kingdom_set` with only `kingdom_id` and `color_index`; acting, `[tool_tiers] recolor_kingdom = "minor"`; answer `{ok, accepted_count: 1, kingdom_id, color_hex?, year}` with `color_hex` from the returned `MetaSummary` when present. The bridge checks the upper bound (BAD_ARGS "must be between 0 and N-1"); the error passes through unchanged, so the pipeline refunds.
- `list_plots(limit 1..50 = 20, offset ≥ 0 = 0)` → `aigod_plots_list`; group `observe`, `roles=None` (all roles), free, `acting=False`; answer `{plots, has_more}` as the bridge returns them (each `{id, type_id, author_actor_id?, state, progress}`), `progress` rounded to 2 decimals.
- Integer arguments reject bools (as in h16). Arguments are validated by the pydantic models before the pipeline reserves any mana.
- Money safety (pipeline pricing only, HANDOFF §9): no handler touches the ledger; every bridge error raises so the pipeline refunds.

**Spec**
1. `tools/act_gaps.py`: `UnequipArgs`, `RecolorKingdomArgs`, `ListPlotsArgs` (`ContractModel`), three handlers, and `register(registry)` (the two acting tools through `_spec`, the observe tool as a `ToolSpec` like `aigod.tools.observe`).

**Acceptance** (each a test; fake bridge; the money tests run through the real pipeline with a ledger)
- `unequip`: the item leaves the equipment list; an empty slot succeeds; a bad slot is BAD_ARGS before any bridge call; an unknown actor passes the bridge's BAD_ARGS through; charged 5 on success and refunded on a bridge error.
- `recolor_kingdom`: sends only `kingdom_id` and `color_index`; an out-of-range index passes the bridge's BAD_ARGS through and is refunded; a negative index or a bool is BAD_ARGS before the bridge; charged 5 on success; `color_hex` is returned when the fake reports one.
- `list_plots`: pages (`limit`, `offset`, `has_more`); free for every role including observer; `limit` 0 and 51 rejected.
- Registration: the three tools have the right group, `roles`, `acting` and price (`price_key` None; the two acting tools priced by name).
- `make check` passes.

**Commands**: `cd hub && uv run pytest -q tests/tools/test_act_gaps.py`; `make check`.

**Live check (human)**: with the g03, g07 and g14 live checks: through MCP, `unequip` a unit's weapon, `recolor_kingdom` a kingdom (its map color changes), and `list_plots` while a plot runs.

---

## h17-harness-runner — Gods and voice commands through local CLI harnesses

| Field | Value |
|---|---|
| Phase | follow-up (session 6, user request 2026-12-05) |
| Role · depth | implementation · 4 (shared config contract, subprocesses, money/rate-limit guards) |
| Target | Claude Zach · Opus 5.5 (`claudePersonal:claude-opus-5-5#effort=high`; user pick, HANDOFF §2.2 extra usage) |
| Depends on | h14-runner, a04-voice-commands, x09 (all merged) |
| Read | CONTRACTS.md §3.2 (`runner_stopped`), §4.1 (`via`), §7 (`LlmClient`), §8.1, §9.1 `[runner]`, §9.2, §9.4, §9.5, §10 (`runner_usage.jsonl`); DECISIONS D-09; `aigod.runner` (service, loop, budget, llm), `aigod.audience.voice.command`, `aigod.contracts.config` (`RunnerConfig`, `HubRunnerConfig`), `config/gods.example.toml`, `config/models.example.toml` |
| Status | approved by the user 2026-12-05; contract text committed (CONTRACTS §3.2, §9.1, §9.2, §9.5, §10; DECISIONS D-18) |

**Objective.** Let a god's turns, and a04 command mode, run through a local CLI harness on the user's subscription (Claude Code first) instead of pay-per-token API keys, and let a god be marked as driven by an external MCP client. The hub keeps enforcing roles, mana, cooldowns and logging, because every tool call still goes through `/mcp` and the tool pipeline.

**Token in the MCP config (user decision):** keep `${<token_env>}` in the `headers` as the only path; Claude Code expands `${VAR}` in MCP JSON `headers` and `url`. Do not build a token-file fallback now; it comes only if the live check hits `UNAUTHORIZED`.

**Facts checked on this PC (2026-12-05, `claude` 2.1.326):** `-p`, `--mcp-config`, `--strict-mcp-config`, `--allowedTools`, `--tools ""` (no built-in tools), `--permission-prompts none`, `--system-prompt-file`, `--model`, `--output-format json`, `--json-schema`, `--no-session-persistence` exist. `--max-turns` is **not** in `--help` (it may be hidden or gone; the hub must not rely on it). `--bare` would skip CLAUDE.md but forces `ANTHROPIC_API_KEY` auth, so it cannot be used with a subscription. Without it, the user-level `~/.claude/CLAUDE.md` still loads even from an empty temp dir; the isolation is a separate `CLAUDE_CONFIG_DIR` profile logged in once with the subscription. Installed: `claude`, `codex`, `kiro-cli`, `vibe`, `opencode`.

**Write scope**: `hub/src/aigod/contracts/config.py` (`RunnerConfig`, `HubRunnerConfig` only), `hub/src/aigod/runner/**` (new `harness.py`), `hub/src/aigod/audience/voice/command.py` (`resolve_voice_llm` branch and a CLI planner client), `config/gods.example.toml`, `config/models.example.toml`, `hub/schemas/**` (regenerated files only), new tests under `hub/tests/runner/` and `hub/tests/audience/voice/` (unique names), the smallest edits to existing runner and voice tests whose pinned behavior an item changes.

**Spec**
1. **Modes (gods.toml `runner`).** New `mode = "api" | "cli_mcp" | "mcp_external"`, default `"api"` (today's behavior, unchanged).
   - `api`: as today (`budget_usd > 0`, models with `adapter = openai|anthropic`).
   - `cli_mcp`: `routine_model` and `major_model` must name `adapter = "cli"` tables; `think_every_s` required; new `max_calls_per_episode: int > 0` required; `budget_usd` optional (ignored).
   - `mcp_external`: no model fields; the runner starts no loop and logs one INFO line naming the god as externally driven. The god needs a `token_env` (startup warning if the variable is unset). Same as `enabled = false` today, but explicit.
2. **Harness tables (models.toml `adapter = "cli"`).** Fields: `command: [str]` (argv with placeholders `{model}`, `{mcp_config}`, `{mcp_url}`, `{token_env}`, `{system_prompt_file}`), optional `planner_command: [str]` (for a04, placeholders `{model}`, `{json_schema}`, `{system_prompt_file}`), `subscription: bool = true`, `env_set: {str: str}` (non-secret, for example `CLAUDE_CONFIG_DIR`), `env_strip: [str]`, `timeout_s` (default 300), `max_parallel` (default 1, per table, across gods), `max_actions_per_wake` (default 6, like `MAX_TOOL_CALLS`). `api_key_env` is omitted; price fields default to 0 and must be 0.
3. **Wake (cli_mcp).** Every `think_every_s`, the god loop builds the same context as today (`whoami`, drained events, journal, persona) and:
   - picks the model per wake: `major_model` when a buffered event has importance >= 70 or is in `MAJOR_EVENTS`, else `routine_model` (no mid-wake switch on `MAJOR_TOOLS`; a CLI turn cannot change model);
   - writes, in a fresh empty temp dir, the system prompt file and a per-god MCP config `{"mcpServers": {"worldbox": {"type": "http", "url": "http://<hub host>:<port>/mcp", "headers": {"Authorization": "Bearer ${<token_env>}"}}}}` (no token value on disk; the CLI expands the variable);
   - runs the command with cwd = that dir, the prompt (context JSON) on stdin, and the environment below; deletes the dir afterwards;
   - watches `god_action` events for this god during the wake and kills the process tree after `max_actions_per_wake` calls or `timeout_s`;
   - writes one `runner_usage.jsonl` line `{god_id, model, usd_delta: "0"}` per wake; at startup the count of these lines per god restores the call count, so `max_calls_per_episode` survives a hub restart;
   - when the count reaches the cap: `runner_stopped` with reason `call_cap`. A non-zero exit or timeout is logged with the exit code only (never stdout, which may hold model output), retried with backoff 30 s, 60 s, 120 s ... up to 15 min; 5 failures in a row: `runner_stopped` reason `harness`. A missing executable at startup: reason `config`.
4. **Environment.** Start from the hub's environment, then remove: every `*_API_KEY`, `*_AUTH_TOKEN` and `*_BASE_URL` variable, `CLAUDE_CODE_USE_BEDROCK`, `CLAUDE_CODE_USE_VERTEX`, `WORLDBOX_MCP_TOKEN`, `OBS_PASSWORD`, `TWITCH_*`, `YOUTUBE_*`, every `AIGOD_*` variable except this god's `token_env`, and the table's `env_strip`; then apply `env_set`. With `subscription = true` this guarantees the CLI cannot fall back to API billing, and a god never sees another god's or the human's token.
5. **Startup checks.** `[runner] episode_budget_usd > 0` is required only when at least one enabled god uses `mode = "api"`. A `cli` table with a non-zero price, an `api_key_env`, or a `{mcp_config}`-less command for a cli_mcp god is a config error for that god (`runner_stopped` reason `config`).
6. **a04 command mode.** `resolve_voice_llm` accepts a `cli` table that has `planner_command`. A `CliPlannerClient` implements `LlmClient.chat`: it renders the tool list and the quoted transcript into the prompt, runs `planner_command` (no MCP server, no tools, JSON output against a schema `{tool: str|null, args: object}`), and returns an `LlmResponse` with at most one tool call, so `plan()` and the y/N confirmation stay unchanged. The CLI never executes the tool. Same environment rules (item 4; the human has no god token, so every `AIGOD_*` is removed).
7. **Examples.** `models.example.toml` gets a commented `claude-cli:sonnet` / `claude-cli:opus` pair (the checked flags above, `planner_command` included, `env_set = { CLAUDE_CONFIG_DIR = "CHOOSE_PATH" }`) and an untested, commented `codex-cli` example. `gods.example.toml` shows one `cli_mcp` god and one `mcp_external` god in comments.

**Tests** (fake CLI = a small Python script run with `sys.executable` that records argv, cwd, env names and stdin to a file and can sleep, fail or exit): argv placeholder rendering; MCP config holds `${VAR}` and no token value; env stripping (API keys, other gods' tokens, dashboard token gone; own token and `env_set` present); per-wake model choice; timeout kills the process; the action cap kills after N fake `god_action` events; the call cap stops with `call_cap` and survives a restart through `runner_usage.jsonl`; `max_parallel = 1` serializes two gods; `mcp_external` starts no loop; `episode_budget_usd = 0` is fine with only cli_mcp gods and refused with an api god; config errors; a04 planner returns one allowed call, ignores an unknown tool name, and never runs a tool without `y`.

**Acceptance**: all tests above; existing runner, bench and voice tests pass unchanged unless listed; `make check` passes; schemas regenerated (judge with `git diff --ignore-cr-at-eol`).

**Commands**: `cd hub && uv run pytest -q tests/runner tests/audience tests/bench`; `make check`.

**Live check (human)**: with one `cli_mcp` god on `claude-cli:sonnet` and a logged-in `CLAUDE_CONFIG_DIR` profile: the god acts in the game within one `think_every_s`; `decisions.jsonl` shows its calls (via `mcp`); no API key in its environment (the hub log prints the stripped variable names only); stop after `max_calls_per_episode` wakes with `runner_stopped` `call_cap`. a04: `aigod voice --mode command --voice-model claude-cli:sonnet` plans one call and runs it only after `y`.
