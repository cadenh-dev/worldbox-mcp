"""Triggers, prophecies, prayers, and bets. CONTRACTS.md section 6.

`Predicate` is a recursive discriminated union. A predicate object has exactly
one key: a leaf (`event`, `stat`, `year`, `exists`) or a combinator
(`all`, `any`, `not`).
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Any

from pydantic import ConfigDict, Discriminator, Field, RootModel, Tag, model_validator

from aigod.contracts.common import ContractModel, GodId, MetaType
from aigod.contracts.events import Event

# `kingdom_id` is the key in the section 6.1 example. The normalized event stores
# `kingdom_ids`. Both match.
_EVENT_FIELDS = set(Event.model_fields) | {"kingdom_id"}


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
    """Keys are `Event` fields or `params.<name>`. Values are the match."""

    model_config = ConfigDict(extra="allow", populate_by_name=True, serialize_by_alias=True)

    @model_validator(mode="before")
    @classmethod
    def only_event_fields(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        for key in data:
            if key in _EVENT_FIELDS or (key.startswith("params.") and key != "params."):
                continue
            raise ValueError(f"unknown event field: {key}")
        return data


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
