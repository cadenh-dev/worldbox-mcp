"""Episode-wide and per-god spending limits for the runner."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from collections.abc import Awaitable, Callable, Iterable
from decimal import Decimal, InvalidOperation
from pathlib import Path

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.ports import LlmResponse
from aigod.runner.llm import MILLION, LlmRequestError, ModelPrice

logger = logging.getLogger(__name__)
WARNING_FRACTION = Decimal("0.8")


class AccountingError(Exception):
    """Runner usage can no longer be accounted for safely."""


class BudgetExceeded(HubError):
    def __init__(self, scope: str, *, request_fits: bool = True) -> None:
        self.scope = scope
        message = (
            f"runner {scope} budget reached"
            if request_fits
            else f"runner {scope} budget cannot cover another model request"
        )
        super().__init__(HubErrorCode.BUDGET_EXCEEDED, message, {"scope": scope})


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
        # Zero-cost rows per (god, model); cli_mcp wakes are counted from these (h17).
        self._zero_rows: dict[tuple[str, str], int] = {}
        self._pending: dict[str, Decimal] = {}
        self._warned: set[str | None] = set()
        self._lock = asyncio.Lock()
        self._failed = False
        self._truncate_at: int | None = None
        self._needs_newline = False
        if path.exists():
            self._restore()

    def _restore(self) -> None:
        with self.path.open("rb") as stream:
            for line in stream:
                try:
                    record = json.loads(line.decode("utf-8"))
                    god_id = record["god_id"]
                    delta = record["usd_delta"]
                    if not all(
                        isinstance(value, str) for value in (god_id, record["model"], delta)
                    ):
                        raise ValueError("invalid runner usage record")
                    amount = Decimal(delta)
                    if not amount.is_finite() or self._spend.get(god_id, Decimal(0)) + amount < 0:
                        raise ValueError("invalid runner usage cost")
                except (ValueError, KeyError, TypeError, InvalidOperation):
                    start = stream.tell() - len(line)
                    if any(rest.strip() for rest in stream):
                        raise AccountingError("invalid middle line in runner_usage.jsonl") from None
                    self._truncate_at = start
                    logger.warning("Skipping invalid trailing line in runner_usage.jsonl")
                    return
                self._add(god_id, amount)
                if amount == 0:
                    key = (god_id, record["model"])
                    self._zero_rows[key] = self._zero_rows.get(key, 0) + 1
                self._needs_newline = not line.endswith(b"\n")

    def wake_count(self, god_id: str, models: Iterable[str]) -> int:
        """Count the saved zero-cost rows of `god_id` for `models` (cli_mcp wakes)."""
        return sum(self._zero_rows.get((god_id, model), 0) for model in set(models))

    def record_wake(self, god_id: str, model: str) -> None:
        """Save one `usd_delta: "0"` row for a cli_mcp wake (CONTRACTS section 10)."""
        self._save(god_id, model, Decimal(0))
        key = (god_id, model)
        self._zero_rows[key] = self._zero_rows.get(key, 0) + 1

    def exhausted(self, god_id: str) -> str | None:
        if self._failed:
            raise AccountingError("runner usage accounting failed")
        if self._total >= self.episode_cap:
            return "episode"
        if self._spend.get(god_id, Decimal(0)) >= self.god_caps[god_id]:
            return "god"
        return None

    def _add(self, god_id: str, usd: Decimal) -> None:
        self._total += usd
        self._spend[god_id] = self._spend.get(god_id, Decimal(0)) + usd

    def _save(self, god_id: str, model: str, usd_delta: Decimal) -> None:
        if self._failed:
            raise AccountingError("runner usage accounting failed")
        record = {"god_id": god_id, "model": model, "usd_delta": str(usd_delta)}
        try:
            with self.path.open("ab") as stream:
                if self._truncate_at is not None:
                    stream.truncate(self._truncate_at)
                    self._truncate_at = None
                if self._needs_newline:
                    stream.write(b"\n")
                    self._needs_newline = False
                stream.write((json.dumps(record) + "\n").encode("utf-8"))
                stream.flush()
                os.fsync(stream.fileno())
        except OSError:
            self._failed = True
            raise AccountingError("could not save runner usage") from None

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
            if scope := self.exhausted(god_id):
                raise BudgetExceeded(scope)
            price = self.prices[model]
            episode_left = self.episode_cap - self._total
            god_left = self.god_caps[god_id] - self._spend.get(god_id, Decimal(0))
            # An accepted request can bill up to the model's full input limit.
            minimum = price.cost(price.max_input_tokens, 1)
            if god_left < minimum:
                raise BudgetExceeded("god", request_fits=False)
            if episode_left < minimum:
                raise BudgetExceeded("episode", request_fits=False)

            god_left -= self._pending.get(god_id, Decimal(0))
            episode_left -= sum(self._pending.values())
            if min(god_left, episode_left) < minimum:
                raise HubError(HubErrorCode.RATE_LIMITED, "runner budget reserved by active calls")

            if price.output_usd_per_million:
                output_budget = min(god_left, episode_left) - price.cost(price.max_input_tokens, 0)
                max_tokens = min(
                    max_tokens, int(output_budget * MILLION // price.output_usd_per_million)
                )
            reserved = price.cost(price.max_input_tokens, max_tokens)
            # Persist the reservation before submitting, in case the process exits in flight.
            self._save(god_id, model, reserved)
            self._pending[god_id] = self._pending.get(god_id, Decimal(0)) + reserved

        # Without reported usage, the full reservation bounds what may be billed.
        charged = reserved
        uncertain = True
        exceeded_bounds = False
        try:
            reply = await chat(max_tokens)
            charged = price.cost(reply.tokens_in, reply.tokens_out)
            uncertain = False
            exceeded_bounds = (
                reply.tokens_in > price.max_input_tokens or reply.tokens_out > max_tokens
            )
        except LlmRequestError as exc:
            uncertain = exc.uncertain_charge
            if not uncertain:
                charged = Decimal(0)
            raise
        finally:
            if uncertain:
                logger.warning("Runner %s charge uncertain; retaining the reservation", god_id)
            async with self._lock:
                self._pending[god_id] -= reserved
                self._save(god_id, model, charged - reserved)
                self._add(god_id, charged)
                self._warn(god_id)
                if exceeded_bounds:
                    self._failed = True
                    raise AccountingError("model exceeded its configured token bounds")

        return reply.model_copy(update={"usd": float(charged)})
