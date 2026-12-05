"""CONTRACTS.md section 8.2, one row at a time, plus the tool-level exceptions."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from aigod.contracts.common import Role
from aigod.gods.permissions import ROLE_GROUPS, can_use

# Roles for each group when the tool does not set `roles`.
# `time` is D-11 (pause, resume, set_speed). `rules` is the acting tools.
# The human role is in every row (CONTRACTS 8.2).
CONFIGURED_ROLES = frozenset({Role.god, Role.director, Role.narrator, Role.observer, Role.human})
GROUP_ROLES: dict[str, frozenset[Role]] = {
    "observe": CONFIGURED_ROLES,
    "act": frozenset({Role.god, Role.human, Role.audience}),
    "time": frozenset({Role.director, Role.human}),
    "mana": CONFIGURED_ROLES,
    "events": CONFIGURED_ROLES,
    "history": CONFIGURED_ROLES,
    "speech": frozenset({Role.god, Role.narrator, Role.director, Role.human}),
    "memory": CONFIGURED_ROLES,
    "rules": frozenset({Role.god, Role.human}),
    "camera": frozenset({Role.director, Role.human}),
    "snapshots": frozenset({Role.director, Role.human}),
    "lore": frozenset({Role.god, Role.narrator, Role.human}),
    "audience": frozenset({Role.director, Role.human}),
}

TIME_REQUEST_ROLES = frozenset({Role.god, Role.narrator, Role.observer})
RULES_LIST_ROLES = frozenset(Role)


@dataclass(frozen=True, slots=True)
class _Spec:
    group: str
    roles: frozenset[Role] | None


def test_role_groups_match_the_table() -> None:
    assert set(ROLE_GROUPS) == set(Role)
    for role in Role:
        expected = frozenset(group for group, roles in GROUP_ROLES.items() if role in roles)
        assert ROLE_GROUPS[role] == expected


@pytest.mark.parametrize("group", list(GROUP_ROLES))
@pytest.mark.parametrize("role", list(Role))
def test_can_use_follows_each_row(group: str, role: Role) -> None:
    spec = _Spec(group=group, roles=None)
    assert can_use(role, spec) is (role in GROUP_ROLES[group])


@pytest.mark.parametrize("tool", ["pause", "resume", "set_speed"])
def test_time_control_tools_are_director_and_human(tool: str) -> None:
    spec = _Spec(group="time", roles=frozenset({Role.director, Role.human}))
    for role in Role:
        assert can_use(role, spec) is (role in {Role.director, Role.human}), tool


def test_request_time_change_uses_the_other_roles() -> None:
    spec = _Spec(group="time", roles=TIME_REQUEST_ROLES)
    for role in Role:
        assert can_use(role, spec) is (role in TIME_REQUEST_ROLES)


@pytest.mark.parametrize(
    "tool",
    ["trigger_list", "prophecies", "prayers", "bets", "objectives"],
)
def test_rules_list_tools_are_open_to_configured_roles(tool: str) -> None:
    spec = _Spec(group="rules", roles=RULES_LIST_ROLES)
    for role in Role:
        assert can_use(role, spec) is (role in CONFIGURED_ROLES), tool


def test_tool_roles_win_over_the_group() -> None:
    spec = _Spec(group="act", roles=frozenset({Role.observer}))
    assert can_use(Role.observer, spec) is True
    assert can_use(Role.god, spec) is False
    assert can_use(Role.human, spec) is False


def test_empty_role_set_denies_everyone() -> None:
    spec = _Spec(group="observe", roles=frozenset())
    assert all(can_use(role, spec) is False for role in Role)


def test_unknown_group_is_denied() -> None:
    spec = _Spec(group="nope", roles=None)
    assert all(can_use(role, spec) is False for role in Role)


def test_human_holds_every_group() -> None:
    assert ROLE_GROUPS[Role.human] == frozenset(GROUP_ROLES)
    assert all(Role.human in roles for roles in GROUP_ROLES.values())
