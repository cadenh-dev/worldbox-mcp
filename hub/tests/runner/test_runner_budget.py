"""Budget reservations across gods, failed requests, and hub restarts."""

import asyncio
from functools import partial

import pytest

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.ports import LlmResponse
from aigod.runner.budget import Budget
from aigod.runner.llm import LlmRequestError, ModelPrice

MODEL = "test:model"
PRICES = {
    MODEL: ModelPrice(input_usd_per_million=1000, output_usd_per_million=1000, max_input_tokens=20)
}


def budget(path):
    return Budget(0.1, {"first": 1, "second": 1}, PRICES, path)


async def test_episode_budget_serializes_and_limits_concurrent_requests(tmp_path):
    tracker = budget(tmp_path / "runner_usage.jsonl")
    in_flight = asyncio.Event()
    second_waiting = asyncio.Event()
    requested = []

    async def chat(god_id, max_tokens):
        requested.append((god_id, max_tokens))
        if god_id == "first":
            in_flight.set()
            await second_waiting.wait()
        return LlmResponse(content=None, model=MODEL, tokens_in=20, tokens_out=max_tokens)

    async def second():
        await in_flight.wait()
        second_waiting.set()
        with pytest.raises(HubError) as caught:
            await tracker.request("second", MODEL, 100, partial(chat, "second"))
        assert caught.value.code == HubErrorCode.BUDGET_EXCEEDED
        assert caught.value.detail["scope"] == "episode"

    await asyncio.gather(tracker.request("first", MODEL, 100, partial(chat, "first")), second())
    assert requested == [("first", 80)]


@pytest.mark.parametrize("status", [429, 503])
async def test_restart_keeps_only_ambiguous_reservations(tmp_path, status):
    path = tmp_path / "runner_usage.jsonl"

    async def rejected(_max_tokens):
        raise LlmRequestError("request failed", status)

    with pytest.raises(LlmRequestError):
        await budget(path).request("first", MODEL, 100, rejected)

    restored = budget(path)
    assert restored.exhausted("second") == ("episode" if status == 503 else None)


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
