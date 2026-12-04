"""Token lookup, the kill switch, and the rule that a token is never logged."""

from __future__ import annotations

import hmac
import logging

import pytest

from aigod.contracts.common import Role
from aigod.contracts.config import GodConfig, GodsFile
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.gods.registry import DASHBOARD_TOKEN_ENV, GodRegistry

IGNIS = "ignis-bearer-token"
MIRA = "mira-bearer-token"
DASHBOARD = "dashboard-bearer-token"


def god_config(
    god_id: str,
    role: str = "god",
    patron: str | int | None = "auto",
) -> GodConfig:
    payload: dict[str, object] = {
        "id": god_id,
        "role": role,
        "token_env": f"AIGOD_TOKEN_{god_id.upper()}",
        "persona": "persona",
    }
    if role == "god":
        if patron is not None:
            payload["patron_kingdom"] = patron
        payload["mana"] = {"start": 10, "max": 20, "regen_per_year": 1}
    return GodConfig.model_validate(payload)


def registry_of(*configs: GodConfig, environ: dict[str, str]) -> GodRegistry:
    return GodRegistry(GodsFile(god=list(configs)), environ=environ)


def test_right_wrong_and_dashboard_tokens() -> None:
    registry = registry_of(
        god_config("ignis"),
        god_config("mira"),
        environ={
            "AIGOD_TOKEN_IGNIS": IGNIS,
            "AIGOD_TOKEN_MIRA": MIRA,
            DASHBOARD_TOKEN_ENV: DASHBOARD,
        },
    )

    ignis = registry.by_token(IGNIS)
    assert ignis is not None
    assert ignis.god_id == "ignis"
    assert ignis.role == Role.god
    assert ignis.patron_kingdom_id is None

    mira = registry.by_token(MIRA)
    assert mira is not None
    assert mira.god_id == "mira"

    assert registry.by_token("not-a-token") is None
    assert registry.by_token(IGNIS + "-suffix") is None

    human = registry.by_token(DASHBOARD)
    assert human is not None
    assert human.god_id == "human"
    assert human.role == Role.human
    assert human.patron_kingdom_id is None
    assert human.config.token_env == DASHBOARD_TOKEN_ENV
    assert human.config.patron_kingdom is None
    assert human.config.mana is None
    assert registry.human_identity() is human


def test_human_identity_is_none_without_a_dashboard_token() -> None:
    registry = registry_of(god_config("ignis"), environ={"AIGOD_TOKEN_IGNIS": IGNIS})
    assert registry.human_identity() is None


def test_runtime_disable_and_enable() -> None:
    registry = registry_of(
        god_config("ignis"),
        environ={"AIGOD_TOKEN_IGNIS": IGNIS},
    )
    assert registry.is_enabled("ignis") is True

    registry.disable("ignis")
    assert registry.is_enabled("ignis") is False
    assert registry.by_token(IGNIS) is None

    registry.enable("ignis")
    assert registry.is_enabled("ignis") is True
    restored = registry.by_token(IGNIS)
    assert restored is not None
    assert restored.god_id == "ignis"


def test_missing_env_disables_the_god(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="aigod.gods")
    registry = registry_of(
        god_config("ignis"),
        god_config("mira"),
        environ={"AIGOD_TOKEN_MIRA": MIRA},
    )

    assert registry.is_enabled("ignis") is False
    assert registry.is_enabled("mira") is True
    assert registry.by_token(MIRA) is not None
    assert "AIGOD_TOKEN_IGNIS" in caplog.text
    assert "disabled" in caplog.text

    registry.enable("ignis")
    assert registry.is_enabled("ignis") is False
    assert registry.by_token("anything") is None


def test_unknown_god_id_is_not_found() -> None:
    registry = registry_of(god_config("ignis"), environ={"AIGOD_TOKEN_IGNIS": IGNIS})
    with pytest.raises(HubError) as excinfo:
        registry.disable("nope")
    assert excinfo.value.code == HubErrorCode.NOT_FOUND
    with pytest.raises(HubError) as excinfo:
        registry.enable("human")
    assert excinfo.value.code == HubErrorCode.NOT_FOUND


def test_lookup_compares_every_token(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []
    real = hmac.compare_digest

    def spy(left: bytes, right: bytes) -> bool:
        calls.append(1)
        return bool(real(left, right))

    monkeypatch.setattr("aigod.gods.registry.hmac.compare_digest", spy)
    registry = registry_of(
        god_config("ignis"),
        god_config("mira"),
        environ={
            "AIGOD_TOKEN_IGNIS": IGNIS,
            "AIGOD_TOKEN_MIRA": MIRA,
            DASHBOARD_TOKEN_ENV: DASHBOARD,
        },
    )

    assert registry.by_token(IGNIS) is not None
    assert len(calls) == 3

    calls.clear()
    assert registry.by_token("x") is None
    assert len(calls) == 3


def test_token_never_appears_in_logs_or_repr(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="aigod.gods")
    registry = registry_of(
        god_config("ignis"),
        god_config("mira"),
        environ={
            "AIGOD_TOKEN_MIRA": MIRA,
            DASHBOARD_TOKEN_ENV: DASHBOARD,
        },
    )
    identity = registry.by_token(MIRA)
    human = registry.by_token(DASHBOARD)
    registry.disable("mira")
    registry.enable("mira")
    logging.getLogger("aigod.gods.registry").warning("registry %s", registry)

    assert identity is not None
    assert human is not None
    leaked = caplog.text + repr(registry) + repr(identity) + repr(human)
    assert MIRA not in leaked
    assert DASHBOARD not in leaked


def _error_text(exc: HubError) -> str:
    return f"{exc!s} {exc!r} {exc.message} {exc.detail} {exc.args}"


def test_two_gods_with_the_same_token_are_refused(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="aigod.gods")
    shared = "shared-god-token"
    with pytest.raises(HubError) as excinfo:
        registry_of(
            god_config("ignis"),
            god_config("mira"),
            god_config("sol"),
            environ={
                "AIGOD_TOKEN_IGNIS": shared,
                "AIGOD_TOKEN_MIRA": shared,
                "AIGOD_TOKEN_SOL": "sol-own-token",
            },
        )
    assert excinfo.value.code == HubErrorCode.BAD_ARGS
    assert "ignis" in excinfo.value.message
    assert "mira" in excinfo.value.message
    assert "sol" not in excinfo.value.message
    assert shared not in _error_text(excinfo.value) + caplog.text
    assert "sol-own-token" not in _error_text(excinfo.value) + caplog.text


def test_god_token_equal_to_the_dashboard_token_is_refused(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG, logger="aigod.gods")
    with pytest.raises(HubError) as excinfo:
        registry_of(
            god_config("ignis"),
            environ={"AIGOD_TOKEN_IGNIS": DASHBOARD, DASHBOARD_TOKEN_ENV: DASHBOARD},
        )
    assert excinfo.value.code == HubErrorCode.BAD_ARGS
    assert "ignis" in excinfo.value.message
    assert "dashboard" in excinfo.value.message
    assert DASHBOARD not in _error_text(excinfo.value) + caplog.text


def test_equal_tokens_that_differ_only_by_whitespace_are_refused() -> None:
    with pytest.raises(HubError) as excinfo:
        registry_of(
            god_config("ignis"),
            god_config("mira"),
            environ={"AIGOD_TOKEN_IGNIS": "same\r\n", "AIGOD_TOKEN_MIRA": " same"},
        )
    assert excinfo.value.code == HubErrorCode.BAD_ARGS


def test_a_disabled_god_cannot_collide() -> None:
    registry = registry_of(
        god_config("ignis"),
        god_config("mira"),
        environ={"AIGOD_TOKEN_MIRA": MIRA, DASHBOARD_TOKEN_ENV: DASHBOARD},
    )
    assert registry.is_enabled("ignis") is False


def test_a_god_with_the_dashboard_identity_is_refused(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG, logger="aigod.gods")
    with pytest.raises(HubError) as excinfo:
        registry_of(
            god_config("human"),
            environ={"AIGOD_TOKEN_HUMAN": "human-god-token", DASHBOARD_TOKEN_ENV: DASHBOARD},
        )
    assert excinfo.value.code == HubErrorCode.BAD_ARGS
    assert "human" in excinfo.value.message
    leaked = _error_text(excinfo.value) + caplog.text
    assert "human-god-token" not in leaked
    assert DASHBOARD not in leaked


def test_a_god_with_the_dashboard_identity_is_refused_without_a_token() -> None:
    with pytest.raises(HubError) as excinfo:
        registry_of(god_config("human", role="observer"), environ={})
    assert excinfo.value.code == HubErrorCode.BAD_ARGS


def test_whitespace_only_env_var_disables_the_god() -> None:
    registry = registry_of(
        god_config("ignis"),
        environ={"AIGOD_TOKEN_IGNIS": "  \t\r\n"},
    )
    assert registry.is_enabled("ignis") is False
    assert registry.by_token("  \t\r\n") is None
    assert registry.by_token("") is None


def test_env_value_is_stripped() -> None:
    registry = registry_of(
        god_config("ignis"),
        god_config("mira"),
        environ={"AIGOD_TOKEN_IGNIS": IGNIS + "\r\n", "AIGOD_TOKEN_MIRA": "  " + MIRA + " "},
    )
    ignis = registry.by_token(IGNIS)
    mira = registry.by_token(MIRA)
    assert ignis is not None and ignis.god_id == "ignis"
    assert mira is not None and mira.god_id == "mira"


def test_presented_bearer_is_stripped() -> None:
    registry = registry_of(god_config("ignis"), environ={"AIGOD_TOKEN_IGNIS": IGNIS})
    identity = registry.by_token(f"  {IGNIS}\r\n")
    assert identity is not None
    assert identity.god_id == "ignis"


@pytest.mark.parametrize("with_dashboard", [False, True])
@pytest.mark.parametrize("presented", ["", "   ", "\r\n", "\t"])
def test_blank_bearer_never_matches(with_dashboard: bool, presented: str) -> None:
    environ = {"AIGOD_TOKEN_IGNIS": IGNIS}
    if with_dashboard:
        environ[DASHBOARD_TOKEN_ENV] = DASHBOARD
    registry = registry_of(god_config("ignis"), god_config("mira"), environ=environ)
    assert registry.by_token(presented) is None


def test_whitespace_only_dashboard_env_means_no_dashboard() -> None:
    registry = registry_of(
        god_config("ignis"),
        environ={"AIGOD_TOKEN_IGNIS": IGNIS, DASHBOARD_TOKEN_ENV: "  \r\n"},
    )
    assert registry.by_token("") is None
    assert registry.by_token("  ") is None


def test_identities_and_len_follow_file_order() -> None:
    registry = registry_of(
        god_config("mira"),
        god_config("ignis"),
        god_config("sol", role="observer", patron=None),
        environ={"AIGOD_TOKEN_MIRA": MIRA, DASHBOARD_TOKEN_ENV: DASHBOARD},
    )
    assert len(registry) == 3
    assert [identity.god_id for identity in registry.identities()] == ["mira", "ignis", "sol"]
    assert [identity.role for identity in registry.identities()] == [
        Role.god,
        Role.god,
        Role.observer,
    ]
    # Disabled gods are listed; the dashboard human is not.
    assert registry.is_enabled("ignis") is False
    assert "human" not in [identity.god_id for identity in registry.identities()]


def test_identities_returns_a_copy() -> None:
    registry = registry_of(god_config("ignis"), environ={"AIGOD_TOKEN_IGNIS": IGNIS})
    registry.identities().clear()
    assert len(registry.identities()) == 1


def test_empty_registry_has_no_gods() -> None:
    registry = GodRegistry(environ={DASHBOARD_TOKEN_ENV: DASHBOARD})
    assert len(registry) == 0
    assert registry.identities() == []
    human = registry.by_token(DASHBOARD)
    assert human is not None
    assert human.god_id == "human"


def test_the_human_is_not_in_the_map() -> None:
    registry = registry_of(god_config("ignis"), environ={DASHBOARD_TOKEN_ENV: DASHBOARD})
    assert registry.by_token(DASHBOARD) is not None
    for lookup in (registry.get, registry.is_enabled):
        with pytest.raises(HubError) as excinfo:
            lookup("human")
        assert excinfo.value.code == HubErrorCode.NOT_FOUND
