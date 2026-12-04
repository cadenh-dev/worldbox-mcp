"""Studio documents. CONTRACTS.md section 5."""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Any

from pydantic import Field, field_validator, model_validator

from aigod.contracts.common import (
    ColorHex,
    ContractModel,
    Emotion,
    GodId,
    WallTime,
    parse_episode_id,
)

_SAVE_NAME_RE = re.compile(r"^aigod_(?P<episode>.+)_(?P<index>\d{4})$")


class Audience(StrEnum):
    """Who should hear a line."""

    all = "all"
    gods = "gods"


class CueKind(StrEnum):
    """What a timeline cue does."""

    speech = "speech"
    camera = "camera"
    sfx = "sfx"
    music = "music"
    title = "title"
    chapter = "chapter"
    overlay = "overlay"
    marker = "marker"


class SnapshotReason(StrEnum):
    """Why a save was taken."""

    periodic = "periodic"
    pre_destructive = "pre_destructive"
    manual = "manual"
    branch_point = "branch_point"


class Voice(ContractModel):
    """TTS settings stored on a character sheet.

    `speed` is 0.5 to 2.0. `pitch` is -12 to 12 semitones.
    """

    engine: str = Field(min_length=1)
    voice_id: str = Field(min_length=1)
    speed: float = Field(default=1.0, ge=0.5, le=2.0)
    pitch: float = Field(default=0.0, ge=-12, le=12)

    @field_validator("speed", "pitch", mode="before")
    @classmethod
    def numbers_are_not_bools(cls, value: object) -> object:
        if isinstance(value, bool):
            raise ValueError("has the wrong type")
        return value


class CreatedWith(ContractModel):
    """How the portraits were generated."""

    image_backend: str = Field(min_length=1)
    model: str = Field(min_length=1)
    seed: int | None = None


class CharacterSheet(ContractModel):
    """`data/gods/<god_id>/character.json`.

    `portraits` may hold any subset of the four emotions.
    """

    god_id: GodId
    name: str = Field(min_length=1)
    title: str = Field(min_length=1)
    domain: str = Field(min_length=1)
    personality: str = Field(min_length=1)
    appearance_prompt: str = Field(min_length=1)
    color_hex: ColorHex
    voice: Voice
    catchphrases: list[str]
    portraits: dict[Emotion, str]
    created_with: CreatedWith
    version: int = Field(ge=1)


class Focus(ContractModel):
    """Tile the camera should favor while a line plays."""

    x: int
    y: int


class SpeechRequest(ContractModel):
    """Input of the `speak` tool."""

    text: str = Field(min_length=1, max_length=280)
    emotion: Emotion = Emotion.neutral
    focus: Focus | None = None
    target_actor_id: int | None = None
    audience: Audience = Audience.all


class Cue(ContractModel):
    """One line of `cues.jsonl`. Times are seconds since recording start."""

    cue_id: str = Field(min_length=1)
    kind: CueKind
    start_rec: float = Field(ge=0, allow_inf_nan=False)
    end_rec: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    god_id: GodId | None = None
    text: str | None = None
    emotion: Emotion | None = None
    audio_path: str | None = None
    x: int | None = None
    y: int | None = None
    params: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def end_is_not_before_start(self) -> Cue:
        if self.end_rec is not None and self.end_rec < self.start_rec:
            raise ValueError("end_rec is before start_rec")
        return self


class Snapshot(ContractModel):
    """One entry in `snapshots.json`. `save_name` is `aigod_<episode_id>_<nnnn>`."""

    snapshot_id: str = Field(min_length=1)
    save_name: str
    year: int
    wall_time: WallTime
    rec_time: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    reason: SnapshotReason
    trigger_seq: int | None = Field(default=None, ge=1)

    @field_validator("save_name")
    @classmethod
    def save_name_embeds_episode_id(cls, value: str) -> str:
        match = _SAVE_NAME_RE.fullmatch(value)
        if match is None:
            raise ValueError("save_name must be aigod_<episode_id>_<nnnn>")
        parse_episode_id(match.group("episode"))
        return value


class Highlight(ContractModel):
    """One entry in `exports/highlights.json`."""

    highlight_id: str = Field(min_length=1)
    score: float
    title: str = Field(min_length=1)
    start_year: int
    end_year: int
    start_rec: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    end_rec: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    x: int | None = None
    y: int | None = None
    event_seqs: list[int]
    gods: list[GodId]

    @model_validator(mode="after")
    def end_is_not_before_start(self) -> Highlight:
        if self.end_year < self.start_year:
            raise ValueError("end_year is before start_year")
        if (
            self.start_rec is not None
            and self.end_rec is not None
            and self.end_rec < self.start_rec
        ):
            raise ValueError("end_rec is before start_rec")
        return self
