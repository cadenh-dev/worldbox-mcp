"""Episode-wide and per-god spending limits for the runner."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from collections.abc import Awaitable, Callable
from decimal import Decimal
from pathlib import Path

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.ports import LlmResponse
from aigod.runner.llm import MILLION, LlmRequestError, ModelPrice

logger = logging.getLogger(__name__)
WARNING_FRACTION = Decimal("0.8")


class Budget:
    """Reserve against both limits and settle each request against reported usage."""

    def __init__(
        self,
        episode_cap: float,
        god_caps: dict[str, float],
        prices: dict[str, ModelPrice],
        path: Path,
    ) -> None:
        self.episode_cap = Decimal(str(episode_cap))
        self.god_caps = {god: Decimal(str(cap)) for god, cap in god_caps.items()}
        self.prices = prices
        self.path = path
        self._total = Decimal(0)
        self._spend: dict[str, Decimal] = {}
        self._warned: set[str | None] = set()
        self._lock = asyncio.Lock()
        self._failed = False
        if path.exists():
            with path.open(encoding="utf-8") as stream:
                for line in stream:
                    record = json.loads(line)
                    god_id = record["god_id"]
                    amount = Decimal(record["usd_delta"])
                    if not amount.is_finite() or self._spend.get(god_id, Decimal(0)) + amount < 0:
                        raise ValueError("invalid runner usage cost")
                    self._add(god_id, amount)

    def exhausted(self, god_id: str) -> str | None:
        if self._total >= self.episode_cap:
            return "episode"
        if self._spend.get(god_id, Decimal(0)) >= self.god_caps[god_id]:
            return "god"
        return None

    def _add(self, god_id: str, usd: Decimal) -> None:
        self._total += usd
        self._spend[god_id] = self._spend.get(god_id, Decimal(0)) + usd

    def _save(self, god_id: str, model: str, usd_delta: Decimal) -> None:
        record = {"god_id": god_id, "model": model, "usd_delta": str(usd_delta)}
        try:
            with self.path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(record) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
        except OSError:
            self._failed = True
            raise HubError(HubErrorCode.INTERNAL, "could not save runner usage") from None

    def _warn(self, god_id: str) -> None:
        for key, spend, cap in (
            (god_id, self._spend[god_id], self.god_caps[god_id]),
            (None, self._total, self.episode_cap),
        ):
            if spend >= cap * WARNING_FRACTION and key not in self._warned:
                self._warned.add(key)
                logger.warning("Runner %s is at least 80%% of its budget", key or "episode")

    async def request(
        self,
        god_id: str,
        model: str,
        max_tokens: int,
        chat: Callable[[int], Awaitable[LlmResponse]],
    ) -> LlmResponse:
        async with self._lock:
            if self._failed:
                raise HubError(HubErrorCode.INTERNAL, "runner usage accounting failed")
            if scope := self.exhausted(god_id):
                raise exceeded(scope)
            price = self.prices[model]
            episode_left = self.episode_cap - self._total
            god_left = self.god_caps[god_id] - self._spend.get(god_id, Decimal(0))
            # An accepted request can bill up to the model's full input limit.
            minimum = price.cost(price.max_input_tokens, 1)
            if god_left < minimum:
                raise exceeded("god", request_fits=False)
            if episode_left < minimum:
                raise exceeded("episode", request_fits=False)

            if price.output_usd_per_million:
                output_budget = min(god_left, episode_left) - price.cost(price.max_input_tokens, 0)
                max_tokens = min(
                    max_tokens, int(output_budget * MILLION // price.output_usd_per_million)
                )
            # Keep the reservation if a request was interrupted after it may have been billed.
            reserved = price.cost(price.max_input_tokens, max_tokens)
            self._save(god_id, model, reserved)
            charged = reserved
            try:
                reply = await chat(max_tokens)
            except LlmRequestError as exc:
                if not exc.uncertain_charge:
                    self._save(god_id, model, -reserved)
                    charged = Decimal(0)
                raise
            else:
                charged = price.cost(reply.tokens_in, reply.tokens_out)
                self._save(god_id, model, charged - reserved)
            finally:
                self._add(god_id, charged)
                self._warn(god_id)
            if reply.tokens_in > price.max_input_tokens or reply.tokens_out > max_tokens:
                self._failed = True
                raise HubError(HubErrorCode.INTERNAL, "model exceeded its configured token bounds")
            return reply.model_copy(update={"usd": float(charged)})


def exceeded(scope: str, *, request_fits: bool = True) -> HubError:
    message = (
        f"runner {scope} budget reached"
        if request_fits
        else f"runner {scope} budget cannot cover another model request"
    )
    return HubError(HubErrorCode.BUDGET_EXCEEDED, message, {"scope": scope})
