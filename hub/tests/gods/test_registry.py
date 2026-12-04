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
