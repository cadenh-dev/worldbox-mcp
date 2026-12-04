"""Persistent storage and validation for god character sheets."""

from __future__ import annotations

import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

from pydantic import ValidationError

from aigod.contracts.common import COLOR_HEX_RE, GOD_ID_RE, Emotion, check_god_id
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.studio import CharacterSheet

MAX_NAME_LENGTH = 24
MAX_TITLE_LENGTH = 40
MAX_APPEARANCE_PROMPT_LENGTH = 600
MAX_CATCHPHRASES = 3

CHARACTER_FILENAME = "character.json"


def validate_character_fields(
    *,
    name: str,
    title: str,
    domain: str,
    personality: str,
    appearance_prompt: str,
    color_hex: str,
    catchphrases: list[str],
) -> tuple[str, str, str, str, str, str, list[str]]:
    """Validate and normalize user-supplied character sheet fields.

    Raises `HubError(BAD_ARGS)` with a clear message on any violation.
    """
    clean_name = _require_text("name", name, max_length=MAX_NAME_LENGTH)
    clean_title = _require_text("title", title, max_length=MAX_TITLE_LENGTH)
    clean_domain = _require_text("domain", domain)
    clean_personality = _require_text("personality", personality)
    clean_appearance = _require_text(
        "appearance_prompt",
        appearance_prompt,
        max_length=MAX_APPEARANCE_PROMPT_LENGTH,
    )
    if not isinstance(color_hex, str) or COLOR_HEX_RE.fullmatch(color_hex) is None:
        raise HubError(HubErrorCode.BAD_ARGS, "color_hex must be #RRGGBB")
    if not isinstance(catchphrases, list):
        raise HubError(HubErrorCode.BAD_ARGS, "catchphrases must be a list of strings")
    if len(catchphrases) > MAX_CATCHPHRASES:
        raise HubError(
            HubErrorCode.BAD_ARGS,
            f"catchphrases must have at most {MAX_CATCHPHRASES} items",
        )
    clean_phrases: list[str] = []
    for index, phrase in enumerate(catchphrases):
        if not isinstance(phrase, str) or phrase.strip() == "":
            raise HubError(
                HubErrorCode.BAD_ARGS,
                f"catchphrases[{index}] must be a non-empty string",
            )
        clean_phrases.append(phrase.strip())
    return (
        clean_name,
        clean_title,
        clean_domain,
        clean_personality,
        clean_appearance,
        color_hex,
        clean_phrases,
    )


def normalize_portrait_path(path_text: str) -> str:
    """Validate that a portrait path is relative to the god folder and return POSIX form."""
    if not isinstance(path_text, str) or path_text.strip() == "":
        raise HubError(HubErrorCode.BAD_ARGS, "portrait path must not be empty")
    posix_raw = path_text.strip().replace("\\", "/")
    if (
        posix_raw.startswith("/")
        or (len(posix_raw) >= 2 and posix_raw[0].isalpha() and posix_raw[1] == ":")
        or Path(path_text.strip()).is_absolute()
    ):
        raise HubError(
            HubErrorCode.BAD_ARGS,
            f"portrait path must be relative to the god folder: {path_text}",
        )
    pure = PurePosixPath(posix_raw)
    if not pure.parts or pure.parts == (".",) or ".." in pure.parts:
        raise HubError(
            HubErrorCode.BAD_ARGS,
            f"portrait path must stay inside the god folder: {path_text}",
        )
    return pure.as_posix()


class CharacterStore:
    """Store `data/gods/<god_id>/character.json` across episodes."""

    def __init__(self, data_dir: str | Path) -> None:
        self._data_dir = Path(data_dir)
        self._gods_dir = self._data_dir / "gods"

    @property
    def data_dir(self) -> Path:
        """Root data directory."""
        return self._data_dir

    @property
    def gods_dir(self) -> Path:
        """Directory containing per-god character folders."""
        return self._gods_dir

    def god_dir(self, god_id: str) -> Path:
        """Return `data/gods/<god_id>` after validating `god_id`."""
        return self._gods_dir / _validate_god_id(god_id)

    def sheet_path(self, god_id: str) -> Path:
        """Return `data/gods/<god_id>/character.json`."""
        return self.god_dir(god_id) / CHARACTER_FILENAME

    def exists(self, god_id: str) -> bool:
        """True when a character sheet file exists for `god_id`."""
        return self.sheet_path(god_id).is_file()

    def get(self, god_id: str) -> CharacterSheet | None:
        """Return the stored `CharacterSheet` for `god_id`, or `None` when absent."""
        path = self.sheet_path(god_id)
        if not path.is_file():
            return None
        try:
            return CharacterSheet.model_validate_json(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, ValidationError) as exc:
            raise HubError(
                HubErrorCode.BAD_ARGS,
                f"invalid character sheet for {god_id}: {exc}",
            ) from exc

    def save(self, sheet: CharacterSheet) -> CharacterSheet:
        """Validate and persist `sheet`, bumping `version` on updates."""
        _validate_god_id(sheet.god_id)
        (
            clean_name,
            clean_title,
            clean_domain,
            clean_personality,
            clean_appearance,
            color_hex,
            phrases,
        ) = validate_character_fields(
            name=sheet.name,
            title=sheet.title,
            domain=sheet.domain,
            personality=sheet.personality,
            appearance_prompt=sheet.appearance_prompt,
            color_hex=sheet.color_hex,
            catchphrases=sheet.catchphrases,
        )
        normalized_portraits: dict[Emotion, str] = {
            emotion: normalize_portrait_path(rel_path)
            for emotion, rel_path in sheet.portraits.items()
        }

        existing = self.get(sheet.god_id)
        if existing is None:
            next_version = max(1, sheet.version)
        else:
            next_version = max(existing.version, sheet.version) + 1

        stored = sheet.model_copy(
            update={
                "name": clean_name,
                "title": clean_title,
                "domain": clean_domain,
                "personality": clean_personality,
                "appearance_prompt": clean_appearance,
                "color_hex": color_hex,
                "catchphrases": phrases,
                "portraits": normalized_portraits,
                "version": next_version,
            }
        )
        # Re-validate the full contract model after normalization.
        validated = CharacterSheet.model_validate(stored.model_dump())

        target = self.sheet_path(validated.god_id)
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = validated.model_dump_json(indent=2) + "\n"
        _atomic_write_text(target, payload)
        return validated

    def list_sheets(self) -> list[CharacterSheet]:
        """Return every active god character sheet under `data/gods/`, sorted by `god_id`."""
        if not self._gods_dir.is_dir():
            return []
        sheets: list[CharacterSheet] = []
        for entry in sorted(self._gods_dir.iterdir(), key=lambda p: p.name):
            if not entry.is_dir():
                continue
            if GOD_ID_RE.fullmatch(entry.name) is None:
                continue
            sheet = self.get(entry.name)
            if sheet is not None:
                sheets.append(sheet)
        return sheets

    def archive(self, god_id: str, *, now: datetime | None = None) -> Path:
        """Archive `data/gods/<god_id>/` to `<god_id>.<timestamp>/` without deleting files."""
        source = self.god_dir(god_id)
        if not source.exists():
            raise HubError(
                HubErrorCode.NOT_FOUND,
                f"character folder not found for god: {god_id}",
            )
        moment = datetime.now(UTC) if now is None else now.astimezone(UTC)
        stamp = moment.strftime("%Y%m%d-%H%M%S")
        candidate = self._gods_dir / f"{god_id}.{stamp}"
        suffix = 1
        while candidate.exists():
            candidate = self._gods_dir / f"{god_id}.{stamp}-{suffix}"
            suffix += 1
        source.rename(candidate)
        return candidate


def _validate_god_id(god_id: str) -> str:
    try:
        return check_god_id(god_id)
    except ValueError as exc:
        raise HubError(HubErrorCode.BAD_ARGS, str(exc)) from exc


def _require_text(field_name: str, value: str, *, max_length: int | None = None) -> str:
    if not isinstance(value, str):
        raise HubError(HubErrorCode.BAD_ARGS, f"{field_name} must be a string")
    stripped = value.strip()
    if stripped == "":
        raise HubError(HubErrorCode.BAD_ARGS, f"{field_name} must not be empty")
    if max_length is not None and len(stripped) > max_length:
        raise HubError(
            HubErrorCode.BAD_ARGS,
            f"{field_name} must be at most {max_length} characters",
        )
    return stripped


def _atomic_write_text(target: Path, content: str) -> None:
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        tmp_path.write_text(content, encoding="utf-8", newline="\n")
        os.replace(tmp_path, target)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
