"""Bridge command result shapes. CONTRACTS.md section 2.

Command arguments stay with the command that reads them. This module is the
JSON each command returns.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import Field, StringConstraints, field_validator, model_validator

from aigod.contracts.common import ColorHex, ContractModel, MetaType


class PingResult(ContractModel):
    """`aigod_ping` result. `year` is absent when no world is loaded."""

    plugin_version: str = Field(min_length=1)
    game_version: str = Field(min_length=1)
    world_loaded: bool
    year: int | None = None


class WorldTimeResult(ContractModel):
    """`aigod_world_time` result. `speed_id` is null when the game does not expose it."""

    year: int
    game_time: float = Field(allow_inf_nan=False)
    age_id: str = Field(min_length=1)
    paused: bool
    speed_id: str | None = Field(default=None, min_length=1)


class RawEvent(ContractModel):
    """One chronicle line from the in-game ring buffer."""

    seq: int = Field(ge=1)
    asset_id: str = Field(min_length=1)
    game_time: float = Field(allow_inf_nan=False)
    year: int
    special1: str | None = None
    special2: str | None = None
    special3: str | None = None
    unit_id: int | None = None
    kingdom_id: int | None = None
    x: int | None = None
    y: int | None = None


class EventsPage(ContractModel):
    """`aigod_events_since` result."""

    events: list[RawEvent]
    next_cursor: int = Field(ge=0)
    dropped: int = Field(ge=0)


class EquipmentItem(ContractModel):
    """One worn item."""

    slot: str = Field(min_length=1)
    item_id: str = Field(min_length=1)
    name: str = Field(min_length=1)


class ActorDetail(ContractModel):
    """Full actor record returned by get and set."""

    id: int
    name: str = Field(min_length=1)
    species_id: str = Field(min_length=1)
    alive: bool
    x: int
    y: int
    age: int = Field(ge=0)
    level: int = Field(ge=0)
    health: int = Field(ge=0)
    max_health: int = Field(ge=0)
    kills: int = Field(ge=0)
    kingdom_id: int | None = None
    city_id: int | None = None
    clan_id: int | None = None
    family_id: int | None = None
    culture_id: int | None = None
    religion_id: int | None = None
    language_id: int | None = None
    parent_ids: list[int]
    is_king: bool
    is_city_leader: bool
    is_favorite: bool
    traits: list[str]
    equipment: list[EquipmentItem]


class TraitRejection(ContractModel):
    """A trait the game refused to add or remove."""

    id: str = Field(min_length=1)
    reason: str = Field(min_length=1)


class ActorTraitsResult(ContractModel):
    """`aigod_actor_traits` result."""

    traits: list[str]
    added: list[str]
    removed: list[str]
    rejected: list[TraitRejection]


class TraitInfo(ContractModel):
    """One trait in a catalog."""

    id: str = Field(min_length=1)
    group: str = Field(min_length=1)
    name: str = Field(min_length=1)


class TraitCatalog(ContractModel):
    """`aigod_traits_list` result."""

    traits: list[TraitInfo]


class ItemInfo(ContractModel):
    """One item in the catalog."""

    id: str = Field(min_length=1)
    slot: str = Field(min_length=1)
    name: str = Field(min_length=1)


class ItemCatalog(ContractModel):
    """`aigod_items_list` result."""

    items: list[ItemInfo]


class EquipmentResult(ContractModel):
    """`aigod_actor_equip` and `aigod_actor_unequip` result."""

    equipment: list[EquipmentItem]


class OrderResult(ContractModel):
    """`aigod_actor_order` result."""

    accepted: bool
    reason: str | None = None


class LawEntry(ContractModel):
    """One world law."""

    id: str = Field(min_length=1)
    enabled: bool


class LawsResult(ContractModel):
    """`aigod_laws_list` result."""

    laws: list[LawEntry]


class LawSetResult(ContractModel):
    """`aigod_law_set` result."""

    id: str = Field(min_length=1)
    enabled: bool


class AgeStatus(ContractModel):
    """`aigod_age_get` result."""

    current_id: str = Field(min_length=1)
    next_id: str = Field(min_length=1)
    seconds_to_next: float = Field(ge=0, allow_inf_nan=False)
    paused: bool


class AgeChangeResult(ContractModel):
    """`aigod_age_set` result."""

    current_id: str = Field(min_length=1)
    next_id: str = Field(min_length=1)


class WarSummary(ContractModel):
    """One war in a list."""

    id: int
    name: str = Field(min_length=1)
    type_id: str = Field(min_length=1)
    attackers: list[int]
    defenders: list[int]
    started_year: int


class WarsPage(ContractModel):
    """`aigod_wars_list` result."""

    wars: list[WarSummary]
    has_more: bool


class WarStartResult(ContractModel):
    """`aigod_war_start` result."""

    war_id: int


class WarEndResult(ContractModel):
    """`aigod_war_end` result."""

    ended: Literal[True]


class AllianceSummary(ContractModel):
    """One alliance."""

    id: int
    name: str = Field(min_length=1)
    kingdom_ids: list[int]


class AlliancesResult(ContractModel):
    """`aigod_alliances_list` result."""

    alliances: list[AllianceSummary]


class AllianceCreateResult(ContractModel):
    """`aigod_alliance_create` result."""

    alliance_id: int


class AllianceJoinResult(ContractModel):
    """`aigod_alliance_join` result."""

    kingdom_ids: list[int]


class AllianceDissolveResult(ContractModel):
    """`aigod_alliance_dissolve` result."""

    dissolved: Literal[True]


class RebelResult(ContractModel):
    """`aigod_city_rebel` result. `new_kingdom_id` is null when no kingdom formed."""

    plot_id: int
    new_kingdom_id: int | None = None


class PlotTypeInfo(ContractModel):
    """One plot type."""

    id: str = Field(min_length=1)
    group: str = Field(min_length=1)


class PlotTypesResult(ContractModel):
    """`aigod_plot_types_list` result."""

    plot_types: list[PlotTypeInfo]


class PlotSummary(ContractModel):
    """One plot in a list.

    `author_actor_id` is null when the game has no founder id for the plot,
    and `state` is `unknown` for a state this build does not name.
    """

    id: int
    type_id: str = Field(min_length=1)
    author_actor_id: int | None = None
    state: str = Field(min_length=1)
    progress: float


class PlotsPage(ContractModel):
    """`aigod_plots_list` result."""

    plots: list[PlotSummary]
    has_more: bool


class PlotStartResult(ContractModel):
    """`aigod_plot_start` result."""

    plot_id: int


class PlotCancelResult(ContractModel):
    """`aigod_plot_cancel` result."""

    cancelled: Literal[True]


class MetaSummary(ContractModel):
    """Short meta-object record. Also the result of kingdom and city renames."""

    type: MetaType
    id: int
    name: str = Field(min_length=1)
    population: int = Field(ge=0)
    created_year: int
    color_hex: ColorHex | None = None


class MetaDetail(MetaSummary):
    """`aigod_meta_get` result: a summary plus traits and an open `extra` object."""

    traits: list[str]
    extra: dict[str, Any]


class MetaPage(ContractModel):
    """`aigod_meta_list` result."""

    items: list[MetaSummary]
    has_more: bool


class FamilyNode(ContractModel):
    """One person in a family tree."""

    actor_id: int
    name: str = Field(min_length=1)
    alive: bool
    is_king: bool
    kingdom_id: int | None = None


class FamilyEdge(ContractModel):
    """Parent to child link."""

    parent_id: int
    child_id: int


class FamilyTree(ContractModel):
    """`aigod_family_tree` result."""

    nodes: list[FamilyNode]
    edges: list[FamilyEdge]


class BookSummary(ContractModel):
    """One book in a list. Book text lives in the hub, not here."""

    id: int
    name: str = Field(min_length=1)
    type_id: str = Field(min_length=1)
    author_name: str = Field(min_length=1)
    language_name: str | None = None
    religion_name: str | None = None
    times_read: int = Field(ge=0)


class BooksPage(ContractModel):
    """`aigod_books_list` result."""

    books: list[BookSummary]
    has_more: bool


class BookNameResult(ContractModel):
    """`aigod_book_create` and `aigod_book_set` result."""

    book_id: int
    name: str = Field(min_length=1)


class CameraState(ContractModel):
    """`aigod_camera_get` result."""

    x: float = Field(allow_inf_nan=False)
    y: float = Field(allow_inf_nan=False)
    zoom: float = Field(gt=0, allow_inf_nan=False)
    follow_actor_id: int | None = None
    moving: bool


class CameraMoveResult(ContractModel):
    """`aigod_camera_move` result."""

    started: Literal[True]
    eta_s: float = Field(ge=0, allow_inf_nan=False)


class CameraFollowResult(ContractModel):
    """`aigod_camera_follow` result."""

    following: Literal[True]


class CameraStopResult(ContractModel):
    """`aigod_camera_stop` result."""

    stopped: Literal[True]


class CameraShakeResult(ContractModel):
    """`aigod_camera_shake` result."""

    started: Literal[True]


class CameraFitResult(ContractModel):
    """`aigod_camera_fit_world` result."""

    started: Literal[True]


class UiState(ContractModel):
    """`aigod_ui_get` and `aigod_ui_set` result."""

    main_hidden: bool
    layers: dict[str, bool]


class MarkerShowResult(ContractModel):
    """`aigod_marker_show` result."""

    marker_id: int


class MarkerClearResult(ContractModel):
    """`aigod_marker_clear` result."""

    cleared: int = Field(ge=0)


class FaithLabelsSetArgs(ContractModel):
    """Full snapshot of patron and worshipper labels for the native windows."""

    kingdoms: dict[
        Annotated[str, StringConstraints(pattern=r"^[0-9]*[1-9][0-9]*$", strict=True)],
        Annotated[str, StringConstraints(strict=True)],
    ] = Field(
        default={}, max_length=256, strict=True, json_schema_extra={"additionalProperties": False}
    )
    religions: dict[
        Annotated[str, StringConstraints(pattern=r"^[0-9]*[1-9][0-9]*$", strict=True)],
        Annotated[str, StringConstraints(strict=True)],
    ] = Field(
        default={}, max_length=256, strict=True, json_schema_extra={"additionalProperties": False}
    )

    @field_validator("kingdoms", "religions")
    @classmethod
    def _validate_labels(cls, labels: dict[str, str]) -> dict[str, str]:
        result = {}
        for key, value in labels.items():
            digits = key.lstrip("0")
            if len(digits) > 19 or int(digits) > 2**63 - 1:
                raise ValueError("keys must be positive decimal int64 ids")
            # Match .NET String.Trim, including NEL and the Unicode space separators.
            label = value.strip(
                " \t\n\r\v\f\x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004"
                "\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029"
                "\u202f\u205f\u3000"
            )
            if not 1 <= len(label.encode("utf-16-le", errors="surrogatepass")) // 2 <= 96 or any(
                ch in "<>" or ch < "\x20" or "\x7f" <= ch <= "\x9f" for ch in label
            ):
                raise ValueError(
                    f"label for {digits} must have 1..96 UTF-16 code units after trimming "
                    "and contain no control characters or angle brackets"
                )
            result[digits] = label
        return result


class FaithLabelsSetResult(ContractModel):
    """Counts stored by `aigod_faith_labels_set`."""

    kingdoms: int = Field(ge=0, le=256, strict=True)
    religions: int = Field(ge=0, le=256, strict=True)


class MapGrid(ContractModel):
    """`aigod_map_grid` result. One character per cell, majority value wins."""

    width: int = Field(ge=1)
    height: int = Field(ge=1)
    cell: int = Field(ge=2, le=32)
    rows: list[str]
    legend: dict[str, str]

    @model_validator(mode="after")
    def legend_keys_are_single_characters(self) -> MapGrid:
        if len(self.legend) > 62:
            raise ValueError("legend has at most 62 entries")
        for key in self.legend:
            if len(key) != 1:
                raise ValueError("legend keys are one character")
        return self
