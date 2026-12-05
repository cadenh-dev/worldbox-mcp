"""Ids, enums, and time helpers shared by every contract model.

Patterns and time fields follow DECISIONS D-15.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PlainSerializer,
    StringConstraints,
    model_validator,
)

GOD_ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,31}$")
EPISODE_ID_RE = re.compile(
    r"^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})-([a-z0-9]+(?:-[a-z0-9]+)*)$"
)
COLOR_HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")


class Emotion(StrEnum):
    """Portrait and speech emotion."""

    neutral = "neutral"
    angry = "angry"
    pleased = "pleased"
    shocked = "shocked"


class Role(StrEnum):
    """Who is calling the hub. See CONTRACTS.md section 8.1."""

    god = "god"
    director = "director"
    narrator = "narrator"
    observer = "observer"
    human = "human"
    audience = "audience"


class MetaType(StrEnum):
    """Meta-object kind for `aigod_meta_*` and stat predicates."""

    religion = "religion"
    culture = "culture"
    language = "language"
    clan = "clan"
    family = "family"
    subspecies = "subspecies"
    alliance = "alliance"
    army = "army"
    kingdom = "kingdom"
    city = "city"


def check_god_id(value: object) -> str:
    """Return `value` when it matches the god id pattern."""
    if isinstance(value, str) and GOD_ID_RE.fullmatch(value):
        return value
    raise ValueError("god_id must match ^[a-z][a-z0-9_]{1,31}$")


def check_color_hex(value: object) -> str:
    """Return `value` when it is a `#RRGGBB` color."""
    if isinstance(value, str) and COLOR_HEX_RE.fullmatch(value):
        return value
    raise ValueError("color must be #RRGGBB")


def parse_episode_id(value: object) -> str:
    """Return an episode id, or raise when the UTC stamp or slug is invalid."""
    if not isinstance(value, str):
        raise ValueError("episode_id must be a string")
    match = EPISODE_ID_RE.fullmatch(value)
    if match is None:
        raise ValueError("episode_id must be YYYYMMDD-HHMMSS-<slug>")
    parts = [int(match.group(index)) for index in range(1, 7)]
    try:
        datetime(parts[0], parts[1], parts[2], parts[3], parts[4], parts[5], tzinfo=UTC)
    except ValueError as exc:
        raise ValueError("episode_id has an invalid UTC timestamp") from exc
    return value


def parse_wall_time(value: str) -> datetime:
    """Parse an ISO 8601 UTC timestamp. Naive and non-UTC values are rejected."""
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError("wall_time must be an ISO 8601 UTC string") from exc
    if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
        raise ValueError("wall_time must be UTC")
    return parsed.astimezone(UTC)


def format_wall_time(value: datetime) -> str:
    """Format a UTC timestamp as `YYYY-MM-DDTHH:MM:SSZ`."""
    utc = value.astimezone(UTC)
    if utc.microsecond:
        fraction = f"{utc.microsecond:06d}".rstrip("0")
        return utc.strftime("%Y-%m-%dT%H:%M:%S") + f".{fraction}Z"
    return utc.strftime("%Y-%m-%dT%H:%M:%SZ")


def utc_now() -> datetime:
    """Current time in UTC."""
    return datetime.now(UTC)


def _wall_time(value: object) -> datetime:
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() != timedelta(0):
            raise ValueError("wall_time must be UTC")
        return value.astimezone(UTC)
    if isinstance(value, str):
        return parse_wall_time(value)
    raise ValueError("wall_time must be an ISO 8601 UTC string")


def _patron_kingdom(value: object) -> Literal["auto"] | int | None:
    """`None`, the string `auto`, or a kingdom id. The default is null, not `auto`."""
    if value is None:
        return None
    if value == "auto":
        return "auto"
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError('patron_kingdom must be "auto", a kingdom id, or null')
    if value < 1:
        raise ValueError("kingdom id must be >= 1")
    return value


def _reject_empty_strings(data: Any) -> Any:
    """Empty strings are not a stand-in for null. Omit the field or send null."""
    if isinstance(data, dict):
        for key, value in data.items():
            if value == "" or (isinstance(value, list) and any(item == "" for item in value)):
                raise ValueError(f"{key} must not be an empty string")
    return data


class ContractModel(BaseModel):
    """Base for every JSON shape. Unknown fields are rejected.

    `params`, `extra`, and `args` stay open because they are dict fields, not
    extra model fields. Models that must accept dynamic keys override this config.
    """

    model_config = ConfigDict(
        extra="forbid",
        populate_by_name=True,
        serialize_by_alias=True,
    )

    @model_validator(mode="before")
    @classmethod
    def reject_empty_strings(cls, data: Any) -> Any:
        return _reject_empty_strings(data)


GodId = Annotated[
    str,
    StringConstraints(pattern=GOD_ID_RE.pattern),
    BeforeValidator(check_god_id),
]
EpisodeId = Annotated[
    str,
    StringConstraints(pattern=EPISODE_ID_RE.pattern),
    BeforeValidator(parse_episode_id),
]
ColorHex = Annotated[
    str,
    StringConstraints(pattern=COLOR_HEX_RE.pattern),
    BeforeValidator(check_color_hex),
]
WallTime = Annotated[
    datetime,
    BeforeValidator(_wall_time),
    PlainSerializer(format_wall_time, when_used="json"),
]
PatronKingdom = Annotated[
    Literal["auto"] | Annotated[int, Field(ge=1)] | None,
    BeforeValidator(_patron_kingdom),
]


class PageParams(ContractModel):
    """Shared list window from CONTRACTS.md section 1.

    `limit` is 1..500 and defaults to 50. `offset` is >= 0 and defaults to 0.
    """

    limit: int = Field(default=50, ge=1, le=500)
    offset: int = Field(default=0, ge=0)
