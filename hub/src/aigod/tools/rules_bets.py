"""Bet tools (CONTRACTS.md section 8.2, rules row, r04).

`bet_propose` and `bet_accept` are acting tools for gods and the human: they pass
the turn gate and are logged, and both escrow a stake through the mana ledger.
The pipeline itself charges nothing (`price_key=None`); the stake is the only
cost. `bets` is open to every role: all bets are public.
"""

from __future__ import annotations

from pydantic import BaseModel

from aigod.contracts.common import Role
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.rules.bets.manager import BetManager
from aigod.rules.bets.models import BetAcceptArgs, BetProposeArgs, BetsArgs
from aigod.tools._registry import ToolContext, ToolRegistry, ToolResult, ToolSpec


def _manager(ctx: ToolContext) -> BetManager:
    if not ctx.container.contains("bet_manager"):
        raise HubError(HubErrorCode.INTERNAL, "bets are not running")
    return ctx.container.get("bet_manager")


async def bet_propose(ctx: ToolContext, raw: BaseModel) -> ToolResult:
    assert isinstance(raw, BetProposeArgs)
    record = await _manager(ctx).propose(ctx.god, raw)
    bet = record.bet
    return ToolResult(
        {
            "bet_id": bet.bet_id,
            "state": bet.state.value,
            "stake": bet.stake,
            "deadline_year": bet.deadline_year,
            "to_god": record.to_god,
        }
    )


async def bet_accept(ctx: ToolContext, raw: BaseModel) -> ToolResult:
    assert isinstance(raw, BetAcceptArgs)
    record = await _manager(ctx).accept(ctx.god, raw)
    bet = record.bet
    return ToolResult({"bet_id": bet.bet_id, "state": bet.state.value, "acceptor": bet.acceptor})


async def bets(ctx: ToolContext, raw: BaseModel) -> ToolResult:
    assert isinstance(raw, BetsArgs)
    records, total, has_more = _manager(ctx).page(
        state=raw.state, limit=raw.limit, offset=raw.offset
    )
    return ToolResult(
        {"bets": [record.view() for record in records], "total": total, "has_more": has_more}
    )


def register(registry: ToolRegistry) -> None:
    registry.add(
        ToolSpec(
            name="bet_propose",
            group="rules",
            description=(
                "Bet mana on an outcome: stake 5-100 mana is escrowed now, another god "
                "accepts with the same stake, and the hub pays the winner 2x stake when "
                "the condition holds (or, after the deadline, the other side). At most 3 "
                "open bets. An event caused by the proposer never settles its own bet. "
                "Returns bet_id."
            ),
            params=BetProposeArgs,
            roles=None,
            acting=True,
            price_key=None,
            handler=bet_propose,
        )
    )
    registry.add(
        ToolSpec(
            name="bet_accept",
            group="rules",
            description=(
                "Accept a proposed bet by id. Escrows the same stake. The proposer "
                "cannot accept its own bet; a bet offered to a given god can be accepted "
                "only by that god."
            ),
            params=BetAcceptArgs,
            roles=None,
            acting=True,
            price_key=None,
            handler=bet_accept,
        )
    )
    registry.add(
        ToolSpec(
            name="bets",
            group="rules",
            description="List all bets, newest first, with a state filter. Free and public.",
            params=BetsArgs,
            roles=frozenset(Role),
            acting=False,
            price_key=None,
            handler=bets,
        )
    )
