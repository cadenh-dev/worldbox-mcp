"""`objectives` (CONTRACTS.md section 8.2, rules row, r05).

Read-only and free for every role: the scenario objectives and the running
scoreboard are public. An episode without a scenario has none, which is `NOT_FOUND`.
"""

from __future__ import annotations

from pydantic import BaseModel

from aigod.contracts.common import ContractModel, Role
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.rules.scenarios.manager import ScenarioManager
from aigod.tools._registry import ToolContext, ToolRegistry, ToolResult, ToolSpec


class ObjectivesArgs(ContractModel):
    """`objectives` takes no arguments."""


async def objectives(ctx: ToolContext, _args: BaseModel) -> ToolResult:
    if not ctx.container.contains("scenario_manager"):
        raise HubError(HubErrorCode.NOT_FOUND, "this episode has no scenario")
    manager: ScenarioManager = ctx.container.get("scenario_manager")
    return ToolResult(manager.view())


def register(registry: ToolRegistry) -> None:
    registry.add(
        ToolSpec(
            name="objectives",
            group="rules",
            description=(
                "The scenario of this episode: its title, the years left and the "
                "scoreboard (points, rank and every objective of each god). Objectives "
                "with check=always are awarded once, the first time they hold; "
                "check=at_end objectives are scored when the run ends. Free, read-only."
            ),
            params=ObjectivesArgs,
            roles=frozenset(Role),
            acting=False,
            price_key=None,
            handler=objectives,
        )
    )
