"""Budget reservations across gods, failed requests, and hub restarts."""

import asyncio
import json
from decimal import Decimal
from functools import partial

import pytest

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.ports import LlmResponse
from aigod.runner import budget as budget_module
from aigod.runner.budget import AccountingError, Budget
from aigod.runner.llm import LlmRequestError, ModelPrice

MODEL = "test:model"
PRICES = {
    MODEL: ModelPrice(input_usd_per_million=1000, output_usd_per_million=1000, max_input_tokens=20)
}


def budget(path):
    return Budget(0.1, {"first": 1, "second": 1}, PRICES, path)


async def test_calls_overlap_and_episode_budget_clamps_in_flight_output(tmp_path):
    tracker = budget(tmp_path / "runner_usage.jsonl")
    first_started = asyncio.Event()
    second_started = asyncio.Event()
    requested = {}

    async def chat(god_id, max_tokens):
        requested[god_id] = max_tokens
        if god_id == "first":
            first_started.set()
            await second_started.wait()
        else:
            second_started.set()
        return LlmResponse(content=None, model=MODEL, tokens_in=20, tokens_out=max_tokens)

    async def request(god_id, output_limit):
        return await tracker.request(god_id, MODEL, output_limit, partial(chat, god_id))

    async def second():
        await first_started.wait()
        return await request("second", 100)

    async with asyncio.timeout(3):
        first_reply, second_reply = await asyncio.gather(request("first", 40), second())
    assert requested == {"first": 40, "second": 20}
    assert (first_reply.usd, second_reply.usd) == (0.06, 0.04)
    assert tracker.exhausted("second") == "episode"


async def test_full_pending_reservation_temporarily_refuses_another_god(tmp_path):
    tracker = budget(tmp_path / "runner_usage.jsonl")
    first_started = asyncio.Event()
    release = asyncio.Event()

    async def chat(max_tokens):
        first_started.set()
        await release.wait()
        return LlmResponse(content=None, model=MODEL, tokens_in=5, tokens_out=5)

    first = asyncio.create_task(tracker.request("first", MODEL, 100, chat))
    try:
        await first_started.wait()
        async with asyncio.timeout(3):
            with pytest.raises(HubError) as caught:
                await tracker.request("second", MODEL, 100, chat)
        assert caught.value.code == HubErrorCode.RATE_LIMITED
        assert tracker.exhausted("second") is None
    finally:
        release.set()
        await first
    response = await tracker.request("second", MODEL, 100, chat)
    assert response.usd == 0.01


async def test_failed_settlement_blocks_later_appends(tmp_path, monkeypatch):
    tracker = budget(tmp_path / "runner_usage.jsonl")
    ready = {god: asyncio.Event() for god in ("first", "second")}
    release = {god: asyncio.Event() for god in ready}

    async def chat(god, _max_tokens):
        ready[god].set()
        await release[god].wait()
        return LlmResponse(content=None, model=MODEL, tokens_in=5, tokens_out=5)

    async def request(god):
        with pytest.raises(AccountingError):
            await tracker.request(god, MODEL, 20, partial(chat, god))

    def failed_sync(_fd):
        raise OSError("simulated log failure")

    async with asyncio.timeout(3), asyncio.TaskGroup() as group:
        first = group.create_task(request("first"))
        group.create_task(request("second"))
        for event in ready.values():
            await event.wait()
        with monkeypatch.context() as patch:
            patch.setattr(budget_module.os, "fsync", failed_sync)
            release["first"].set()
            await first
        length_at_failure = tracker.path.stat().st_size
        release["second"].set()
    assert tracker.path.stat().st_size == length_at_failure


@pytest.mark.parametrize(
    ("error", "cost"),
    [
        (LlmRequestError("HTTP 503", 503), "0.03"),
        (LlmRequestError("HTTP 408", 408), "0.03"),
        (LlmRequestError("read timed out", uncertain_charge=True), "0.03"),
        (LlmRequestError("connect refused"), "0"),
        (LlmRequestError("HTTP 429", 429), "0"),
    ],
)
async def test_failed_requests_leave_correct_remaining_budget(tmp_path, error, cost):
    path = tmp_path / "runner_usage.jsonl"
    tracker = budget(path)

    async def rejected(_max_tokens):
        raise error

    async def success(_max_tokens):
        return LlmResponse(content=None, model=MODEL, tokens_in=12, tokens_out=8)

    for _ in range(2):
        with pytest.raises(LlmRequestError):
            await tracker.request("first", MODEL, 10, rejected)

    # Replaying two failed requests still leaves room for a $0.02 success.
    tracker = budget(path)
    await tracker.request("first", MODEL, 100, success)
    deltas = [Decimal(json.loads(line)["usd_delta"]) for line in path.read_text().splitlines()]
    assert sum(deltas) == 2 * Decimal(cost) + Decimal("0.02")


async def test_uncertain_charge_uses_model_input_limit(tmp_path):
    path = tmp_path / "runner_usage.jsonl"

    async def rejected(_max_tokens):
        raise LlmRequestError("HTTP 503", 503)

    with pytest.raises(LlmRequestError):
        await budget(path).request("first", MODEL, 10, rejected)
    deltas = [Decimal(json.loads(line)["usd_delta"]) for line in path.read_text().splitlines()]
    assert sum(deltas) == Decimal("0.03")


@pytest.mark.parametrize(
    ("error", "correction"),
    [
        (LlmRequestError("read timed out", uncertain_charge=True), Decimal("0")),
        (LlmRequestError("connection refused"), Decimal("-0.1")),
        (LlmRequestError("HTTP 400", 400), Decimal("-0.1")),
    ],
)
async def test_failed_request_settles_and_replays_reservation(tmp_path, caplog, error, correction):
    path = tmp_path / "runner_usage.jsonl"

    async def fail(max_tokens):
        assert max_tokens == 80
        raise error

    with pytest.raises(LlmRequestError):
        await budget(path).request("first", MODEL, 100, fail)
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert rows == [
        {"god_id": "first", "model": MODEL, "usd_delta": row["usd_delta"]} for row in rows
    ]
    assert [Decimal(row["usd_delta"]) for row in rows] == [Decimal("0.1"), correction]
    assert budget(path).exhausted("second") == ("episode" if error.uncertain_charge else None)
    assert ("uncertain" in caplog.text) == error.uncertain_charge


async def test_budget_rejects_request_below_the_worst_case_input_price(tmp_path):
    path = tmp_path / "runner_usage.jsonl"
    tracker = Budget(1, {"first": 0.02}, PRICES, path)

    async def unexpected(_max_tokens):
        pytest.fail("Request exceeds the cap even with one output token")

    with pytest.raises(HubError) as caught:
        await tracker.request("first", MODEL, 100, unexpected)
    assert caught.value.code == HubErrorCode.BUDGET_EXCEEDED
    assert caught.value.detail["scope"] == "god"
    assert not path.exists()


def usage_line(amount):
    return json.dumps({"god_id": "first", "model": MODEL, "usd_delta": amount}).encode()


@pytest.mark.parametrize("suffix", [b'{"god_id":"\xe2', b'{"god_id":\n'])
async def test_replay_trims_torn_tail_before_next_append(tmp_path, caplog, suffix):
    path = tmp_path / "runner_usage.jsonl"
    path.write_bytes(usage_line("0.02") + b"\r\n" + suffix)
    tracker = budget(path)
    assert "Skipping invalid trailing line" in caplog.text
    assert path.read_bytes().endswith(suffix)

    async def chat(max_tokens):
        assert max_tokens == 60
        return LlmResponse(content=None, model=MODEL, tokens_in=20, tokens_out=max_tokens)

    await tracker.request("first", MODEL, 100, chat)
    assert budget(path).exhausted("second") == "episode"
    assert len(path.read_bytes().splitlines()) == 3


def test_replay_rejects_invalid_middle_line(tmp_path):
    path = tmp_path / "runner_usage.jsonl"
    path.write_bytes(usage_line("0.02") + b"\n{\n" + usage_line("0.01") + b"\n")
    with pytest.raises(AccountingError, match="invalid middle line"):
        budget(path)
