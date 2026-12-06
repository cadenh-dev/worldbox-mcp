"""x18: parse and store the token usage a local CLI harness reports. No network."""

from __future__ import annotations

import json
import logging
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from aigod.runner.harness_usage import (
    MAX_STDOUT_BYTES,
    HarnessUsageLog,
    HarnessUsageRecord,
    parse_claude_result,
    read_harness_usage,
    summarize,
)

MODEL_A = "claude-haiku-4-5"
MODEL_B = "claude-sonnet-4-5"
RESULT: dict[str, Any] = {
    "type": "result",
    "subtype": "success",
    "is_error": False,
    "result": "MODEL-OUTPUT-MARKER",
    "session_id": "8f3b",
    "num_turns": 3,
    "total_cost_usd": 0.1234,
    "usage": {
        "input_tokens": 10,
        "output_tokens": 20,
        "cache_read_input_tokens": 5,
        "cache_creation_input_tokens": 7,
    },
    "modelUsage": {
        MODEL_A: {
            "inputTokens": 100,
            "outputTokens": 200,
            "cacheReadInputTokens": 30,
            "cacheCreationInputTokens": 40,
            "costUSD": 0.1,
        },
        MODEL_B: {
            "inputTokens": 1000,
            "outputTokens": 2000,
            "cacheReadInputTokens": 300,
            "cacheCreationInputTokens": 400,
            "costUSD": 0.0234,
        },
    },
}


def encoded(value: Any) -> bytes:
    return json.dumps(value).encode("utf-8")


def record(**fields: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "god_id": "ignis",
        "model": "fake-cli:sonnet",
        "wall_time": "2026-12-06T12:00:00Z",
        "outcome": "ok",
        "reported": True,
        "tokens_in": 10,
        "tokens_out": 20,
        "tokens_cache_read": 1,
        "tokens_cache_write": 2,
    }
    values.update(fields)
    return values


def warnings_of(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]


# --- the parser ----------------------------------------------------------------------


def test_result_object_sums_model_usage_and_reads_notional() -> None:
    usage = parse_claude_result(encoded(RESULT))
    assert usage is not None
    assert usage.tokens_in == 1100
    assert usage.tokens_out == 2200
    assert usage.tokens_cache_read == 330
    assert usage.tokens_cache_write == 440
    assert usage.num_turns == 3
    assert usage.notional_usd == Decimal("0.1234")
    assert usage.models[MODEL_A].tokens_in == 100
    assert usage.models[MODEL_A].tokens_cache_write == 40
    assert usage.models[MODEL_A].notional_usd == Decimal("0.1")
    assert usage.models[MODEL_B].tokens_out == 2000


@pytest.mark.parametrize("model_usage", [None, {}])
def test_usage_only_fallback_when_model_usage_is_missing_or_empty(model_usage) -> None:
    result = {"type": "result", "usage": RESULT["usage"], "total_cost_usd": 0.5}
    if model_usage is not None:
        result["modelUsage"] = model_usage
    usage = parse_claude_result(encoded(result))
    assert usage is not None
    assert (usage.tokens_in, usage.tokens_out) == (10, 20)
    assert (usage.tokens_cache_read, usage.tokens_cache_write) == (5, 7)
    assert usage.models == {}
    assert usage.num_turns is None
    assert usage.notional_usd == Decimal("0.5")


def test_array_uses_the_last_result_item() -> None:
    result = {"type": "result", "usage": {"input_tokens": 1}}
    stdout = encoded([{"type": "system"}, RESULT, {"type": "assistant"}, result])
    usage = parse_claude_result(stdout)
    assert usage is not None
    assert usage.tokens_in == 1
    assert usage.tokens_out == 0


def test_result_line_after_other_stdout_lines() -> None:
    stdout = b"starting up\n" + encoded({"type": "system", "subtype": "init"}) + b"\n"
    stdout += encoded(RESULT) + b"\n"
    usage = parse_claude_result(stdout)
    assert usage is not None
    assert usage.tokens_in == 1100


def test_missing_token_keys_count_zero() -> None:
    usage = parse_claude_result(encoded({"type": "result", "usage": {"input_tokens": 4}}))
    assert usage is not None
    assert usage.tokens_in == 4
    assert usage.tokens_out == 0
    assert usage.tokens_cache_read == 0
    assert usage.tokens_cache_write == 0
    assert usage.notional_usd is None


@pytest.mark.parametrize(
    "stdout",
    [b"{not json", b"", b'{"type":"assistant","text":"x"}', b"[]", b'{"usage":{}}'],
)
def test_unparseable_stdout_gives_none(stdout: bytes) -> None:
    assert parse_claude_result(stdout) is None


@pytest.mark.parametrize("value", [True, -1, 1.5, "10", 2**53 + 1])
def test_invalid_token_value_drops_the_whole_result(value: object) -> None:
    assert (
        parse_claude_result(encoded({"type": "result", "usage": {"input_tokens": value}})) is None
    )


def test_invalid_model_usage_token_drops_the_whole_result() -> None:
    result = json.loads(json.dumps(RESULT))
    result["modelUsage"][MODEL_A]["outputTokens"] = 2.5
    assert parse_claude_result(encoded(result)) is None


@pytest.mark.parametrize("total", [float("nan"), -1.0, "expensive", 1_000_001, 1e308])
def test_invalid_notional_is_dropped_but_tokens_still_count(total: object) -> None:
    usage = parse_claude_result(encoded({**RESULT, "total_cost_usd": total}))
    assert usage is not None
    assert usage.notional_usd is None
    assert usage.tokens_in == 1100


def test_is_error_does_not_matter() -> None:
    usage = parse_claude_result(encoded({**RESULT, "is_error": True}))
    assert usage is not None
    assert usage.tokens_in == 1100


def test_inclusive_bounds_and_per_model_price_limit() -> None:
    result = {
        "type": "result",
        "total_cost_usd": 1_000_000,
        "modelUsage": {MODEL_A: {"inputTokens": 2**53, "costUSD": 1_000_001}},
    }
    usage = parse_claude_result(encoded(result))
    assert usage is not None
    assert usage.tokens_in == 2**53
    assert usage.notional_usd == Decimal(1_000_000)
    assert usage.models[MODEL_A].notional_usd is None


def test_negative_zero_cost_is_normalized() -> None:
    usage = parse_claude_result(encoded({**RESULT, "total_cost_usd": -0.0}))
    assert usage is not None
    assert str(usage.notional_usd) == "0"


def test_stdout_over_eight_mib_is_ignored() -> None:
    body = encoded(RESULT)
    assert parse_claude_result(body + b" " * (MAX_STDOUT_BYTES - len(body))) is not None
    assert parse_claude_result(body + b" " * (MAX_STDOUT_BYTES - len(body) + 1)) is None
    assert parse_claude_result(b"x" * (MAX_STDOUT_BYTES + 1)) is None


# --- the log reader and the writer ---------------------------------------------------


def test_reader_skips_an_invalid_middle_line_with_one_warning(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "harness_usage.jsonl"
    path.write_text(
        json.dumps(record()) + "\n{broken\n" + json.dumps(record(god_id="mira")) + "\n",
        encoding="utf-8",
    )
    caplog.set_level(logging.WARNING)
    rows = read_harness_usage(path)
    assert [row.god_id for row in rows] == ["ignis", "mira"]
    assert read_harness_usage(str(path)) == rows
    assert len(warnings_of(caplog)) == 1
    other = path.with_name("other.jsonl")
    other.write_bytes(path.read_bytes())
    assert read_harness_usage(other) == rows
    assert len(warnings_of(caplog)) == 2


def test_reader_ignores_a_torn_final_line(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    path = tmp_path / "harness_usage.jsonl"
    torn = json.dumps(record(god_id="mira"))[:20]
    path.write_text(json.dumps(record()) + "\n" + torn, encoding="utf-8")
    caplog.set_level(logging.WARNING)
    rows = read_harness_usage(path)
    assert [row.god_id for row in rows] == ["ignis"]
    assert warnings_of(caplog) == []


def test_reader_tolerates_a_complete_final_line_without_a_newline(tmp_path: Path) -> None:
    path = tmp_path / "harness_usage.jsonl"
    path.write_text(json.dumps(record()), encoding="utf-8")
    assert [row.god_id for row in read_harness_usage(path)] == ["ignis"]


def test_missing_file_is_empty(tmp_path: Path) -> None:
    assert read_harness_usage(tmp_path / "harness_usage.jsonl") == []


def test_log_appends_one_parsable_line_per_record(tmp_path: Path) -> None:
    path = tmp_path / "harness_usage.jsonl"
    log = HarnessUsageLog(path)
    log.append(HarnessUsageRecord.model_validate(record(notional_usd="0.5")))
    log.append(
        HarnessUsageRecord.model_validate(record(god_id="mira", outcome="timeout", reported=False))
    )
    lines = path.read_text(encoding="utf-8").split("\n")
    assert len(lines) == 3 and lines[-1] == ""
    assert json.loads(lines[0])["notional_usd"] == "0.5", "a decimal string (CONTRACTS 10)"
    assert [row.god_id for row in read_harness_usage(path)] == ["ignis", "mira"]


def test_failed_write_logs_and_does_not_raise(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("x", encoding="utf-8")
    log = HarnessUsageLog(blocker / "harness_usage.jsonl")
    caplog.set_level(logging.WARNING)
    log.append(HarnessUsageRecord.model_validate(record()))
    assert any("Could not save harness usage" in text for text in warnings_of(caplog))


def test_append_repairs_a_torn_tail(tmp_path: Path) -> None:
    path = tmp_path / "harness_usage.jsonl"
    log = HarnessUsageLog(path)
    log.append(HarnessUsageRecord.model_validate(record()))
    with path.open("ab") as stream:
        stream.write(b'{"god_id":"broken')
    log.append(HarnessUsageRecord.model_validate(record(god_id="mira")))
    assert [row.god_id for row in read_harness_usage(path)] == ["ignis", "mira"]


# --- the summary ---------------------------------------------------------------------


def test_summarize_sums_two_gods() -> None:
    rows = [
        HarnessUsageRecord.model_validate(
            record(tokens_cache_read=3, tokens_cache_write=4, notional_usd="0.5")
        ),
        HarnessUsageRecord.model_validate(record(tokens_in=1, tokens_out=2, notional_usd="0.25")),
        HarnessUsageRecord.model_validate(
            record(
                god_id="mira",
                reported=False,
                tokens_in=100,
                tokens_out=0,
                tokens_cache_read=0,
                tokens_cache_write=0,
            )
        ),
    ]
    totals = summarize(rows)
    assert totals["ignis"] == {
        "tokens_in": 11,
        "tokens_out": 22,
        "tokens_cache_read": 4,
        "tokens_cache_write": 6,
        "wakes": 2,
        "wakes_unreported": 0,
        "notional_usd": Decimal("0.75"),
    }
    assert totals["mira"] == {
        "tokens_in": 100,
        "tokens_out": 0,
        "tokens_cache_read": 0,
        "tokens_cache_write": 0,
        "wakes": 1,
        "wakes_unreported": 1,
        "notional_usd": None,
    }
