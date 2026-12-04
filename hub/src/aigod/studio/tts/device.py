"""Cross-platform compute device selection for local TTS engines."""

from __future__ import annotations

from typing import Literal

from aigod.contracts.errors import HubError, HubErrorCode

DeviceChoice = Literal["auto", "cpu", "cuda"]
ResolvedDevice = Literal["cpu", "cuda"]

_VALID_DEVICES: frozenset[str] = frozenset({"auto", "cpu", "cuda"})


def validate_device(requested: str) -> DeviceChoice:
    """Validate and normalize a configured device string (`auto`, `cpu`, or `cuda`)."""
    if not isinstance(requested, str):
        raise HubError(
            HubErrorCode.BAD_ARGS,
            "tts device must be a string ('auto', 'cpu', or 'cuda')",
        )
    normalized = requested.strip().lower()
    if normalized not in _VALID_DEVICES:
        raise HubError(
            HubErrorCode.BAD_ARGS,
            f"invalid tts device {requested!r}; expected 'auto', 'cpu', or 'cuda'",
        )
    return normalized  # type: ignore[return-value]


def resolve_device(requested: str, cuda_available: bool) -> ResolvedDevice:
    """Resolve `requested` (`auto` | `cpu` | `cuda`) to `cpu` or `cuda`."""
    choice = validate_device(requested)
    if choice == "cpu":
        return "cpu"
    if choice == "auto":
        return "cuda" if cuda_available else "cpu"
    if not cuda_available:
        raise HubError(
            HubErrorCode.BAD_ARGS,
            "tts device 'cuda' requested, but no CUDA GPU/runtime is available",
        )
    return "cuda"
