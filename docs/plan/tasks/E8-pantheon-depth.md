# E8 — Pantheon depth: religions, mana and the overlay look

## Epic context

Added 2026-12-05 by the user after the first live test session (f05, h16b, x13, a04). Four WPs:

- `g15-religion-reads`: a bridge read for religion followers, cities and temples.
- `r08-patron-religion`: gods follow a religion and get yearly mana from it.
- `o08-overlay-upgrade`: more facts on the god cards and a pixel-art look for the OBS overlay.
- `o09-religion-badge`: a religion badge and frame tint on the god cards.

Facts found during planning:

- `aigod_meta_get` for a religion already returns `population` (followers), `created_year`, `color_hex` and `extra.founder_id` (live: religion "Ovip", population 211).
- `stats.s3db` table `ReligionYearly<N>` has `population kingdoms cities ... renown` but **no temple or building column**. Temples need a new bridge read (g15).
- Mana regen today is a flat `regen_per_year` per god (h06, `aigod.mana.ledger`). Prayers (r03) already link a kingdom to its patron god.

Out of scope, by user decision (2026-12-05):

- **No in-game Unity UI overlay.** D-06 stays: the overlay is an OBS browser source, and the game only shows small markers.
- **No "Supreme God" role.** The role table (CONTRACTS.md §8) does not change. Revisit after a full episode test with the current `director` and god roles.
- **D-07 stays.** No image generation during an episode. o09 only draws a badge and a tint over the existing portrait.

Order: g15 → r08 → o09. o08 can run at any time; o09 needs o08 and r08, because they all edit `heads.js` or the `god_state` contract.

---

## g15-religion-reads — Religion followers, cities and temples

| Field | Value |
|---|---|
| Phase | 6 |
| Role · depth | implementation · 3 |
| Target | Codex · gpt-6.2-sol (high) |
| Depends on | g08-meta-reads, f03-fake-bridge |
| Read | CONTRACTS.md §2 (bridge commands, `MetaSummary`), GAME_API.md (managers, `kingdom.religion`, buildings), AGENTS.md drop-in rule |

**Objective.** One bridge read that gives, for each living religion, its followers, cities, kingdoms and temples, so the hub can turn faith into mana without walking all units or buildings itself.

**Write scope**: `mods/AiGodBridge/src/Commands/Religions/**` (new), `mods/AiGodBridge/src/Core/Religions/**` (new), `mods/AiGodBridge/src/Game/Religions/**` (new), `mods/AiGodBridge/src/Game/NamespaceCanary.cs` (add the `Religion` and `Building` lines only), `mods/AiGodBridge/tests/AiGodBridge.Tests/Religions/**` (new), `hub/tests/fakes/handlers/aigod_religions.py` (new), `hub/tests/test_fake_religions.py` (new), `docs/plan/CONTRACTS.md` (one new subsection §2.14 with the command row and the `ReligionStats` shape), `docs/plan/GAME_API.md` (a short "Religion and temples" note).

Naming (orchestrator, 2026-12-05): folders and namespaces are plural (`AiGodBridge.Commands.Religions`), like `Kingdoms` and `Actors`. A namespace segment named `Religion` or `Building` would hide the game types of that name; refer to game types as `global::Religion`, `global::Building`, as `Game/MetaObjects/MetaAdapters.cs` does. The fake handler and its test follow the `aigod_<area>.py` / `test_fake_<area>.py` pattern.

**Spec**
1. **Research first** and write the result into GAME_API.md:
   - how the game tells that a building is a temple (asset id pattern or a building asset flag) in 0.51.2;
   - which religion a temple belongs to. Use the city's religion if the game has one. Otherwise use the religion of the city's kingdom. State which one you used and why.
   - Count only finished temples that still stand. Ruins and construction sites do not count.
2. New command `aigod_religion_stats`, args `religion_id?` (int), `limit` (1..200, default 50), `offset` (≥ 0). Result: `{items:[ReligionStats], has_more}`. `ReligionStats = {religion_id, name, color_hex?, followers, cities, kingdoms, temples}`, sorted by `religion_id`. All counts are ints ≥ 0. `followers` must match `aigod_meta_get` `population` for the same religion (both use `Religion.countUnits()`, see `Game/MetaObjects/MetaAdapters.cs`). With `religion_id` set, the result has one item, or `BAD_ARGS "religion <id> not found"`.
3. Main thread only. One pass over cities and buildings per call. Do not build any per-unit list.
4. Put the counting and paging logic in `src/Core/Religion/` with xUnit tests (temples of two religions, a ruined temple, a city with no religion, paging).
5. The fake bridge handler returns fixed data for 2 religions, so hub tests can use it.

**Acceptance**: `dotnet build` with 0 errors; `dotnet test` passes with the new Core tests; the fake handler loads (a hub test calls it); CONTRACTS row and GAME_API note added.

**Commands**: `make check-cs`; `cd hub && uv run pytest -q tests/test_fake_religions.py tests/test_fake_bridge.py`.

**Live check (human)**: in a world with at least one religion, `aigod_religion_stats` lists it. `followers` equals the religion window's member count, and `temples` equals the number of temples you count on the map for that religion.

---

## r08-patron-religion — Gods follow a religion and gain mana from it

| Field | Value |
|---|---|
| Phase | 6 |
| Role · depth | implementation · 4 |
| Target | Codex · gpt-6.2-sol (high) |
| Depends on | g15-religion-reads, h02-gods-roles, h06-mana, r03-prayers |
| Read | CONTRACTS.md §5 (ManaEntry), §6.4 (Prayer), §8 (tool table), §9.2, §9.3, events list (§4); DECISIONS.md D-10, D-11; `aigod.mana.ledger`, `aigod.gods`, `aigod.rules` (prayers) |

**Objective.** Each god can follow a religion. Once a year, the god gets bonus mana from that religion's followers, cities and temples. The god can switch religion with a tool. Prayers from kingdoms of that religion find the god.

**Write scope**: `hub/src/aigod/religion/**` (new package), `hub/src/aigod/tools/religion.py` (new, `register(registry)`), `hub/src/aigod/mana/ledger.py` (the regen hook only), `hub/src/aigod/contracts/config.py`, `hub/src/aigod/contracts/events.py`, the ManaEntry contract module, `hub/src/aigod/rules/prayers*` (patron resolution only), `config/balance.toml`, `config/gods.example.toml`, `docs/plan/CONTRACTS.md` (§5, §6.4, §8, §9.2, §9.3 and the events list, exactly as below), `hub/tests/religion/**` (new), `hub/tests/fakes/handlers/**` (new modules only), `hub/schemas/**` (only the files `make schemas` regenerates).

**Spec**
1. **Config.** In `gods.toml` (§9.2), `patron_religion = "auto" | "none" | <religion id>`, for role `god` only, default `"auto"`.
   - `"auto"`: the religion of the god's patron kingdom, read again on every regen tick. If the kingdom converts, the god converts too.
   - An id: fixed until the god changes it with the tool.
   - `"none"`: no religion bonus.
2. **`balance.toml` (§9.3)**, new optional table. Absent table = `enabled = false`, and the hub logs one warning at startup.
   ```toml
   [religion]
   enabled = true
   followers_per_mana = 50    # 1 mana per 50 followers
   mana_per_city = 1
   mana_per_temple = 2
   max_bonus_per_year = 15    # cap per religion per year, before sharing
   adopt_cooldown_years = 10  # in-game years between two adopt_religion calls
   adopt_price = 20           # mana; like a moderate-tier action
   ```
3. **Yearly bonus.** In the same yearly tick as `regen_per_year` (h06), for each religion that at least one god follows:
   - `bonus = min(max_bonus_per_year, followers // followers_per_mana + cities * mana_per_city + temples * mana_per_temple)`.
   - If N gods follow the same religion, each gets `bonus // N`.
   - The balance never goes above `max`.
   - Each grant is one ManaEntry with `kind = "religion"` (new kind in §5), `amount` = the amount granted. A grant of 0 writes no line.
   - Read `aigod_religion_stats` once per tick, for every followed religion. If the bridge read fails, give no bonus that year, log one warning, and keep the flat regen.
4. **Events (§4).** `religion_adopted` (params: `god_id, religion_id?, previous_religion_id?, religion_name?, via: auto|tool|config`; source `hub`; caused_by the god). `religion_id` null means the god lost its religion: the religion died, or auto found none. Publish it only when the value changes, including the first resolution after episode start.
5. **Tools (§8).**
   - `adopt_religion` (group `act`; god and human; args `religion_id: int | null`). An id fixes the god's religion. `null` returns to the gods.toml setting. Costs `adopt_price`. More than one call within `adopt_cooldown_years` in-game years is `RATE_LIMITED`. An unknown religion is `BAD_ARGS`, and no mana is spent.
   - `religion_status` (group `observe`, all roles, free): `{god_id, religion?: {id, name, color_hex?, followers, cities, kingdoms, temples}, mode: auto|fixed|none, last_bonus, last_bonus_year?, next_adopt_year?}`.
6. **Prayers (§6.4).** When a kingdom has no patron god, `patron_god_id` is the god whose current religion is the kingdom's religion. With several such gods, take the one with the lowest `god_id` in sort order. Document this in §6.4.
7. **Hub accessor for o09.** `aigod.religion.service` exposes `current(god_id) -> ReligionRef | None` (`id, name, color_hex`). r08 does not change the overlay.
8. **Tests:**
   - auto follows a kingdom conversion;
   - a fixed id survives a conversion;
   - `none` gives no bonus;
   - the formula and the cap;
   - two gods share a bonus with integer division;
   - the max clamp;
   - a failed bridge read keeps the flat regen;
   - the adopt price, cooldown and unknown id;
   - prayer patron resolution;
   - an absent `[religion]` table means disabled.

   Use a fake bridge handler for the stats read.

**Decisions (orchestrator, 2026-12-05, before launch)**
- Bonus timing: one bonus per yearly tick that pays at least one year (`ManaLedger.observe_year` returns `years >= 1`). A jump of several years pays the bonus once, not `years` times (one stats snapshot; money-safe). A repeated year or a world that went back in time pays nothing.
- Locking: read `aigod_religion_stats` outside the ledger lock, then grant under it. Never hold the ledger lock across a bridge call. Each grant is clamped to `max` at grant time.
- Auto mode reads each patron kingdom's religion once per tick with the existing kingdom read (`aigod_meta_get`, kingdom `extra` religion id): one call per distinct patron kingdom per tick, never per god per tool call. No new bridge command. If a read fails, that god keeps its last religion for the tick and gets no religion bonus.
- `adopt_religion` does not use the act pipeline's tier pricing (revised after the builder's question): it is priced `free` in the pipeline, and the religion manager owns the charge like `rules/bets/manager.py`. Under one manager lock: validate the id (BAD_ARGS) and the cooldown (RATE_LIMITED) with nothing reserved, then reserve `adopt_price` through the ledger, apply, settle; a failure or cancellation after the reservation refunds it (shielded). The decision log then shows cost 0 for the call; the ManaEntry lines carry the spend. No change to `mcp_server/pipeline.py` or `tools/_registry.py`.
- `religion_adopted` uses the default importance (30, `config/importance.toml` is not in scope).
- State across a hub restart (fixed id, cooldown) is not required by this WP; the builder reports where it would live.

**Acceptance**: all tests above; `make check` passes; CONTRACTS sections updated exactly as specified (no other contract changes); `gods.example.toml` and `balance.toml` show the new keys with comments.

**Commands**: `cd hub && uv run pytest -q tests/religion tests/mana tests/rules`; `make check`.

**Live check (human)**: run an episode with one god whose patron kingdom has a religion. After 2 in-game years, `mana.jsonl` has `religion` lines that match the formula, using the numbers from `aigod_religion_stats`. `adopt_religion` to another religion costs 20 mana, publishes `religion_adopted`, and a second call right after is refused.

---

## o08-overlay-upgrade — More facts on the god cards, pixel-art look

| Field | Value |
|---|---|
| Phase | 6 |
| Role · depth | implementation · 3 |
| Target | Antigravity · Gemini 4 Hydrogen (high) — overlay frontend |
| Depends on | o02-talking-heads, x13-overlay-cleanup (merged) |
| Read | CONTRACTS.md §11 (`god_state`), E6 epic context (page rules); `overlay/overlay/**`, `aigod.overlay.state`, `aigod.overlay.bridge`, `aigod.mana.ledger` (cooldowns), `aigod.decisions` |

**Objective.** Each god card shows its patron kingdom, its last actions and its tier cooldowns. The whole OBS overlay gets a pixel-art look in the spirit of WorldBox.

**Write scope**: `overlay/overlay/**`, `overlay/shared/theme.css` (new), `overlay/shared/fonts/**` (new), `hub/src/aigod/overlay/state.py`, `hub/src/aigod/overlay/bridge.py`, `hub/src/aigod/contracts/overlay.py`, `docs/plan/CONTRACTS.md` (§11 `god_state` row only), `hub/tests/overlay/**`, `hub/tests/fixtures/overlay/**`, `hub/src/aigod/overlay/replay.py` (accept `god_state` lines only), `hub/src/aigod/overlay/fakehub.py` (only so a replayed `god_state` is not overridden), `hub/schemas/**` (only the files `make schemas` regenerates).

Scope note (orchestrator, 2026-12-05, after the builder's question): the replay format gains one line kind, a `{"type":"god_state","gods":[...]}` overlay message, sent as is at its `rec_time` (or 0). Any other overlay message type stays `BAD_ARGS`. The committed JSON schemas follow `contracts/overlay.py` through `make schemas`.

Kingdom names (orchestrator, 2026-12-05, after Sonnet Gate 2): read only the distinct patron kingdoms (`aigod_meta_get`, at most one per god), at most once every 10 s, in a background refresh guarded by a short timeout; `god_state` never waits on the bridge and keeps the last good names on a failure or timeout. This replaces "cached per god_state interval" (a 500-row list read every 2 s on the game thread).

**Spec**
1. **Contract (§11 `god_state`).** Add optional fields to each god:
   - `patron_kingdom_name?` (string);
   - `cooldowns: {tier: seconds_left}` (only tiers still cooling down; ints ≥ 1; `{}` when none);
   - `recent_actions: [{tool, ok, year, cost}]` (newest first, at most 3; from the decision log, the god's own actions only).

   Old pages must keep working: every new field is optional.
2. **Hub.** `state.py` fills the new fields:
   - kingdom names from the bridge, cached per `god_state` interval and never more than one read per interval;
   - cooldowns from the ledger;
   - actions from the decision log, without reading the whole file on each tick.
3. **Cards.**
   - Under the name plate: the patron kingdom name.
   - Up to 3 action lines (tool name and a green or red dot for `ok`).
   - A small icon per cooling tier with its seconds left.

   Cards stay readable at 1920×1080 with 4 gods.
4. **Pixel-art look.** Applies to the cards, captions, title cards, ticker, poll card and chart frame.
   - Bundle one open-license pixel font (for example Pixelify Sans or Silkscreen, OFL) as `.woff2`, with its license file, in `overlay/shared/fonts/`. No network requests at runtime.
   - Frames: square corners, 2–4 px stepped borders (CSS `border-image` with an inline SVG, or stepped `box-shadow`), no blur, no soft shadows. Wood-brown and stone-gray panels with gold accents.
   - `image-rendering: pixelated` on portraits, icons and badges, scaled by whole numbers.
   - Shared colors and sizes go in `overlay/shared/theme.css` as CSS variables.
   - **Do not copy any WorldBox art or font files.** The look is "in the spirit of", made from CSS and the open font only.
5. Keep transparent backgrounds, the 1920×1080 stage and the existing behavior (speaker highlight, bounce, portrait retry, title queue cap).

**Acceptance**:
- pytest for the new `god_state` fields: kingdom name cache, cooldown values, the last 3 actions, a god with no actions;
- the `two_gods.jsonl` replay fixture is updated with the new fields;
- `node --check` on every changed `.js`, and no `innerHTML` added;
- `make check` passes;
- the report includes before and after screenshots from `uv run aigod dev fake-hub --replay hub/tests/fixtures/overlay/two_gods.jsonl`.

**Commands**: `cd hub && uv run pytest -q tests/overlay`; `node --check` on each changed `.js`; `make check`.

**Live check (human)**: in OBS with a live episode, each card shows its patron kingdom and its last actions; casting a major power shows a cooldown that counts down to zero; the overlay uses the pixel font and frames, and text stays readable over the map.

---

## o09-religion-badge — Religion badge and frame tint on god cards

| Field | Value |
|---|---|
| Phase | 6 |
| Role · depth | implementation · 2 |
| Target | Antigravity · Gemini 4 Hydrogen (medium) — overlay frontend |
| Depends on | o08-overlay-upgrade, r08-patron-religion |
| Read | CONTRACTS.md §11, DECISIONS.md D-07; `aigod.religion.service.current`, `overlay/overlay/components/heads.js`, `overlay/shared/theme.css` |

**Objective.** A god's card shows the religion it follows: a small badge and a light frame tint. No new images (D-07).

**Write scope**: `overlay/overlay/components/heads.js`, `overlay/overlay/components/heads.css`, `hub/src/aigod/overlay/state.py`, `hub/src/aigod/contracts/overlay.py`, `docs/plan/CONTRACTS.md` (§11 `god_state` row only), `hub/tests/overlay/**`, `hub/tests/fixtures/overlay/**`, `hub/schemas/**` (only the files `make schemas` regenerates). The replay fixture can carry `god_state` lines (o08). `overlay/shared/theme.css` (new badge variables only, orchestrator 2026-12-05: o08 moved shared colors there).

**Spec**
1. **Contract.** `god_state` gods get the optional `patron_religion?: {id, name, color_hex?}` from `aigod.religion.service.current`. It is null when the god has no religion.
2. **Badge.**
   - A pixel shield in the corner of the portrait frame, about 24 px, scaled by whole numbers, filled with the religion's `color_hex` (fallback: a neutral gray).
   - It shows the first letter of the religion name in the o08 pixel font.
   - `title` attribute = the full name.
3. **Tint.** Mix the frame color with the religion color, about 25 % religion color. No tint when there is no religion.
4. **Change.** When the religion id changes, flash the badge for 600 ms. A null religion hides the badge and removes the tint.
5. No portrait image changes, no new image files, no generation calls.

**Acceptance**: pytest for the `patron_religion` field (set, null, change); the replay fixture has a religion change; `node --check`; `make check`; the report includes a screenshot from the fake hub.

**Commands**: `cd hub && uv run pytest -q tests/overlay`; `node --check overlay/overlay/components/heads.js`; `make check`.

**Live check (human)**: with r08 running, a god with a religion shows the badge in its religion's color. When its patron kingdom converts (or the god calls `adopt_religion`), the badge flashes and changes color.
