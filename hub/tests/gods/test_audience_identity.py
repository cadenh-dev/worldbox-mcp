"""The audience is issued in process and can use default act tools only."""

from dataclasses import replace

import pytest
from test_permissions import CONFIGURED_ROLES, GROUP_ROLES

from aigod.contracts.common import Role
from aigod.contracts.config import GodConfig, GodsFile
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.gods.permissions import can_use
from aigod.gods.registry import DASHBOARD_TOKEN_ENV, GodRegistry
from aigod.tools import load_all


def test_audience_identity_is_stable_tokenless_and_outside_the_roster() -> None:
    config = GodConfig(id="ignis", role=Role.god, token_env="TEST_GOD", persona="gardener")
    gods = GodsFile(god=[config])
    placeholder = GodRegistry(environ={}).audience_identity().config.token_env
    registry = GodRegistry(
        gods,
        environ={placeholder: "unused", "TEST_GOD": "god", DASHBOARD_TOKEN_ENV: "dashboard"},
    )
    audience = registry.audience_identity()
    assert audience is registry.audience_identity()
    assert (audience.god_id, audience.role, audience.patron_kingdom_id) == (
        "audience",
        Role.audience,
        None,
    )
    assert [identity.god_id for identity in registry.identities()] == ["ignis"]
    assert len(registry) == 1
    for lookup in (registry.get, registry.is_enabled):
        with pytest.raises(HubError) as error:
            lookup("audience")
        assert error.value.code is HubErrorCode.NOT_FOUND
    for token in ("", "random-bearer", "audience", "unused"):
        assert registry.by_token(token) is None
    assert registry.by_token("god") is registry.get("ignis")
    assert registry.by_token("dashboard") is registry.human_identity()


@pytest.mark.parametrize(("god_id", "role"), [("audience", Role.god), ("polls", Role.audience)])
def test_gods_file_cannot_configure_the_audience(god_id: str, role: Role) -> None:
    config = GodConfig(id=god_id, role=role, token_env="TEST_GOD", persona="test")
    with pytest.raises(HubError) as error:
        GodRegistry(GodsFile(god=[config]), environ={"TEST_GOD": "god"})
    assert error.value.code is HubErrorCode.BAD_ARGS


@pytest.mark.parametrize("spec", load_all()._specs.values(), ids=lambda spec: spec.name)
def test_registered_tool_permissions_follow_the_role_table(spec) -> None:
    legacy_roles = GROUP_ROLES[spec.group] if spec.roles is None else spec.roles
    for role in CONFIGURED_ROLES:
        assert can_use(role, spec) is (role in legacy_roles)
    assert can_use(Role.audience, spec) is (spec.group == "act" and spec.roles is None)


def test_audience_cannot_use_an_act_tool_with_explicit_roles() -> None:
    cast = load_all().get("cast")
    assert not can_use(Role.audience, replace(cast, roles=frozenset({Role.audience})))
