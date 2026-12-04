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
from pathlib import Path

from pydantic import ValidationError

from aigod.contracts.common import Emotion, Role
from aigod.contracts.errors import HubError
from aigod.contracts.overlay import GodStateMessage, OverlayGod, OverlayMessage
from aigod.contracts.studio import CharacterSheet
from aigod.overlay.portraits import portrait_urls_for_god, portrait_urls_for_sheet

logger = logging.getLogger(__name__)

FALLBACK_COLOR = "#888888"
_SPEAKING_ROLES = frozenset({Role.god.value, Role.narrator.value, Role.director.value})
_SHEET_CACHE: dict[Path, tuple[int, int, CharacterSheet | None]] = {}
_FAILED_BALANCE_GODS: set[str] = set()


async def build_god_state(
    registry: object,
    ledger: object,
    data_dir: str | Path | None = None,
) -> OverlayMessage:
    """One `god_state` for every enabled speaking identity in `registry`."""
    root = None if data_dir is None else Path(data_dir)
    gods: list[OverlayGod] = []
    for identity in registry.identities():  # type: ignore[attr-defined]
        god_id = getattr(identity, "god_id", None)
        if not isinstance(god_id, str):
            continue
        role = _speaking_role(identity)
        if role is None:
            continue
        if not registry.is_enabled(god_id):  # type: ignore[attr-defined]
            continue
        god = await _one_god(identity, god_id, role, ledger, root)
        if god is not None:
            gods.append(god)
    return OverlayMessage(GodStateMessage(type="god_state", gods=gods))


async def _one_god(
    identity: object,
    god_id: str,
    role: str,
    ledger: object,
    data_dir: Path | None,
) -> OverlayGod | None:
    identity_portraits = _portraits(identity)
    sheet, portrait_urls = await asyncio.to_thread(
        _load_assets, data_dir, god_id, identity_portraits
    )
    name = _name(identity, sheet, god_id)
    title = None if sheet is None else _text(sheet.title)
    color = _color(identity, sheet)
    try:
        return OverlayGod(
            god_id=god_id,
            role=role,  # type: ignore[arg-type]
            name=name,
            title=title,
            color_hex=color,
            mana=await _balance(ledger, god_id),
            mana_max=_mana_max(identity),
            patron_kingdom_id=_patron(identity),
            portrait_urls=portrait_urls,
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
