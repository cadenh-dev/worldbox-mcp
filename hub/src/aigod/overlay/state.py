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
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from weakref import WeakKeyDictionary

from pydantic import ValidationError

from aigod.contracts.common import Emotion, Role
from aigod.contracts.config import TierName
from aigod.contracts.errors import HubError
from aigod.contracts.logs import ActionRecord
from aigod.contracts.overlay import (
    GodStateMessage,
    OverlayGod,
    OverlayMessage,
    _PatronReligion,
    _Thought,
)
from aigod.contracts.studio import CharacterSheet
from aigod.overlay.portraits import portrait_urls_for_god, portrait_urls_for_sheet
from aigod.religion import service as religion_service

logger = logging.getLogger(__name__)

FALLBACK_COLOR = "#888888"
DEFAULT_KINGDOM_CACHE_TTL_S = 10.0
DEFAULT_KINGDOM_REFRESH_TIMEOUT_S = 1.5
MAX_RECENT_ACTIONS = 3
MAX_THOUGHT_QUERY = 20
_WARN_THROTTLE_S = 60.0
_SPEAKING_ROLES = frozenset({Role.god.value, Role.narrator.value, Role.director.value})
_SHEET_CACHE: dict[Path, tuple[int, int, CharacterSheet | None]] = {}
_FAILED_BALANCE_GODS: set[str] = set()
_KINGDOM_CACHES: WeakKeyDictionary[object, KingdomNameCache] = WeakKeyDictionary()


class _WarningThrottle:
    """Log once per failure streak, and at most once per `interval_s` during a streak."""

    def __init__(
        self,
        interval_s: float = _WARN_THROTTLE_S,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._interval_s = interval_s
        self._monotonic = monotonic
        self._warned_at: dict[object, float] = {}

    def warn(self, key: object, message: str, *args: object) -> None:
        now = self._monotonic()
        last = self._warned_at.get(key)
        if last is not None and (now - last) < self._interval_s:
            return
        if len(self._warned_at) >= 256 and key not in self._warned_at:
            self._warned_at.clear()
        self._warned_at[key] = now
        logger.warning(message, *args)

    def clear(self, key: object) -> None:
        self._warned_at.pop(key, None)


_COOLDOWN_WARNINGS = _WarningThrottle()
_ACTION_WARNINGS = _WarningThrottle()
_THOUGHT_WARNINGS = _WarningThrottle()


class KingdomNameCache:
    """Cache patron kingdom names from `aigod_meta_get` via background refreshes."""

    def __init__(
        self,
        ttl_s: float = DEFAULT_KINGDOM_CACHE_TTL_S,
        monotonic: Callable[[], float] = time.monotonic,
        timeout_s: float = DEFAULT_KINGDOM_REFRESH_TIMEOUT_S,
    ) -> None:
        self._ttl_s = max(0.0, ttl_s)
        self._monotonic = monotonic
        self._timeout_s = max(0.01, timeout_s)
        self._names: dict[int, str] = {}
        self._last_refresh_at: float | None = None
        self._refresh_task: asyncio.Task[None] | None = None
        self._failed = False
        self._last_warn_at: float | None = None

    def get_names(
        self,
        bridge: object,
        kingdom_ids: Iterable[int] = (),
    ) -> dict[int, str]:
        """Return the last good `{kingdom_id: name}` and refresh in the background if due."""
        distinct = tuple(
            sorted(
                {
                    kid
                    for kid in kingdom_ids
                    if isinstance(kid, int) and not isinstance(kid, bool) and kid >= 1
                }
            )
        )
        if not distinct or not callable(getattr(bridge, "call", None)):
            return dict(self._names)
        if self._refresh_task is not None and not self._refresh_task.done():
            return dict(self._names)
        now = self._monotonic()
        if self._last_refresh_at is not None and (now - self._last_refresh_at) < self._ttl_s:
            return dict(self._names)
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return dict(self._names)
        self._last_refresh_at = now
        self._refresh_task = loop.create_task(self._refresh(bridge, distinct))
        return dict(self._names)

    async def wait_for_refresh(self) -> None:
        """Wait for the active background refresh task, if one is running."""
        task = self._refresh_task
        if task is not None and not task.done():
            await task

    async def aclose(self) -> None:
        """Cancel any active background refresh task."""
        task = self._refresh_task
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        self._refresh_task = None

    async def _refresh(self, bridge: object, kingdom_ids: tuple[int, ...]) -> None:
        call = getattr(bridge, "call", None)
        if not callable(call):
            return
        try:
            outcomes = await asyncio.wait_for(
                asyncio.gather(
                    *(
                        call("aigod_meta_get", {"type": "kingdom", "id": kid})
                        for kid in kingdom_ids
                    ),
                    return_exceptions=True,
                ),
                timeout=self._timeout_s,
            )
        except asyncio.CancelledError:
            raise
        except TimeoutError:
            self._warn_failure(self._monotonic())
            return
        except Exception:
            self._warn_failure(self._monotonic())
            return

        updated = dict(self._names)
        had_failure = False
        for kid, outcome in zip(kingdom_ids, outcomes, strict=True):
            if isinstance(outcome, asyncio.CancelledError):
                raise outcome
            if isinstance(outcome, BaseException):
                had_failure = True
                continue
            name = _parse_kingdom_name(outcome)
            if name is not None:
                updated[kid] = name
        self._names = updated
        if had_failure:
            self._warn_failure(self._monotonic())
        else:
            self._failed = False
            self._last_warn_at = None

    def _warn_failure(self, now: float) -> None:
        if not self._failed or (
            self._last_warn_at is not None and (now - self._last_warn_at) >= _WARN_THROTTLE_S
        ):
            self._failed = True
            self._last_warn_at = now
            logger.warning("kingdom name lookup failed for god_state")


async def build_god_state(
    registry: object,
    ledger: object,
    data_dir: str | Path | None = None,
    *,
    bridge: object | None = None,
    decision_log: object | None = None,
    kingdom_cache: KingdomNameCache | None = None,
    include_thoughts: bool = True,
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

    patron_ids = sorted(
        {pid for identity, _, _ in selected if (pid := _patron(identity)) is not None and pid >= 1}
    )
    kingdom_names: dict[int, str] = {}
    if bridge is not None and patron_ids:
        cache = kingdom_cache if kingdom_cache is not None else _cache_for_bridge(bridge)
        kingdom_names = cache.get_names(bridge, patron_ids)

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
            include_thoughts=include_thoughts,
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
    include_thoughts: bool = True,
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
    patron_religion = _patron_religion(god_id)
    cooldowns = _cooldowns(ledger, god_id)
    recent_actions = _recent_actions(decision_log, god_id)
    thought = _thought(decision_log, god_id) if include_thoughts else None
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
            patron_religion=patron_religion,
            portrait_urls=portrait_urls,
            cooldowns=cooldowns,
            recent_actions=recent_actions,  # type: ignore[arg-type]
            thought=thought,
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


def _patron_religion(god_id: str) -> _PatronReligion | None:
    ref = religion_service.current(god_id)
    if ref is None:
        return None
    rid = getattr(ref, "id", None)
    if isinstance(rid, bool) or not isinstance(rid, int):
        return None
    name = _text(getattr(ref, "name", None))
    if name is None:
        return None
    raw_color = getattr(ref, "color_hex", None)
    color = raw_color if isinstance(raw_color, str) and _is_color(raw_color) else None
    return _PatronReligion(id=rid, name=name, color_hex=color)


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


def _parse_kingdom_name(result: object) -> str | None:
    if not isinstance(result, Mapping):
        return None
    name = _text(result.get("name"))
    return None if name is None else name.strip()


def _cooldowns(ledger: object, god_id: str) -> dict[TierName, int]:
    cooldowns_left = getattr(ledger, "cooldowns_left", None)
    if not callable(cooldowns_left):
        return {}
    try:
        raw = cooldowns_left(god_id)
    except Exception:
        _COOLDOWN_WARNINGS.warn(god_id, "cooldowns lookup failed for %s", god_id)
        return {}
    _COOLDOWN_WARNINGS.clear(god_id)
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


def _query_actions(
    decision_log: object | None,
    god_id: str,
    limit: int,
    warnings: _WarningThrottle,
    warning_message: str,
) -> list[ActionRecord]:
    query = getattr(decision_log, "query", None)
    if not callable(query):
        return []
    try:
        rows = query(god_id=god_id, limit=limit)
    except Exception:
        warnings.warn(god_id, warning_message, god_id)
        return []
    warnings.clear(god_id)
    if not isinstance(rows, Sequence) or isinstance(rows, str | bytes):
        return []
    parsed: list[ActionRecord] = []
    for row in rows:
        if isinstance(row, ActionRecord) and row.god_id == god_id:
            parsed.append(row)
        elif isinstance(row, Mapping) and row.get("god_id") == god_id:
            try:
                parsed.append(ActionRecord.model_validate(row))
            except ValidationError:
                continue
    parsed.sort(key=lambda item: item.seq, reverse=True)
    return parsed


def _recent_actions(
    decision_log: object | None,
    god_id: str,
) -> list[dict[str, object]]:
    parsed = _query_actions(
        decision_log,
        god_id,
        MAX_RECENT_ACTIONS,
        _ACTION_WARNINGS,
        "recent actions lookup failed for %s",
    )
    return [
        {
            "tool": item.tool,
            "ok": item.ok,
            "year": item.year,
            "cost": item.cost,
        }
        for item in parsed[:MAX_RECENT_ACTIONS]
    ]


def _thought(
    decision_log: object | None,
    god_id: str,
) -> _Thought | None:
    parsed = _query_actions(
        decision_log,
        god_id,
        MAX_THOUGHT_QUERY,
        _THOUGHT_WARNINGS,
        "thought lookup failed for %s",
    )
    for item in parsed:
        if not item.ok or not isinstance(item.intent, str):
            continue
        text = item.intent.strip()
        if not text:
            continue
        return _Thought(
            seq=item.seq,
            tool=item.tool,
            text=text,
            year=item.year,
        )
    return None
