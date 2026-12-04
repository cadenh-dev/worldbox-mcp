"""Build a `god_state` message from the god registry and the mana ledger.

Name and color come from the identity when it has them, then from
`data/gods/<god_id>/character.json`, then from the god id and a neutral color.
Portrait URLs are taken from the identity. The character sheet stores file
paths, and the portrait route belongs to a later package.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from pydantic import ValidationError

from aigod.contracts.common import Role
from aigod.contracts.overlay import GodStateMessage, OverlayGod, OverlayMessage
from aigod.contracts.studio import CharacterSheet

logger = logging.getLogger(__name__)

FALLBACK_COLOR = "#888888"


async def build_god_state(
    registry: object,
    ledger: object,
    data_dir: str | Path | None = None,
) -> OverlayMessage:
    """One `god_state` for every non-human god the registry can list."""
    root = None if data_dir is None else Path(data_dir)
    gods: list[OverlayGod] = []
    for identity in iter_identities(registry):
        god = await _one_god(identity, ledger, root)
        if god is not None:
            gods.append(god)
    return OverlayMessage(GodStateMessage(type="god_state", gods=gods))


def iter_identities(registry: object) -> list[object]:
    """Gods in registry order.

    A public `identities`, `gods`, or `all` method wins. The h02 registry
    stores ids on `_order` and returns each one from `get`.
    """
    for name in ("identities", "gods", "all"):
        method = getattr(registry, name, None)
        if not callable(method):
            continue
        found = method()
        if isinstance(found, str | bytes):
            continue
        try:
            return list(found)
        except TypeError:
            continue
    order = getattr(registry, "_order", None)
    getter = getattr(registry, "get", None)
    if isinstance(order, list) and callable(getter):
        return [getter(god_id) for god_id in order]
    return []


async def _one_god(
    identity: object,
    ledger: object,
    data_dir: Path | None,
) -> OverlayGod | None:
    god_id = getattr(identity, "god_id", None)
    if not isinstance(god_id, str):
        return None
    if _is_human(identity, god_id):
        return None
    sheet = await asyncio.to_thread(_read_sheet, data_dir, god_id)
    name = _name(identity, sheet, god_id)
    color = _color(identity, sheet)
    try:
        return OverlayGod(
            god_id=god_id,
            name=name,
            color_hex=color,
            mana=await _balance(ledger, god_id),
            mana_max=_mana_max(identity),
            patron_kingdom_id=_patron(identity),
            portrait_urls=_portraits(identity),
        )
    except ValidationError:
        logger.warning("skipped god_state row for %s", god_id)
        return None


def _is_human(identity: object, god_id: str) -> bool:
    if god_id == "human":
        return True
    role = getattr(identity, "role", None)
    value = role.value if isinstance(role, Role) else role
    return value == Role.human.value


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


def _portraits(identity: object) -> dict[str, str]:
    raw = getattr(identity, "portrait_urls", None)
    if not isinstance(raw, dict):
        return {}
    cleaned: dict[str, str] = {}
    for key, value in raw.items():
        name = key.value if hasattr(key, "value") else key
        if not isinstance(name, str) or not isinstance(value, str) or value == "":
            continue
        if name not in ("neutral", "angry", "pleased", "shocked"):
            continue
        cleaned[name] = value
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
        logger.warning("mana balance failed for %s", god_id)
        return 0
    if not _nonneg_int(value):
        return 0
    return value


def _read_sheet(data_dir: Path | None, god_id: str) -> CharacterSheet | None:
    if data_dir is None:
        return None
    path = data_dir / "gods" / god_id / "character.json"
    if not path.is_file():
        return None
    try:
        return CharacterSheet.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValidationError, UnicodeError):
        logger.warning("character sheet for %s could not be read", god_id)
        return None


def _text(value: object) -> str | None:
    if isinstance(value, str) and value.strip() != "":
        return value
    return None


def _nonneg_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0
