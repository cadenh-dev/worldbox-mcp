"""Argument models for audience poll tools."""

from __future__ import annotations

from typing import Any

from pydantic import Field, field_validator

from aigod.contracts.common import ContractModel

MIN_POLL_OPTIONS = 2
MAX_POLL_OPTIONS = 4
MIN_POLL_DURATION_S = 20
MAX_POLL_DURATION_S = 120
DEFAULT_POLL_DURATION_S = 60
MAX_QUESTION_LEN = 120
MAX_OPTION_LABEL_LEN = 40
MAX_TOOL_NAME_LEN = 64


class PollOptionInput(ContractModel):
    """One option proposed when opening a viewer poll."""

    label: str = Field(
        min_length=1,
        max_length=MAX_OPTION_LABEL_LEN,
        description="Short label displayed on the poll card (1-40 chars).",
    )
    tool: str = Field(
        min_length=1,
        max_length=MAX_TOOL_NAME_LEN,
        description="Acting tool name to run as the audience if this option wins.",
    )
    args: dict[str, Any] = Field(
        default_factory=dict,
        description="Tool arguments for the winning call.",
    )

    @field_validator("label", "tool")
    @classmethod
    def _strip_non_empty(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("must not be empty")
        return cleaned


class PollOpenArgs(ContractModel):
    """Arguments for `poll_open`."""

    question: str = Field(
        min_length=1,
        max_length=MAX_QUESTION_LEN,
        description="Poll prompt shown to viewers (1-120 chars).",
    )
    options: list[PollOptionInput] = Field(
        min_length=MIN_POLL_OPTIONS,
        max_length=MAX_POLL_OPTIONS,
        description="Two to four candidate acting tool calls.",
    )
    duration_s: int = Field(
        default=DEFAULT_POLL_DURATION_S,
        ge=MIN_POLL_DURATION_S,
        le=MAX_POLL_DURATION_S,
        description="How long voting stays open, in seconds (20-120).",
    )

    @field_validator("duration_s", mode="before")
    @classmethod
    def _reject_bool_duration(cls, value: object) -> object:
        if isinstance(value, bool):
            raise ValueError("duration_s must be an integer, not a boolean")
        return value

    @field_validator("question")
    @classmethod
    def _strip_question(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("question must not be empty")
        return cleaned


class PollCloseArgs(ContractModel):
    """Arguments for `poll_close`."""


class PollStatusArgs(ContractModel):
    """Arguments for `poll_status`."""
