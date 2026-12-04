"""HubError carries a code, a message, and a detail dict."""

from __future__ import annotations

import copy
import pickle

import pytest

from aigod.contracts.errors import HubError, HubErrorCode


def test_error_fields() -> None:
    error = HubError(HubErrorCode.INSUFFICIENT_MANA, "short", {"bridge_code": "GAME_REJECTED"})
    assert error.code is HubErrorCode.INSUFFICIENT_MANA
    assert error.message == "short"
    assert error.detail["bridge_code"] == "GAME_REJECTED"
    assert str(error) == "INSUFFICIENT_MANA: short"


def test_code_accepts_the_contract_string() -> None:
    error = HubError("NOT_FOUND", "missing")
    assert error.code is HubErrorCode.NOT_FOUND
    assert error.detail == {}


def test_error_survives_pickle_and_copy() -> None:
    error = HubError(HubErrorCode.COOLDOWN, "wait", {"bridge_code": "GAME_REJECTED"})
    assert error.args == (error.code, error.message, error.detail)
    for clone in (copy.copy(error), pickle.loads(pickle.dumps(error))):
        assert clone.code is HubErrorCode.COOLDOWN
        assert clone.message == "wait"
        assert clone.detail == {"bridge_code": "GAME_REJECTED"}
        assert str(clone) == "COOLDOWN: wait"


def test_unknown_code_and_bad_detail_are_rejected() -> None:
    with pytest.raises(ValueError):
        HubError("NOPE", "x")
    with pytest.raises(TypeError):
        HubError(HubErrorCode.INTERNAL, "x", detail=["nope"])  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        HubError(HubErrorCode.INTERNAL, "")
