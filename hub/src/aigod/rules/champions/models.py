"""Tool arguments and the stored champion record for E3 r06. CONTRACTS.md sections 8.2, 3.2, 9.3.

The rules state key `champions` holds per-god records and a history list:

    {"gods": {"ignis": {"actor_id": 3, "name": "Aden, the Bold", "title": "the Bold",
                        "named_year": 12, "state": "alive", "fell_year": null}},
     "history": [{"god_id": "nix", "actor_id": 7, "name": "...", "title": "...",
                  "named_year": 4, "fell_year": 20}]}
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Any, Literal

from pydantic import Field, field_validator, model_validator

from aigod.contracts.common import ContractModel

RULE_KEY = "champions"

TITLE_MAX_LENGTH = 24
MAX_TRAITS = 3
# `aigod_actor_set` takes 1..40 characters after trimming (CONTRACTS.md 2.3).
ACTOR_NAME_MAX_LENGTH = 40
# A god may name a new champion this many years after the last one fell.
FALL_COOLDOWN_YEARS = 10
MARKER_DURATION_S = 8.0
DEFAULT_COLOR_HEX = "#FFD700"
# A `go_to` order is done once the champion is this many tiles away (Chebyshev).
CLOSE_TILES = 2

# `champion_fell` is a hub event type in CONTRACTS.md 3.2. The `HubEventType`
# enum has no member for it yet, and `aigod.contracts` is outside this package's
# write scope, so the manager publishes the name directly.
CHAMPION_FELL_EVENT = "champion_fell"
DEATH_EVENTS = frozenset({"favorite_dead", "favorite_killed"})

# Positive actor traits a champion may be given. The manager intersects this
# with `aigod_traits_list(kind="actor")` once per episode, so an id this game
# build does not have is dropped and reported instead of failing the call.
CHAMPION_TRAITS: frozenset[str] = frozenset(
    {
        "agile",
        "ambidextrous",
        "attractive",
        "dexterous",
        "dodge",
        "eagle_eyed",
        "fast",
        "fertile",
        "fireproof",
        "genius",
        "hard_skin",
        "immortal",
        "nimble",
        "quick",
        "regeneration",
        "smart",
        "strong",
        "strong_minded",
        "tough",
        "venomous",
        "weightless",
        "wise",
    }
)


class ChampionState(StrEnum):
    """Life state of a champion. `none` is output only: the god has no champion."""

    alive = "alive"
    fallen = "fallen"


class NameChampionArgs(ContractModel):
    """`name_champion` arguments."""

    actor_id: int = Field(ge=0, description="The living unit to make your champion.")
    title: str = Field(
        min_length=1,
        max_length=TITLE_MAX_LENGTH,
        description=(
            f"The champion's title, 1-{TITLE_MAX_LENGTH} characters after trimming. "
            'The unit is renamed "<its name>, <title>".'
        ),
    )
    traits: list[str] = Field(
        default_factory=list,
        max_length=MAX_TRAITS,
        description=(
            f"At most {MAX_TRAITS} positive traits to add, from `catalog` kind traits "
            "(for example strong, fast, genius). Ids this game does not have are reported."
        ),
    )

    @field_validator("title", mode="before")
    @classmethod
    def clean_title(cls, value: Any) -> Any:
        """Trim the title; the length limits apply to the trimmed text."""
        if not isinstance(value, str):
            return value
        title = value.strip()
        if any(unicodedata.category(char) == "Cc" for char in title):
            raise ValueError("title must not contain control characters")
        return title

    @field_validator("traits")
    @classmethod
    def clean_traits(cls, values: list[str]) -> list[str]:
        """Trim each trait id, drop repeats, and keep only whitelisted ids."""
        cleaned: list[str] = []
        for value in values:
            trait_id = value.strip()
            if not trait_id:
                raise ValueError("trait ids must not be empty")
            if trait_id not in CHAMPION_TRAITS:
                raise ValueError(f"unknown champion trait: {trait_id}")
            if trait_id not in cleaned:
                cleaned.append(trait_id)
        return cleaned


class CommandChampionArgs(ContractModel):
    """`command_champion` arguments. The action decides which arguments apply."""

    action: Literal["go_to", "attack", "stop"] = Field(
        description="go_to: walk to x, y. attack: fight target_actor_id. stop: stand down."
    )
    x: int | None = Field(default=None, description="go_to: target tile x.")
    y: int | None = Field(default=None, description="go_to: target tile y.")
    target_actor_id: int | None = Field(
        default=None, ge=0, description="attack: the unit to fight."
    )

    @model_validator(mode="after")
    def args_match_action(self) -> CommandChampionArgs:
        """Reject arguments that belong to another action, as `aigod_actor_order` does."""
        if self.action == "go_to":
            if self.x is None or self.y is None:
                raise ValueError("go_to needs x and y")
            if self.target_actor_id is not None:
                raise ValueError("target_actor_id does not apply to go_to")
        elif self.action == "attack":
            if self.target_actor_id is None:
                raise ValueError("attack needs target_actor_id")
            if self.x is not None or self.y is not None:
                raise ValueError("x and y do not apply to attack")
        elif self.x is not None or self.y is not None or self.target_actor_id is not None:
            raise ValueError("stop takes no other arguments")
        return self


class ChampionsArgs(ContractModel):
    """`champions` arguments: none."""


def renames_at(fell_year: int | None) -> int | None:
    """The first year a fallen god may name a champion again, or None.

    None means never known: the champion has not fallen, or it fell in an unknown
    year (0), so the cooldown can never be shown to be over.
    """
    if fell_year is None or fell_year <= 0:
        return None
    return fell_year + FALL_COOLDOWN_YEARS


@dataclass
class ChampionRecord:
    """One god's champion, as stored in the rules state."""

    god_id: str
    actor_id: int
    name: str
    title: str
    named_year: int
    state: ChampionState = ChampionState.alive
    fell_year: int | None = None

    def fallen(self, year: int) -> ChampionRecord:
        """A copy of this record marked as fallen in `year`."""
        return replace(self, state=ChampionState.fallen, fell_year=year)

    def view(self) -> dict[str, Any]:
        """The output shape of `champions`."""
        return {
            "god_id": self.god_id,
            "state": self.state.value,
            "actor_id": self.actor_id,
            "name": self.name,
            "title": self.title,
            "named_year": self.named_year,
            "fell_year": self.fell_year,
            "renames_at": (
                renames_at(self.fell_year) if self.state == ChampionState.fallen else None
            ),
        }

    def dump(self) -> dict[str, Any]:
        """The stored shape. `renames_at` is derived, so it is not stored."""
        return {
            "actor_id": self.actor_id,
            "name": self.name,
            "title": self.title,
            "named_year": self.named_year,
            "state": self.state.value,
            "fell_year": self.fell_year,
        }

    @classmethod
    def load(cls, god_id: str, row: object) -> ChampionRecord:
        """Read one stored record. Raises ValueError for a row this code cannot use."""
        if not isinstance(row, dict):
            raise ValueError("champion record is not an object")
        actor_id = row["actor_id"]
        named_year = row["named_year"]
        name = row["name"]
        title = row["title"]
        if not _is_int(actor_id) or actor_id < 0:
            raise ValueError("actor_id is not an actor id")
        if not _is_int(named_year):
            raise ValueError("named_year is not a year")
        if not isinstance(name, str) or not isinstance(title, str):
            raise ValueError("name and title must be strings")
        fell_year = row.get("fell_year")
        if fell_year is not None and not _is_int(fell_year):
            raise ValueError("fell_year is not a year")
        state = row.get("state")
        if state not in (ChampionState.alive.value, ChampionState.fallen.value):
            raise ValueError("state is not alive or fallen")
        return cls(
            god_id=god_id,
            actor_id=int(actor_id),
            name=name,
            title=title,
            named_year=int(named_year),
            state=ChampionState(state),
            fell_year=None if fell_year is None else int(fell_year),
        )


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)
