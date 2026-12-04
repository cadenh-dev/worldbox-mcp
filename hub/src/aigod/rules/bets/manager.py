"""Bet bookkeeping, escrow, and settlement.

State lives in `rules.json` under the key `bets`:

    {"next_id": 3, "items": {"bet_1": {"bet": <Bet>, "to_god": null, "created_year": 12,
                                       "accepted_seq": null, "winner": null, "payout": null}}}

Both stakes are escrowed with `reserve` + `commit`, so each stake is one `reserve`
line in `mana.jsonl` (the ledger has no debit with kind `bet_stake`). A settlement
is claimed and saved BEFORE the payout grant, so a hub that dies mid-settle never
pays the same bet twice. Payouts are `grant` lines with kind `bet_payout`.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from anyio.lowlevel import checkpoint_if_cancelled
from pydantic import ValidationError

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Event, HubEventType
from aigod.contracts.rules import Bet, BetState
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode
from aigod.gods.registry import GodIdentity
from aigod.mcp_server.pipeline import _finish_shielded
from aigod.rules.bets.models import (
    CLAIM_MAX_CHARS,
    DEADLINE_YEARS_AHEAD,
    MAX_OPEN_PER_GOD,
    RULE_KEY,
    BetAcceptArgs,
    BetProposeArgs,
)
from aigod.rules.engine import RulesEngine
from aigod.rules.predicate import placeholder_ids
from aigod.rules.state import RulesState, dump_rule

logger = logging.getLogger(__name__)

PROPOSE_TOOL = "bet_propose"
ACCEPT_TOOL = "bet_accept"
PAYOUT_KIND = "bet_payout"


@dataclass
class BetRecord:
    """One bet and what the engine remembers about it."""

    bet: Bet
    to_god: str | None = None
    created_year: int | None = None
    accepted_seq: int | None = None
    winner: str | None = None
    payout: int | None = None

    def view(self) -> dict[str, Any]:
        """The JSON a god sees: the contract bet plus the bookkeeping fields."""
        data = dump_rule(self.bet)
        data["to_god"] = self.to_god
        data["created_year"] = self.created_year
        data["winner"] = self.winner
        data["payout"] = self.payout
        return data


class BetManager:
    """Proposes, accepts, lists and settles bets. Registered with the rules engine."""

    def __init__(
        self,
        *,
        engine: RulesEngine,
        state: RulesState,
        episode: Episode,
        container: ServiceContainer,
    ) -> None:
        self._engine = engine
        self._state = state
        self._episode = episode
        self._container = container
        self._lock = asyncio.Lock()
        self._records: dict[str, BetRecord] = {}
        # In memory only. Reloaded settlements have already claimed their payout.
        self._pending_payouts: dict[str, int | None] = {}
        self._predicate_errors: set[tuple[str, HubErrorCode]] = set()
        self._next_id = 1
        self._load()

    # --- persistence --------------------------------------------------------------------

    def _load(self) -> None:
        stored = self._state.get(RULE_KEY)
        if not isinstance(stored, dict):
            return
        next_id = stored.get("next_id")
        if isinstance(next_id, int) and not isinstance(next_id, bool) and next_id > 0:
            self._next_id = next_id
        items = stored.get("items")
        for bet_id, row in items.items() if isinstance(items, dict) else ():
            try:
                record = BetRecord(
                    bet=Bet.model_validate(row["bet"]),
                    to_god=row.get("to_god"),
                    created_year=row.get("created_year"),
                    accepted_seq=row.get("accepted_seq"),
                    winner=row.get("winner"),
                    payout=row.get("payout"),
                )
            except (ValidationError, KeyError, TypeError, ValueError, AttributeError):
                logger.error("bet %s in rules.json is invalid and was skipped", bet_id)
                continue
            self._records[record.bet.bet_id] = record
            self._next_id = max(self._next_id, _number(record.bet.bet_id) + 1)

    def _dump(self) -> dict[str, Any]:
        return {
            "next_id": self._next_id,
            "items": {
                bet_id: {
                    "bet": dump_rule(record.bet),
                    "to_god": record.to_god,
                    "created_year": record.created_year,
                    "accepted_seq": record.accepted_seq,
                    "winner": record.winner,
                    "payout": record.payout,
                }
                for bet_id, record in self._records.items()
            },
        }

    async def _save(self) -> None:
        self._state.set(RULE_KEY, self._dump())
        await self._state.asave(self._episode)

    async def _save_quietly(self) -> bool:
        try:
            await self._save()
        except Exception:
            logger.exception("rules.json could not be saved")
            return False
        return True

    # --- tools --------------------------------------------------------------------------

    async def propose(self, identity: GodIdentity, args: BetProposeArgs) -> BetRecord:
        """Validate a bet for `identity` and escrow the stake. Raises `HubError` when invalid."""
        self._require_pool(identity)
        claim_text = args.claim_text.strip()
        if not 1 <= len(claim_text) <= CLAIM_MAX_CHARS:
            raise _bad(f"claim_text must be 1-{CLAIM_MAX_CHARS} characters")
        left = placeholder_ids(args.condition)
        if left:
            raise _bad(f"unresolved id placeholder: {left[0]}")
        year = await self._engine.current_year()
        if not year + 1 <= args.deadline_year <= year + DEADLINE_YEARS_AHEAD:
            raise _bad(
                f"deadline_year must be between {year + 1} and {year + DEADLINE_YEARS_AHEAD}"
            )
        if args.to_god is not None:
            self._check_to_god(args.to_god, identity)
        if await self._engine.evaluator.evaluate(args.condition, event=None, year=year):
            raise _bad("condition is already true")
        async with self._lock:
            if self._open_count(identity.god_id) >= MAX_OPEN_PER_GOD:
                raise HubError(
                    HubErrorCode.RATE_LIMITED,
                    f"at most {MAX_OPEN_PER_GOD} open bets per god",
                )
            bet_id = f"bet_{self._next_id}"
            record = BetRecord(
                bet=Bet(
                    bet_id=bet_id,
                    proposer=identity.god_id,
                    acceptor=None,
                    claim_text=claim_text,
                    condition=args.condition,
                    deadline_year=args.deadline_year,
                    stake=args.stake,
                    state=BetState.proposed,
                ),
                to_god=args.to_god,
                created_year=year,
            )

            def insert() -> None:
                self._records[bet_id] = record
                self._next_id += 1

            cancelled = await self._escrow(identity.god_id, args.stake, PROPOSE_TOOL, insert)
        if cancelled is not None:
            raise cancelled
        await checkpoint_if_cancelled()
        return record

    async def accept(self, identity: GodIdentity, args: BetAcceptArgs) -> BetRecord:
        """Escrow the matching stake and activate a proposed bet."""
        async with self._lock:
            record = self._records.get(args.bet_id)
            if record is None:
                raise HubError(HubErrorCode.NOT_FOUND, f"bet {args.bet_id} not found")
            bet = record.bet
            if bet.proposer == identity.god_id:
                raise _bad("the proposer cannot accept its own bet")
            if record.to_god is not None and record.to_god != identity.god_id:
                raise _bad(f"the bet is offered to {record.to_god}")

            async def check_open() -> None:
                if bet.state != BetState.proposed:
                    raise _bad(f"bet {bet.bet_id} is {bet.state.value}, not proposed")
                year = await self._engine.current_year()
                if year > bet.deadline_year:
                    raise _bad(f"the deadline year {bet.deadline_year} has passed")

            def activate() -> None:
                bet.acceptor = identity.god_id
                bet.state = BetState.active
                # Skip events already queued at acceptance.
                bus_seq = getattr(bus, "_seq", None)
                record.accepted_seq = bus_seq if isinstance(bus_seq, int) else None

            await check_open()
            self._require_pool(identity)
            bus = self._container.get("event_bus")
            cancelled = await self._escrow(
                identity.god_id, bet.stake, ACCEPT_TOOL, activate, recheck=check_open
            )
        _, publish_cancelled = await _finish_shielded(
            self._engine.publish(
                HubEventType.bet_placed.value,
                text=f"{identity.god_id} accepted {bet.proposer}'s bet: {bet.claim_text}",
                params={
                    "bet_id": bet.bet_id,
                    "proposer": bet.proposer,
                    "acceptor": bet.acceptor,
                    "stake": bet.stake,
                    "deadline_year": bet.deadline_year,
                    "claim_text": bet.claim_text,
                },
                caused_by=identity.god_id,
            )
        )
        if cancellation := cancelled or publish_cancelled:
            raise cancellation
        await checkpoint_if_cancelled()
        return record

    async def _escrow(
        self,
        god_id: str,
        stake: int,
        tool: str,
        apply: Callable[[], None],
        *,
        recheck: Callable[[], Awaitable[None]] | None = None,
    ) -> asyncio.CancelledError | None:
        """Hold a stake until the caller is ready to commit it and record the bet."""
        ledger = self._container.get("mana_ledger")
        # Reserve can debit before its log write. Get the id even if the call is cancelled.
        reservation, cancelled = await _finish_shielded(ledger.reserve(god_id, stake, tool))

        async def commit() -> None:
            await ledger.commit(reservation)
            apply()
            await self._save_quietly()

        try:
            if cancelled is not None:
                raise cancelled
            if recheck is not None:
                await recheck()
            await checkpoint_if_cancelled()
            # Once commit starts, apply the matching record even on cancellation.
            _, cancelled = await _finish_shielded(commit())
        except (Exception, asyncio.CancelledError):
            await _finish_shielded(ledger.refund(reservation))
            raise
        return cancelled

    def page(
        self, *, state: BetState | None, limit: int, offset: int
    ) -> tuple[list[BetRecord], int, bool]:
        """A page of all bets, newest first, optionally filtered by state."""
        rows = sorted(self._records.values(), key=_newest, reverse=True)
        if state is not None:
            rows = [record for record in rows if record.bet.state == state]
        total = len(rows)
        return rows[offset : offset + limit], total, offset + limit < total

    def get(self, bet_id: str) -> BetRecord | None:
        """One record, or None."""
        return self._records.get(bet_id)

    def _require_pool(self, identity: GodIdentity) -> None:
        if identity.config.mana is None:
            raise _bad("betting needs a mana pool")

    def _check_to_god(self, to_god: str, identity: GodIdentity) -> None:
        if to_god == identity.god_id:
            raise _bad("to_god must be another god")
        registry = self._container.get("god_registry")
        try:
            enabled = registry.is_enabled(to_god)
        except HubError:
            raise _bad(f"unknown god: {to_god}") from None
        if not enabled:
            raise _bad(f"god {to_god} is not enabled")

    def _open_count(self, god_id: str) -> int:
        return sum(
            1
            for record in self._records.values()
            if record.bet.proposer == god_id
            and record.bet.state in (BetState.proposed, BetState.active)
        )

    # --- engine handler -----------------------------------------------------------------

    async def on_event(self, event: Event) -> None:
        """Settle each active bet whose condition holds for `event`.

        An event caused by the proposer never settles its own bet, and neither
        does an event at or below the seq the bet was accepted at.
        """
        matched = False
        for record in self._active():
            if event.caused_by == record.bet.proposer:
                continue
            if record.accepted_seq is not None and event.seq <= record.accepted_seq:
                continue
            if await self._matches(record, event):
                matched = True
                await self._settle(record, "won", ref_seq=event.seq)
        if matched:
            await self.flush_payouts()

    async def on_year(self, year: int) -> None:
        """Settle active bets whose condition holds, then the ones past their deadline."""
        for record in self._active():
            if await self._matches(record, None):
                await self._settle(record, "won")
            elif year > record.bet.deadline_year:
                await self._settle(record, "lost")
        for record in list(self._records.values()):
            if record.bet.state != BetState.proposed:
                continue
            if year > record.bet.deadline_year:
                await self._settle(record, "void")
        await self.flush_payouts()

    def _active(self) -> list[BetRecord]:
        return [r for r in self._records.values() if r.bet.state == BetState.active]

    async def _matches(self, record: BetRecord, event: Event | None) -> bool:
        """The condition of `record` for `event` (None on a year tick). False when unclear."""
        try:
            return await self._engine.evaluate(record.bet.condition, event)
        except Exception as exc:
            code = exc.code if isinstance(exc, HubError) else HubErrorCode.INTERNAL
            key = (record.bet.bet_id, code)
            level = logging.DEBUG if key in self._predicate_errors else logging.WARNING
            self._predicate_errors.add(key)
            logger.log(level, "bet %s could not be checked (%s): %s", *key, exc)
            return False

    async def _settle(self, record: BetRecord, outcome: str, ref_seq: int | None = None) -> None:
        """Decide the outcome once and queue its payout for the next successful save."""
        async with self._lock:
            bet = record.bet
            expected = BetState.proposed if outcome == "void" else BetState.active
            if bet.state != expected:
                return
            if outcome == "void":
                record.payout = bet.stake
            else:
                record.winner = bet.proposer if outcome == "won" else bet.acceptor
                record.payout = 2 * bet.stake
            bet.state = _STATE_OF_OUTCOME[outcome]
            self._pending_payouts[bet.bet_id] = ref_seq

    async def flush_payouts(self) -> None:
        """Save and pay decided bets, including any left unpaid by a failed save."""
        _, cancelled = await _finish_shielded(self._flush_payouts())
        if cancelled is not None:
            raise cancelled

    async def _flush_payouts(self) -> None:
        async with self._lock:
            if not self._pending_payouts or not await self._save_quietly():
                return
            payouts = self._pending_payouts
            self._pending_payouts = {}
        for bet_id, ref_seq in payouts.items():
            await self._pay(self._records[bet_id], ref_seq)

    async def _pay(self, record: BetRecord, ref_seq: int | None) -> None:
        bet = record.bet
        outcome = bet.state.value
        payee = bet.proposer if outcome == "void" else record.winner
        ledger = self._container.get("mana_ledger")
        try:
            await ledger.grant(payee, record.payout, PAYOUT_KIND, ref_seq)
        except Exception:
            # A grant may have already credited the balance before raising.
            logger.exception("payout failed for bet %s", bet.bet_id)
        await self._engine.publish(
            HubEventType.bet_settled.value,
            text=_settle_text(record, outcome),
            params={
                "bet_id": bet.bet_id,
                "proposer": bet.proposer,
                "acceptor": bet.acceptor,
                "winner": record.winner,
                "outcome": outcome,
                "payout": record.payout,
            },
            caused_by=record.winner,
        )


_STATE_OF_OUTCOME = {"won": BetState.won, "lost": BetState.lost, "void": BetState.void}


def _settle_text(record: BetRecord, outcome: str) -> str:
    bet = record.bet
    if outcome == "void":
        return f"Bet {bet.bet_id} was never accepted; {bet.proposer} gets its stake back"
    verb = "won" if outcome == "won" else "lost"
    return f"{record.winner} {verb} bet {bet.bet_id}: {bet.claim_text}"


def _newest(record: BetRecord) -> int:
    return _number(record.bet.bet_id)


def _bad(message: str) -> HubError:
    return HubError(HubErrorCode.BAD_ARGS, message)


def _number(bet_id: str) -> int:
    tail = bet_id.rpartition("_")[2]
    return int(tail) if tail.isdigit() else 0
