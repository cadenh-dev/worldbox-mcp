"""Which roles may call which tool groups.

The sets match CONTRACTS.md section 8.2. A tool that sets `roles` uses that
set instead of the group. `time` follows DECISIONS D-11: the group covers
`pause`, `resume`, and `set_speed` (director and human). `request_time_change`
sets its own roles. `rules` covers the acting tools (god). List tools in that
group set `roles` to every role.
"""

from __future__ import annotations

from typing import Protocol

from aigod.contracts.common import Role

ROLE_GROUPS: dict[Role, frozenset[str]] = {
    Role.god: frozenset(
        {
            "observe",
            "act",
            "mana",
            "events",
            "history",
            "speech",
            "memory",
            "rules",
            "lore",
        }
    ),
    Role.director: frozenset(
        {
            "observe",
            "time",
            "mana",
            "events",
            "history",
            "speech",
            "memory",
            "camera",
            "snapshots",
        }
    ),
    Role.narrator: frozenset(
        {
            "observe",
            "mana",
            "events",
            "history",
            "speech",
            "memory",
            "lore",
        }
    ),
    Role.observer: frozenset(
        {
            "observe",
            "mana",
            "events",
            "history",
            "memory",
        }
    ),
    Role.human: frozenset(
        {
            "observe",
            "act",
            "time",
            "mana",
            "events",
            "history",
            "speech",
            "memory",
            "camera",
            "snapshots",
        }
    ),
}


class ToolPermission(Protocol):
    """The two `ToolSpec` fields `can_use` reads. h03's spec matches this."""

    group: str
    roles: frozenset[Role] | None


def can_use(role: Role, spec: ToolPermission) -> bool:
    """True when `role` may call the tool described by `spec`."""
    if spec.roles is not None:
        return role in spec.roles
    return spec.group in ROLE_GROUPS[role]
