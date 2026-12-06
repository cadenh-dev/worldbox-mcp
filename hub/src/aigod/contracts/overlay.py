"""Overlay websocket messages. CONTRACTS.md section 11.

`OverlayMessage` is a discriminated union on `type`.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field, RootModel

from aigod.contracts.common import ColorHex, ContractModel, Emotion, GodId
from aigod.contracts.config import TierName
from aigod.contracts.events import Event


class TitleStyle(StrEnum):
    """Title-card layout."""

    era = "era"
    chapter = "chapter"
    ending = "ending"


class ClearTarget(StrEnum):
    """What `clear` removes."""

    all = "all"
    subtitle = "subtitle"
    chart = "chart"
    title_card = "title_card"
    poll = "poll"


class OverlayPage(StrEnum):
    """Page that sent `hello`."""

    overlay = "overlay"
    dashboard = "dashboard"
    tree = "tree"


class _RecentAction(ContractModel):
    """One recent acting-tool summary on a god card."""

    tool: str = Field(min_length=1)
    ok: bool
    year: int | None = None
    cost: int = Field(ge=0)


class _PatronReligion(ContractModel):
    """Patron religion summary on a god card."""

    id: int
    name: str = Field(min_length=1)
    color_hex: ColorHex | None = None


class _Thought(ContractModel):
    """Latest acting-tool intent on a god card."""

    seq: int = Field(ge=1)
    tool: str = Field(min_length=1)
    text: str = Field(min_length=1, max_length=300)
    year: int | None = None


class OverlayGod(ContractModel):
    """One god on the overlay.

    `portrait_urls` may hold any subset of the four emotions.
    """

    god_id: GodId
    role: Literal["god", "narrator", "director"] = "god"
    name: str = Field(min_length=1)
    title: str | None = None
    color_hex: ColorHex
    mana: int = Field(ge=0)
    mana_max: int = Field(ge=0)
    patron_kingdom_id: int | None = Field(default=None, ge=1)
    patron_kingdom_name: str | None = None
    patron_religion: _PatronReligion | None = None
    portrait_urls: dict[Emotion, str]
    cooldowns: dict[TierName, Annotated[int, Field(ge=1)]] = Field(default_factory=dict)
    recent_actions: list[_RecentAction] = Field(default_factory=list, max_length=3)
    thought: _Thought | None = None


class GodStateMessage(ContractModel):
    """Full god roster, mana, and portraits."""

    type: Literal["god_state"]
    gods: list[OverlayGod]


class SpeakStartMessage(ContractModel):
    """A spoken line started."""

    type: Literal["speak_start"]
    cue_id: str = Field(min_length=1)
    god_id: GodId
    text: str = Field(min_length=1, max_length=280)
    emotion: Emotion
    audio_url: str | None = None
    duration_s: float = Field(gt=0, allow_inf_nan=False)


class SpeakEndMessage(ContractModel):
    """A spoken line ended."""

    type: Literal["speak_end"]
    cue_id: str = Field(min_length=1)
    god_id: GodId


class SubtitleMessage(ContractModel):
    """One subtitle line."""

    type: Literal["subtitle"]
    text: str = Field(min_length=1)
    speaker: str | None = None
    duration_s: float = Field(gt=0, allow_inf_nan=False)


class TitleCardMessage(ContractModel):
    """A full-frame title."""

    type: Literal["title_card"]
    title: str = Field(min_length=1)
    subtitle: str | None = None
    duration_s: float = Field(gt=0, allow_inf_nan=False)
    style: TitleStyle


class TickerItem(ContractModel):
    """One line in the ticker."""

    text: str = Field(min_length=1)
    importance: int = Field(ge=0, le=100)
    year: int | None = Field(default=None, ge=0)
    god_id: str | None = None


class TickerMessage(ContractModel):
    """Scrolling news items."""

    type: Literal["ticker"]
    items: list[TickerItem]


class ChartSeries(ContractModel):
    """One line on a chart. Each point is `[year, value]`."""

    name: str = Field(min_length=1)
    color_hex: ColorHex
    points: list[tuple[int, float]]


class ChartMessage(ContractModel):
    """A chart shown for `duration_s` seconds."""

    type: Literal["chart"]
    chart_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    series: list[ChartSeries]
    duration_s: float = Field(gt=0, allow_inf_nan=False)


class EventMessage(ContractModel):
    """Push one normalized event to the page."""

    type: Literal["event"]
    event: Event


class PollOption(ContractModel):
    """One option in a viewer poll."""

    index: int = Field(ge=1, le=4)
    label: str = Field(min_length=1, max_length=40)
    votes: int = Field(ge=0)


class PollMessage(ContractModel):
    """Live viewer poll state."""

    type: Literal["poll"]
    poll_id: str = Field(min_length=1)
    question: str = Field(min_length=1, max_length=120)
    state: Literal["open", "closed"]
    options: list[PollOption] = Field(min_length=2, max_length=4)
    total_votes: int = Field(ge=0)
    seconds_left: float = Field(ge=0, allow_inf_nan=False)
    winner_index: int | None = Field(default=None, ge=1, le=4)
    executed: bool | None = None


class ClearMessage(ContractModel):
    """Remove overlay elements."""

    type: Literal["clear"]
    what: ClearTarget


class HelloMessage(ContractModel):
    """First message from a page. The hub checks `token`."""

    type: Literal["hello"]
    page: OverlayPage
    token: str = Field(min_length=1)


OverlayUnion = Annotated[
    GodStateMessage
    | SpeakStartMessage
    | SpeakEndMessage
    | SubtitleMessage
    | TitleCardMessage
    | TickerMessage
    | ChartMessage
    | EventMessage
    | PollMessage
    | ClearMessage
    | HelloMessage,
    Field(discriminator="type"),
]


class OverlayMessage(RootModel[OverlayUnion]):
    """One websocket JSON object, either hub to page or the page's `hello`."""
