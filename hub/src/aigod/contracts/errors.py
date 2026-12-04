"""Hub error codes from CONTRACTS.md section 8.3."""

from __future__ import annotations

from enum import StrEnum
from typing import Any


class HubErrorCode(StrEnum):
    """`HubError.code`. Bridge codes travel separately in `detail.bridge_code`."""

    UNAUTHORIZED = "UNAUTHORIZED"
    FORBIDDEN_ROLE = "FORBIDDEN_ROLE"
    NOT_YOUR_TURN = "NOT_YOUR_TURN"
    INSUFFICIENT_MANA = "INSUFFICIENT_MANA"
    COOLDOWN = "COOLDOWN"
    BAD_ARGS = "BAD_ARGS"
    NOT_FOUND = "NOT_FOUND"
    BRIDGE_UNAVAILABLE = "BRIDGE_UNAVAILABLE"
    GAME_REJECTED = "GAME_REJECTED"
    BUDGET_EXCEEDED = "BUDGET_EXCEEDED"
    RATE_LIMITED = "RATE_LIMITED"
    INTERNAL = "INTERNAL"


class HubError(Exception):
    """Raised by hub code. `detail` is always a dict."""

    def __init__(
        self,
        code: HubErrorCode | str,
        message: str,
        detail: dict[str, Any] | None = None,
    ) -> None:
        if not isinstance(message, str) or message == "":
            raise ValueError("message must be a non-empty string")
        try:
            self.code = code if isinstance(code, HubErrorCode) else HubErrorCode(code)
        except ValueError as exc:
            raise ValueError(f"unknown hub error code: {code}") from exc
        if detail is None:
            self.detail = {}
        elif isinstance(detail, dict):
            self.detail = detail
        else:
            raise TypeError("detail must be a dict")
        self.message = message
        super().__init__(self.code, self.message, self.detail)

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"
