"""Shaping helpers shared by tool modules: page, truncate, round, drop nulls.

Tool results go to a model, so they are compact: colors and other noise are
left out by the tool itself, while these helpers do the mechanical work —
`None` keys are dropped (CONTRACTS.md section 1 lets a reader take a missing
key or a null, and the missing key is the shorter form), floats are rounded to
one decimal, and every list is either a page of `limit` rows with `has_more` or
a truncation that reports how many rows were left out.

Everything here is pure over plain `dict`/`list` data, so the helpers are
tested on their own (`hub/tests/tools/test_shaping.py`).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

# One decimal is enough for tile coordinates, zoom levels and durations.
DEFAULT_DIGITS = 1


def drop_nulls(value: Any) -> Any:
    """Recursively remove `None` values from dicts.

    A list keeps its items, including `None` ones: dropping an item would shift
    every row after it, so a null inside a list is the caller's data, not
    padding.
    """
    if isinstance(value, dict):
        return {key: drop_nulls(item) for key, item in value.items() if item is not None}
    if isinstance(value, list):
        return [drop_nulls(item) for item in value]
    return value


def round_floats(value: Any, digits: int = DEFAULT_DIGITS) -> Any:
    """Recursively round floats to `digits` decimals.

    A float that rounds to a whole number becomes an int, so `2.0` is sent as
    `2`. `bool` is an `int` subclass and is left alone; ints are untouched.
    """
    if isinstance(value, dict):
        return {key: round_floats(item, digits) for key, item in value.items()}
    if isinstance(value, list):
        return [round_floats(item, digits) for item in value]
    if isinstance(value, float):
        rounded = round(value, digits)
        return int(rounded) if rounded.is_integer() else rounded
    return value


def compact(value: Any, digits: int = DEFAULT_DIGITS) -> Any:
    """`round_floats` and `drop_nulls` in one call, the usual output shape."""
    return drop_nulls(round_floats(value, digits))


def page[T](items: Sequence[T], limit: int, offset: int = 0) -> tuple[list[T], bool]:
    """The `offset`..`offset + limit` window of `items`, and whether more follow.

    `limit` and `offset` are validated by the tool's argument model
    (`PageParams`: 1..500 and >= 0), so a negative value here can only come
    from a programming mistake; the window is then empty instead of reversed.
    """
    start = max(offset, 0)
    window = list(items[start : start + max(limit, 0)])
    return window, start + len(window) < len(items)


def truncate[T](items: Sequence[T], limit: int) -> tuple[list[T], int]:
    """Keep the first `limit` items and count the ones left out, for `more`."""
    kept = list(items[: max(limit, 0)])
    return kept, len(items) - len(kept)
