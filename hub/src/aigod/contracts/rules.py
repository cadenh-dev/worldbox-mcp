"""Triggers, prophecies, prayers, and bets. CONTRACTS.md section 6.

`Predicate` is a recursive discriminated union. A predicate object has exactly
one key: a leaf (`event`, `stat`, `year`, `exists`) or a combinator
(`all`, `any`, `not`).
"""

from __future__ import annotations

import math
import re
from enum import StrEnum
from types import UnionType
from typing import Annotated, Any, Union, get_args, get_origin

from pydantic import (
    ConfigDict,
    Discriminator,
    Field,
    RootModel,
    Tag,
    TypeAdapter,
    ValidationError,
    model_validator,
)

from aigod.contracts.common import ContractModel, GodId, MetaType, check_god_id
from aigod.contracts.events import Event

# Singular keys are not Event fields. They match membership in the plural lists.
_SINGULAR_IDS = frozenset({"kingdom_id", "actor_id"})
_MATCH_FIELDS = sorted((set(Event.model_fields) - {"params"}) | _SINGULAR_IDS)
_MATCH_KEY_PATTERN = "^(?:" + "|".join(_MATCH_FIELDS) + r"|params\..+)$"
_MATCH_KEY_RE = re.compile(_MATCH_KEY_PATTERN)


def _field_adapters() -> dict[str, TypeAdapter[Any]]:
    """One adapter per Event field, including that field's constraints."""
    adapters: dict[str, TypeAdapter[Any]] = {}
    for name, field in Event.model_fields.items():
        if name == "params":
            continue
        meta = [item for item in field.metadata if type(item).__name__ != "PlainSerializer"]
        annotation = field.annotation
        if meta:
            adapters[name] = TypeAdapter(Annotated[annotation, *meta])
        else:
            adapters[name] = TypeAdapter(annotation)
    return adapters


_FIELD_ADAPTERS = _field_adapters()


def _json_value(value: Any) -> bool:
    """True when `value` is finite JSON: null, bool, number, string, list, or object."""
    if isinstance(value, float):
        return math.isfinite(value)
    if value is None or isinstance(value, str | bool | int):
        return True
    if isinstance(value, list):
        return all(_json_value(item) for item in value)
    if isinstance(value, dict):
        return all(isinstance(key, str) and _json_value(item) for key, item in value.items())
    return False


def _unwrap(annotation: Any) -> Any:
    if get_origin(annotation) is Annotated:
        return _unwrap(get_args(annotation)[0])
    return annotation


def _bool_or_str_for_number(value: Any, annotation: Any) -> bool:
    """True when a bool or str was given for an int or float field."""
    annotation = _unwrap(annotation)
    origin = get_origin(annotation)
    if origin in (Union, UnionType):
        args = [arg for arg in get_args(annotation) if arg is not type(None)]
        if value is None or len(args) != 1:
            return False
        return _bool_or_str_for_number(value, args[0])
    if origin is list:
        if not isinstance(value, list):
            return False
        (item,) = get_args(annotation)
        return any(_bool_or_str_for_number(entry, item) for entry in value)
    if annotation is int or annotation is float:
        return isinstance(value, bool) or isinstance(value, str)
    return False


def _coerce_match(key: str, value: Any) -> Any:
    """Return `value` checked against the Event field `key` names."""
    if _MATCH_KEY_RE.fullmatch(key) is None:
        raise ValueError(f"misspelled event field: {key}")
    if key.startswith("params."):
        if not _json_value(value):
            raise ValueError(f"{key} must be a JSON value")
        return value
    if key in _SINGULAR_IDS:
        if type(value) is not int:
            raise ValueError(f"{key} has the wrong type")
        return value
    try:
        coerced = _FIELD_ADAPTERS[key].validate_python(value)
    except ValidationError as exc:
        raise ValueError(f"{key} does not match the event field") from exc
    if _bool_or_str_for_number(value, Event.model_fields[key].annotation):
        raise ValueError(f"{key} does not match the event field")
    if key == "caused_by":
        if coerced is None or coerced == "nature":
            return coerced
        return check_god_id(coerced)
    return coerced


class CompareOp(StrEnum):
    """Comparison used by `stat` and `year` leaves."""

    lt = "<"
    le = "<="
    eq = "=="
    ge = ">="
    gt = ">"
    ne = "!="


class Repeat(StrEnum):
    """Whether a trigger arms again after it fires."""

    once = "once"
    every = "every"


class TriggerState(StrEnum):
    """Lifecycle of a trigger."""

    armed = "armed"
    fired = "fired"
    expired = "expired"
    cancelled = "cancelled"


class ProphecyState(StrEnum):
    """Lifecycle of a prophecy."""

    open = "open"
    fulfilled = "fulfilled"
    failed = "failed"


class PrayerNeed(StrEnum):
    """What a city is asking for."""

    famine = "famine"
    plague = "plague"
    war = "war"
    monsters = "monsters"
    disaster = "disaster"


class PrayerState(StrEnum):
    """Lifecycle of a prayer."""

    open = "open"
    answered = "answered"
    ignored = "ignored"
    expired = "expired"


class BetState(StrEnum):
    """Lifecycle of a bet."""

    proposed = "proposed"
    active = "active"
    won = "won"
    lost = "lost"
    void = "void"


class EventMatch(ContractModel):
    """Keys are `Event` fields or `params.<name>`.

    `kingdom_id` and `actor_id` match membership in `kingdom_ids` and `actor_ids`.
    Every other key is an exact match.
    """

    model_config = ConfigDict(
        extra="allow",
        populate_by_name=True,
        serialize_by_alias=True,
        json_schema_extra={"propertyNames": {"pattern": _MATCH_KEY_PATTERN}},
    )

    @model_validator(mode="before")
    @classmethod
    def reject_empty_strings(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        if not data:
            raise ValueError("event match must not be empty")
        cleaned: dict[str, Any] = {}
        for key, value in data.items():
            if not isinstance(key, str):
                raise ValueError("event match keys must be strings")
            coerced = _coerce_match(key, value)
            if not key.startswith("params.") and (
                coerced == "" or (isinstance(coerced, list) and any(item == "" for item in coerced))
            ):
                raise ValueError(f"{key} must not be an empty string")
            cleaned[key] = coerced
        return cleaned

    def matches(self, event: Event) -> bool:
        """True when every key matches `event`."""
        found = self.model_extra or {}
        for key, expected in found.items():
            if key == "kingdom_id":
                if expected not in event.kingdom_ids:
                    return False
            elif key == "actor_id":
                if expected not in event.actor_ids:
                    return False
            elif key.startswith("params."):
                name = key.removeprefix("params.")
                if name not in event.params or event.params[name] != expected:
                    return False
            elif getattr(event, key) != expected:
                return False
        return True


class StatCheck(ContractModel):
    """Compare the latest stats row for one meta object."""

    meta: MetaType
    id: int | str
    field: str = Field(min_length=1)
    op: CompareOp
    value: int | float


class YearCheck(ContractModel):
    """Compare the current game year."""

    op: CompareOp
    value: int


class ExistsCheck(ContractModel):
    """The meta object exists. `id` may be a kingdom id or a `$placeholder`."""

    meta: MetaType
    id: int | str


class EventLeaf(ContractModel):
    """Match a new `Event`."""

    event: EventMatch


class StatLeaf(ContractModel):
    """Match a stats row."""

    stat: StatCheck


class YearLeaf(ContractModel):
    """Match the current year."""

    year: YearCheck


class ExistsLeaf(ContractModel):
    """Match object existence."""

    exists: ExistsCheck


class AllLeaf(ContractModel):
    """Every child predicate is true."""

    all: list[Predicate] = Field(min_length=1)


class AnyLeaf(ContractModel):
    """At least one child predicate is true."""

    any: list[Predicate] = Field(min_length=1)


class NotLeaf(ContractModel):
    """The child predicate is false."""

    not_: Predicate = Field(alias="not")


def _as_object(value: Any) -> dict[str, Any]:
    if isinstance(value, RootModel):
        dumped = value.model_dump(by_alias=True)
        if isinstance(dumped, dict):
            return dumped
        raise ValueError("predicate must be an object")
    if isinstance(value, ContractModel):
        return value.model_dump(by_alias=True)
    if isinstance(value, dict):
        return value
    raise ValueError("predicate must be an object")


def _predicate_tag(value: Any) -> str:
    """Return the single predicate key. An unknown key is returned as-is so the union fails."""
    try:
        data = _as_object(value)
    except ValueError:
        return ""
    if len(data) != 1:
        return ""
    return str(next(iter(data)))


PredicateUnion = Annotated[
    (
        Annotated[EventLeaf, Tag("event")]
        | Annotated[StatLeaf, Tag("stat")]
        | Annotated[YearLeaf, Tag("year")]
        | Annotated[ExistsLeaf, Tag("exists")]
        | Annotated[AllLeaf, Tag("all")]
        | Annotated[AnyLeaf, Tag("any")]
        | Annotated[NotLeaf, Tag("not")]
    ),
    Discriminator(_predicate_tag),
]


class Predicate(RootModel[PredicateUnion]):
    """One predicate object. The root is the leaf or combinator, not a wrapper."""


class AtYear(ContractModel):
    """Fire when the game reaches this year."""

    at_year: int


class InYears(ContractModel):
    """Fire this many years after the trigger is armed."""

    in_years: int = Field(ge=0)


def _when_tag(value: Any) -> str:
    try:
        data = _as_object(value)
    except ValueError:
        return ""
    if set(data) == {"at_year"}:
        return "at_year"
    if set(data) == {"in_years"}:
        return "in_years"
    return "predicate"


When = Annotated[
    (
        Annotated[AtYear, Tag("at_year")]
        | Annotated[InYears, Tag("in_years")]
        | Annotated[Predicate, Tag("predicate")]
    ),
    Discriminator(_when_tag),
]


class TriggerThen(ContractModel):
    """Tool call made when a trigger fires."""

    tool: str = Field(min_length=1)
    args: dict[str, Any] = Field(default_factory=dict)


class TriggerRule(ContractModel):
    """A god's armed reaction. Mana is charged when it fires."""

    rule_id: str = Field(min_length=1)
    god_id: GodId
    when: When
    then: TriggerThen
    repeat: Repeat
    max_fires: int = Field(default=1, ge=1)
    expires_year: int | None = None
    state: TriggerState
    mana_on_fire: bool = True


class Prophecy(ContractModel):
    """A public claim. Fulfilled pays `stake * 2`; failed loses the stake."""

    prophecy_id: str = Field(min_length=1)
    god_id: GodId
    text: str = Field(min_length=1)
    condition: Predicate
    deadline_year: int
    stake: int = Field(ge=0)
    state: ProphecyState
    resolved_year: int | None = None


class Prayer(ContractModel):
    """A kingdom asking its patron for help."""

    prayer_id: str = Field(min_length=1)
    kingdom_id: int
    city_id: int | None = None
    need: PrayerNeed
    severity: int = Field(ge=1, le=5)
    text: str = Field(min_length=1)
    patron_god_id: GodId | None = None
    created_year: int
    expires_year: int
    state: PrayerState
    answered_by: GodId | None = None


class Bet(ContractModel):
    """A wager between two gods."""

    bet_id: str = Field(min_length=1)
    proposer: GodId
    acceptor: GodId | None = None
    claim_text: str = Field(min_length=1)
    condition: Predicate
    deadline_year: int
    stake: int = Field(ge=0)
    state: BetState


for _model in (
    EventLeaf,
    StatLeaf,
    YearLeaf,
    ExistsLeaf,
    AllLeaf,
    AnyLeaf,
    NotLeaf,
    Predicate,
    AtYear,
    InYears,
    TriggerRule,
    Prophecy,
    Prayer,
    Bet,
):
    _model.model_rebuild()
