"""Argument readers shared by the upstream handler modules.

Every reader raises `FakeBridgeError("BAD_ARGS", ...)` the way the upstream
bridge rejects a value that fails JSON-schema validation. Integer arguments
accept JSON integers and integral floats, as CONTRACTS.md section 1 requires.
"""

from __future__ import annotations

from typing import Any

from fakes.fake_bridge import FakeBridgeError
from fakes.fake_world import FakeWorld


def reject_unknown(args: dict[str, Any], allowed: set[str]) -> None:
    """Reject argument names the command does not declare."""
    unknown = sorted(name for name in args if name not in allowed)
    if unknown:
        known = ", ".join(sorted(allowed)) or "(none)"
        raise FakeBridgeError(
            "BAD_ARGS", f"unknown argument(s) {', '.join(unknown)}; accepted: {known}"
        )


def opt_int(
    args: dict[str, Any],
    name: str,
    *,
    default: int | None = None,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int | None:
    """Read an optional integer argument."""
    if name not in args or args[name] is None:
        return default
    value = args[name]
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise FakeBridgeError("BAD_ARGS", f"{name} must be an integer")
    if isinstance(value, float):
        if not value.is_integer():
            raise FakeBridgeError("BAD_ARGS", f"{name} must be an integer")
        value = int(value)
    if minimum is not None and value < minimum:
        raise FakeBridgeError("BAD_ARGS", f"{name} must be >= {minimum}")
    if maximum is not None and value > maximum:
        raise FakeBridgeError("BAD_ARGS", f"{name} must be <= {maximum}")
    return int(value)


def req_int(
    args: dict[str, Any],
    name: str,
    *,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int:
    """Read a required integer argument."""
    if name not in args or args[name] is None:
        raise FakeBridgeError("BAD_ARGS", f"{name} is required")
    value = opt_int(args, name, minimum=minimum, maximum=maximum)
    assert value is not None
    return value


def require_cell(world: FakeWorld, x: int, y: int) -> None:
    """Reject a tile outside the map."""
    if not 0 <= x < world.width or not 0 <= y < world.height:
        raise FakeBridgeError(
            "OUT_OF_BOUNDS", f"({x}, {y}) is outside the {world.width}x{world.height} map"
        )


def opt_float(
    args: dict[str, Any],
    name: str,
    *,
    default: float | None = None,
    minimum: float | None = None,
    maximum: float | None = None,
) -> float | None:
    """Read an optional number argument."""
    if name not in args or args[name] is None:
        return default
    value = args[name]
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise FakeBridgeError("BAD_ARGS", f"{name} must be a number")
    number = float(value)
    if minimum is not None and number < minimum:
        raise FakeBridgeError("BAD_ARGS", f"{name} must be >= {minimum}")
    if maximum is not None and number > maximum:
        raise FakeBridgeError("BAD_ARGS", f"{name} must be <= {maximum}")
    return number


def opt_bool(args: dict[str, Any], name: str, *, default: bool = False) -> bool:
    """Read an optional boolean argument."""
    if name not in args or args[name] is None:
        return default
    value = args[name]
    if not isinstance(value, bool):
        raise FakeBridgeError("BAD_ARGS", f"{name} must be a boolean")
    return value


def opt_str(
    args: dict[str, Any],
    name: str,
    *,
    default: str | None = None,
    max_len: int | None = None,
) -> str | None:
    """Read an optional non-empty string argument."""
    if name not in args or args[name] is None:
        return default
    value = args[name]
    if not isinstance(value, str) or value == "":
        raise FakeBridgeError("BAD_ARGS", f"{name} must be a non-empty string")
    if max_len is not None and len(value) > max_len:
        raise FakeBridgeError("BAD_ARGS", f"{name} must be at most {max_len} characters")
    return value
