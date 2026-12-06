"""Token usage a local CLI harness reports (x18, CONTRACTS section 10).

A `cli_mcp` wake runs a local CLI. With `--output-format json` (for example
`claude -p`) the CLI prints one result object that carries `usage`, `modelUsage`,
`num_turns` and `total_cost_usd`. The hub records those tokens in
`harness_usage.jsonl` so the dashboard can show a subscription god's usage.

The harness's own price estimate (`total_cost_usd`) is notional: it is never
billed, never added to `usd` and never counted toward a budget or cap.

Never log a harness's stdout or stderr (it may hold model output).
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from threading import Lock
from typing import Any, Literal

from pydantic import Field, ValidationError

from aigod.contracts.common import ContractModel, GodId, WallTime

logger = logging.getLogger(__name__)

MAX_STDOUT_BYTES = 8 * 1024 * 1024
_WARNED_LINES: set[tuple[Path, int]] = set()
_WARNING_LOCK = Lock()
# `usage` keys (a CLI turn) and `modelUsage` keys (a per-model breakdown).
_USAGE_FIELDS = {
    "input_tokens": "tokens_in",
    "output_tokens": "tokens_out",
    "cache_read_input_tokens": "tokens_cache_read",
    "cache_creation_input_tokens": "tokens_cache_write",
}
_MODEL_USAGE_FIELDS = {
    "inputTokens": "tokens_in",
    "outputTokens": "tokens_out",
    "cacheReadInputTokens": "tokens_cache_read",
    "cacheCreationInputTokens": "tokens_cache_write",
}
_TOKEN_NAMES = ("tokens_in", "tokens_out", "tokens_cache_read", "tokens_cache_write")


class HarnessModelUsage(ContractModel):
    """Token usage of one provider model inside a harness result (CONTRACTS section 10)."""

    tokens_in: int = Field(default=0, ge=0)
    tokens_out: int = Field(default=0, ge=0)
    tokens_cache_read: int = Field(default=0, ge=0)
    tokens_cache_write: int = Field(default=0, ge=0)
    notional_usd: Decimal | None = Field(default=None, ge=0)


@dataclass(frozen=True)
class HarnessUsage:
    """Totals parsed from one harness result. Tokens only; nothing here is billed."""

    tokens_in: int
    tokens_out: int
    tokens_cache_read: int
    tokens_cache_write: int
    num_turns: int | None = None
    notional_usd: Decimal | None = None
    models: dict[str, HarnessModelUsage] = field(default_factory=dict)


class HarnessUsageRecord(ContractModel):
    """One line of `harness_usage.jsonl` (CONTRACTS section 10)."""

    god_id: GodId
    model: str = Field(min_length=1)
    wall_time: WallTime
    outcome: Literal["ok", "stopped", "timeout", "error"]
    reported: bool
    tokens_in: int = Field(default=0, ge=0)
    tokens_out: int = Field(default=0, ge=0)
    tokens_cache_read: int = Field(default=0, ge=0)
    tokens_cache_write: int = Field(default=0, ge=0)
    num_turns: int | None = Field(default=None, ge=0)
    notional_usd: Decimal | None = Field(default=None, ge=0)
    models: dict[str, HarnessModelUsage] | None = None


def _token(value: object) -> int | None:
    """A token count: an integer between zero and 2**53, inclusive."""
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 2**53:
        return None
    return value


def _money(value: object) -> Decimal | None:
    """A price estimate between zero and one million USD, inclusive."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    if not amount.is_finite() or not 0 <= amount <= 1_000_000:
        return None
    return amount or Decimal(0)


def _counts(payload: Mapping[str, Any], fields: Mapping[str, str]) -> dict[str, int] | None:
    """Read four token counts. A missing key is 0; an invalid value fails the result."""
    counts: dict[str, int] = {}
    for key, name in fields.items():
        if key not in payload:
            counts[name] = 0
            continue
        value = _token(payload[key])
        if value is None:
            return None
        counts[name] = value
    return counts


def _totals(
    model_usage: Any, usage: Any
) -> tuple[dict[str, int], dict[str, HarnessModelUsage]] | None:
    """Sum the per-model breakdown when it is a non-empty object, else the turn usage."""
    models: dict[str, HarnessModelUsage] = {}
    if isinstance(model_usage, dict) and model_usage:
        totals = dict.fromkeys(_TOKEN_NAMES, 0)
        for name, entry in model_usage.items():
            if not isinstance(entry, dict):
                return None
            counts = _counts(entry, _MODEL_USAGE_FIELDS)
            if counts is None:
                return None
            models[str(name)] = HarnessModelUsage(
                **counts, notional_usd=_money(entry.get("costUSD"))
            )
            for key, value in counts.items():
                totals[key] += value
        return totals, models
    if usage is None:
        usage = {}
    if not isinstance(usage, dict):
        return None
    counts = _counts(usage, _USAGE_FIELDS)
    if counts is None:
        return None
    return counts, models


def _as_result(value: Any) -> Mapping[str, Any] | None:
    if isinstance(value, dict) and value.get("type") == "result":
        return value
    return None


def _from_json(text: str) -> Mapping[str, Any] | None:
    try:
        parsed = json.loads(text)
    except (ValueError, RecursionError):
        return None
    if isinstance(parsed, list):
        for item in reversed(parsed):
            found = _as_result(item)
            if found is not None:
                return found
        return None
    return _as_result(parsed)


def result_object(stdout: bytes) -> Mapping[str, Any] | None:
    """The harness result object in `stdout`, or None.

    Accepts one JSON object, a JSON array (its last `type: result` item), or the last
    line of stdout (split on `b"\\n"`, never `splitlines`) that is such an object.
    """
    found = _from_json(stdout.decode("utf-8", errors="replace"))
    if found is not None:
        return found
    for raw_line in reversed(stdout.split(b"\n")):
        if not raw_line.strip():
            continue
        found = _from_json(raw_line.decode("utf-8", errors="replace"))
        if found is not None:
            return found
    return None


def parse_claude_result(stdout: bytes) -> HarnessUsage | None:
    """Parse the usage of a `claude -p --output-format json` result. Pure function."""
    if not stdout or len(stdout) > MAX_STDOUT_BYTES:
        return None
    obj = result_object(stdout)
    if obj is None:
        return None
    parsed = _totals(obj.get("modelUsage"), obj.get("usage"))
    if parsed is None:
        return None
    counts, models = parsed
    return HarnessUsage(
        tokens_in=counts["tokens_in"],
        tokens_out=counts["tokens_out"],
        tokens_cache_read=counts["tokens_cache_read"],
        tokens_cache_write=counts["tokens_cache_write"],
        num_turns=_token(obj.get("num_turns")),
        notional_usd=_money(obj.get("total_cost_usd")),
        models=models,
    )


def _warn_invalid_line(path: Path, number: int) -> None:
    key = (path, number)
    with _WARNING_LOCK:
        if key in _WARNED_LINES:
            return
        _WARNED_LINES.add(key)
    logger.warning("Skipping invalid line %d in the harness usage log", number)


def read_harness_usage(path: str | Path) -> list[HarnessUsageRecord]:
    """Read `harness_usage.jsonl`. A missing file is empty.

    Lines are split on `"\\n"`. An invalid middle line is skipped with one warning;
    a torn final line (no trailing newline) is ignored.
    """
    try:
        source = Path(os.path.abspath(path))
        data = source.read_bytes()
    except FileNotFoundError:
        return []
    except OSError:
        logger.warning("Could not read the harness usage log")
        return []
    text = data.decode("utf-8", errors="replace")
    lines = text.split("\n")
    complete = text.endswith("\n")
    records: list[HarnessUsageRecord] = []
    count = len(lines) - (1 if complete else 0)
    for index in range(count):
        line = lines[index]
        if not line.strip():
            continue
        try:
            records.append(HarnessUsageRecord.model_validate_json(line))
        except ValidationError:
            if index == len(lines) - 1 and not complete:
                continue
            _warn_invalid_line(source, index + 1)
    return records


def summarize(records: Iterable[HarnessUsageRecord]) -> dict[str, dict[str, Any]]:
    """Per-god tokens, cache, wakes, unreported wakes and notional sum."""
    totals: dict[str, dict[str, Any]] = {}
    for record in records:
        entry = totals.setdefault(
            record.god_id,
            {
                "tokens_in": 0,
                "tokens_out": 0,
                "tokens_cache_read": 0,
                "tokens_cache_write": 0,
                "wakes": 0,
                "wakes_unreported": 0,
                "notional_usd": None,
            },
        )
        for name in _TOKEN_NAMES:
            entry[name] += getattr(record, name)
        entry["wakes"] += 1
        if not record.reported:
            entry["wakes_unreported"] += 1
        if record.notional_usd is not None:
            entry["notional_usd"] = (entry["notional_usd"] or Decimal(0)) + record.notional_usd
    return totals


class HarnessUsageLog:
    """Append rows to `harness_usage.jsonl`. A failed write never reaches the loop."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def append(self, record: HarnessUsageRecord) -> None:
        line = (record.model_dump_json() + "\n").encode("utf-8")
        try:
            with self.path.open("a+b") as stream:
                if stream.seek(0, os.SEEK_END):
                    stream.seek(-1, os.SEEK_END)
                    if stream.read(1) != b"\n":
                        line = b"\n" + line
                stream.write(line)
                stream.flush()
        except OSError:
            logger.warning("Could not save harness usage for %s", record.god_id)
