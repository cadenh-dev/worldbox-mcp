"""Build a `god_state` message from the god registry and the mana ledger.

Lists enabled identities with speaking roles (`god`, `narrator`, `director`).
Name and color come from the identity when it has them, then from
`data/gods/<god_id>/character.json`, then from the god id and a neutral color.
Portrait URLs come from the identity when present, else from the character
sheet, else from portrait files under `data/gods/<god_id>/portraits/`.
"""

from __future__ import annotations

import asyncio
import logging
import stat
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from weakref import WeakKeyDictionary

from pydantic import ValidationError

from aigod.contracts.common import Emotion, Role
from aigod.contracts.config import TierName
from aigod.contracts.errors import HubError
from aigod.contracts.logs import ActionRecord
from aigod.contracts.overlay import GodStateMessage, OverlayGod, OverlayMessage
from aigod.contracts.studio import CharacterSheet
from aigod.overlay.portraits import portrait_urls_for_god, portrait_urls_for_sheet

logger = logging.getLogger(__name__)

FALLBACK_COLOR = "#888888"
DEFAULT_KINGDOM_CACHE_TTL_S = 2.0
MAX_RECENT_ACTIONS = 3
_KINGDOM_SCAN_LIMIT = 500
_SPEAKING_ROLES = frozenset({Role.god.value, Role.narrator.value, Role.director.value})
_SHEET_CACHE: dict[Path, tuple[int, int, CharacterSheet | None]] = {}
_FAILED_BALANCE_GODS: set[str] = set()
_KINGDOM_CACHES: WeakKeyDictionary[object, KingdomNameCache] = WeakKeyDictionary()
_ACTION_BUFFERS: WeakKeyDictionary[object, RecentActionsBuffer] = WeakKeyDictionary()


class KingdomNameCache:
    """Cache living kingdom names from `aigod_meta_list` for one `god_state` interval."""

    def __init__(
        self,
        ttl_s: float = DEFAULT_KINGDOM_CACHE_TTL_S,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl_s = max(0.0, ttl_s)
        self._monotonic = monotonic
        self._lock = asyncio.Lock()
        self._names: dict[int, str] = {}
        self._fetched_at: float | None = None
        self._failed = False

    async def get_names(self, bridge: object) -> dict[int, str]:
        """Return `{kingdom_id: name}`, refreshing at most once per `ttl_s`."""
        async with self._lock:
            now = self._monotonic()
            if self._fetched_at is not None and (now - self._fetched_at) < self._ttl_s:
                return dict(self._names)
            call = getattr(bridge, "call", None)
            if not callable(call):
                return {}
            self._fetched_at = now
            try:
                result = await call(
                    "aigod_meta_list",
                    {"type": "kingdom", "limit": _KINGDOM_SCAN_LIMIT, "offset": 0},
                )
            except asyncio.CancelledError:
                raise
            except Exception:
                if not self._failed:
                    self._failed = True
                    logger.warning("kingdom name lookup failed for god_state")
                self._names = {}
                return {}
            self._failed = False
            self._names = _parse_kingdom_names(result)
            return dict(self._names)


class RecentActionsBuffer:
    """Bounded per-god buffer of the newest `ActionRecord` summaries."""

    def __init__(self, limit: int = MAX_RECENT_ACTIONS) -> None:
        self._limit = max(1, limit)
        self._by_god: dict[str, deque[ActionRecord]] = {}
        self._last_seq: dict[str, int] = {}
        self._initialized: set[str] = set()

    def observe(self, action: ActionRecord) -> None:
        """Record one `ActionRecord` into its god's bounded buffer."""
        buf = self._by_god.get(action.god_id)
        if buf is None:
            buf = deque(maxlen=self._limit)
            self._by_god[action.god_id] = buf
        if any(existing.seq == action.seq for existing in buf):
            return
        merged = sorted([*buf, action], key=lambda item: item.seq)[-self._limit :]
        buf.clear()
        buf.extend(merged)
        prev_seq = self._last_seq.get(action.god_id, 0)
        if action.seq > prev_seq:
            self._last_seq[action.god_id] = action.seq

    def sync(self, decision_log: object, god_id: str) -> list[dict[str, object]]:
        """Fetch only records newer than `last_seq` for `god_id`, newest first."""
        query = getattr(decision_log, "query", None)
        if callable(query):
            after_seq = self._last_seq.get(god_id) if god_id in self._initialized else None
            self._initialized.add(god_id)
            try:
                rows = query(god_id=god_id, after_seq=after_seq, limit=self._limit)
            except Exception:
                logger.warning("recent actions lookup failed for %s", god_id)
                rows = []
            if isinstance(rows, Sequence) and not isinstance(rows, str | bytes):
                for row in rows:
                    if isinstance(row, ActionRecord) and row.god_id == god_id:
                        self.observe(row)
                    elif isinstance(row, Mapping) and row.get("god_id") == god_id:
                        try:
                            self.observe(ActionRecord.model_validate(row))
                        except ValidationError:
                            continue
        return self.recent(god_id)

    def recent(self, god_id: str) -> list[dict[str, object]]:
        """Return up to `limit` newest-first `{tool, ok, year, cost}` entries."""
        buf = self._by_god.get(god_id)
        if not buf:
            return []
        return [
            {
                "tool": item.tool,
                "ok": item.ok,
                "year": item.year,
                "cost": item.cost,
            }
            for item in reversed(buf)
        ]


async def build_god_state(
    registry: object,
    ledger: object,
    data_dir: str | Path | None = None,
    *,
    bridge: object | None = None,
    decision_log: object | None = None,
    kingdom_cache: KingdomNameCache | None = None,
    action_buffer: RecentActionsBuffer | None = None,
) -> OverlayMessage:
    """One `god_state` for every enabled speaking identity in `registry`."""
    root = None if data_dir is None else Path(data_dir)
    selected: list[tuple[object, str, str]] = []
    for identity in registry.identities():  # type: ignore[attr-defined]
        god_id = getattr(identity, "god_id", None)
        if not isinstance(god_id, str):
            continue
        role = _speaking_role(identity)
        if role is None:
            continue
        if not registry.is_enabled(god_id):  # type: ignore[attr-defined]
            continue
        selected.append((identity, god_id, role))

    kingdom_names: dict[int, str] = {}
    if bridge is not None and any(_patron(item[0]) is not None for item in selected):
        cache = kingdom_cache if kingdom_cache is not None else _cache_for_bridge(bridge)
        kingdom_names = await cache.get_names(bridge)

    buffer = action_buffer
    if buffer is None and decision_log is not None:
        buffer = _buffer_for_log(decision_log)

    gods: list[OverlayGod] = []
    for identity, god_id, role in selected:
        god = await _one_god(
            identity,
            god_id,
            role,
            ledger,
            root,
            kingdom_names=kingdom_names,
            decision_log=decision_log,
            action_buffer=buffer,
        )
        if god is not None:
            gods.append(god)
    return OverlayMessage(GodStateMessage(type="god_state", gods=gods))


async def _one_god(
    identity: object,
    god_id: str,
    role: str,
    ledger: object,
    data_dir: Path | None,
    *,
    kingdom_names: dict[int, str],
    decision_log: object | None,
    action_buffer: RecentActionsBuffer | None,
) -> OverlayGod | None:
    identity_portraits = _portraits(identity)
    sheet, portrait_urls = await asyncio.to_thread(
        _load_assets, data_dir, god_id, identity_portraits
    )
    name = _name(identity, sheet, god_id)
    title = None if sheet is None else _text(sheet.title)
    color = _color(identity, sheet)
    patron_id = _patron(identity)
    patron_name = kingdom_names.get(patron_id) if patron_id is not None else None
    cooldowns = _cooldowns(ledger, god_id)
    recent_actions = _recent_actions(action_buffer, decision_log, god_id)
    try:
        return OverlayGod(
            god_id=god_id,
            role=role,  # type: ignore[arg-type]
            name=name,
            title=title,
            color_hex=color,
            mana=await _balance(ledger, god_id),
            mana_max=_mana_max(identity),
            patron_kingdom_id=patron_id,
            patron_kingdom_name=patron_name,
            portrait_urls=portrait_urls,
            cooldowns=cooldowns,
            recent_actions=recent_actions,  # type: ignore[arg-type]
        )
    except ValidationError:
        logger.warning("skipped god_state row for %s", god_id)
        return None


def _speaking_role(identity: object) -> str | None:
    role = getattr(identity, "role", None)
    value = role.value if isinstance(role, Role) else role
    if isinstance(value, str) and value in _SPEAKING_ROLES:
        return value
    return None


def _load_assets(
    data_dir: Path | None,
    god_id: str,
    identity_portraits: dict[Emotion, str],
) -> tuple[CharacterSheet | None, dict[Emotion, str]]:
    sheet = _read_sheet(data_dir, god_id)
    if identity_portraits:
        return sheet, identity_portraits
    if data_dir is None:
        return sheet, {}
    try:
        if sheet is not None:
            return sheet, portrait_urls_for_sheet(sheet, data_dir=data_dir)
        return sheet, portrait_urls_for_god(god_id, data_dir)
    except HubError:
        logger.warning("portrait lookup failed for %s", god_id)
        return sheet, {}


def _name(identity: object, sheet: CharacterSheet | None, god_id: str) -> str:
    named = _text(getattr(identity, "name", None))
    if named is not None:
        return named
    if sheet is not None:
        return sheet.name
    return god_id


def _color(identity: object, sheet: CharacterSheet | None) -> str:
    for candidate in (
        getattr(identity, "color_hex", None),
        None if sheet is None else sheet.color_hex,
    ):
        if isinstance(candidate, str) and _is_color(candidate):
            return candidate
    return FALLBACK_COLOR


def _is_color(value: str) -> bool:
    if len(value) != 7 or not value.startswith("#"):
        return False
    return all(char in "0123456789abcdefABCDEF" for char in value[1:])


def _mana_max(identity: object) -> int:
    direct = getattr(identity, "mana_max", None)
    if _nonneg_int(direct):
        return direct
    config = getattr(identity, "config", None)
    pool = getattr(config, "mana", None)
    maximum = getattr(pool, "max", None)
    if _nonneg_int(maximum):
        return maximum
    return 0


def _patron(identity: object) -> int | None:
    patron = getattr(identity, "patron_kingdom_id", None)
    if isinstance(patron, bool) or not isinstance(patron, int):
        return None
    return patron


def _portraits(identity: object) -> dict[Emotion, str]:
    raw = getattr(identity, "portrait_urls", None)
    if not isinstance(raw, dict):
        return {}
    cleaned: dict[Emotion, str] = {}
    for key, value in raw.items():
        name = key.value if hasattr(key, "value") else key
        if not isinstance(name, str) or not isinstance(value, str) or value == "":
            continue
        try:
            emotion = Emotion(name)
        except ValueError:
            continue
        cleaned[emotion] = value
    return cleaned


async def _balance(ledger: object, god_id: str) -> int:
    balance = getattr(ledger, "balance", None)
    if not callable(balance):
        return 0
    try:
        value = await balance(god_id)
    except asyncio.CancelledError:
        raise
    except Exception:
        if god_id not in _FAILED_BALANCE_GODS:
            _FAILED_BALANCE_GODS.add(god_id)
            logger.warning("mana balance failed for %s", god_id)
        return 0
    _FAILED_BALANCE_GODS.discard(god_id)
    if not _nonneg_int(value):
        return 0
    return value


def _read_sheet(data_dir: Path | None, god_id: str) -> CharacterSheet | None:
    if data_dir is None:
        return None
    path = data_dir / "gods" / god_id / "character.json"
    try:
        st = path.stat()
    except OSError:
        _SHEET_CACHE.pop(path, None)
        return None
    if not stat.S_ISREG(st.st_mode):
        _SHEET_CACHE.pop(path, None)
        return None
    cached = _SHEET_CACHE.get(path)
    if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
        return cached[2]
    try:
        sheet = CharacterSheet.model_validate_json(path.read_text(encoding="utf-8"))
    except OSError:
        return None
    except (ValidationError, UnicodeError):
        logger.warning("character sheet for %s could not be read", god_id)
        _cache_sheet(path, st.st_mtime_ns, st.st_size, None)
        return None
    _cache_sheet(path, st.st_mtime_ns, st.st_size, sheet)
    return sheet


def _cache_sheet(path: Path, mtime_ns: int, size: int, sheet: CharacterSheet | None) -> None:
    if len(_SHEET_CACHE) >= 256 and path not in _SHEET_CACHE:
        _SHEET_CACHE.clear()
    _SHEET_CACHE[path] = (mtime_ns, size, sheet)


def _text(value: object) -> str | None:
    if isinstance(value, str) and value.strip() != "":
        return value
    return None


def _nonneg_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _cache_for_bridge(bridge: object) -> KingdomNameCache:
    try:
        cached = _KINGDOM_CACHES.get(bridge)
    except TypeError:
        return KingdomNameCache()
    if cached is None:
        cached = KingdomNameCache()
        _KINGDOM_CACHES[bridge] = cached
    return cached


def _buffer_for_log(decision_log: object) -> RecentActionsBuffer:
    try:
        cached = _ACTION_BUFFERS.get(decision_log)
    except TypeError:
        return RecentActionsBuffer()
    if cached is None:
        cached = RecentActionsBuffer()
        _ACTION_BUFFERS[decision_log] = cached
    return cached


def _parse_kingdom_names(result: object) -> dict[int, str]:
    if not isinstance(result, Mapping):
        return {}
    items = result.get("items")
    if not isinstance(items, Sequence) or isinstance(items, str | bytes):
        return {}
    names: dict[int, str] = {}
    for item in items:
        if not isinstance(item, Mapping):
            continue
        kingdom_id = item.get("id")
        if isinstance(kingdom_id, bool) or not isinstance(kingdom_id, int) or kingdom_id < 1:
            continue
        name = _text(item.get("name"))
        if name is not None:
            names[kingdom_id] = name.strip()
    return names


def _cooldowns(ledger: object, god_id: str) -> dict[TierName, int]:
    cooldowns_left = getattr(ledger, "cooldowns_left", None)
    if not callable(cooldowns_left):
        return {}
    try:
        raw = cooldowns_left(god_id)
    except Exception:
        logger.warning("cooldowns lookup failed for %s", god_id)
        return {}
    if not isinstance(raw, Mapping):
        return {}
    cooling: dict[TierName, int] = {}
    for key, value in raw.items():
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            continue
        try:
            tier = key if isinstance(key, TierName) else TierName(str(key))
        except ValueError:
            continue
        cooling[tier] = value
    return cooling


def _recent_actions(
    action_buffer: RecentActionsBuffer | None,
    decision_log: object | None,
    god_id: str,
) -> list[dict[str, object]]:
    if action_buffer is None:
        return []
    if decision_log is not None:
        return action_buffer.sync(decision_log, god_id)
    return action_buffer.recent(god_id)
