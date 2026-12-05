"""Contract tests for o06 dashboard additions (`ApiGod.enabled`, `ApiTimeRequest`)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from aigod.contracts.api import ApiGod, ApiTimeRequest, ApiTimeRequests


def test_api_god_enabled_defaults_true_and_accepts_false() -> None:
    defaulted = ApiGod.model_validate(
        {
            "god_id": "ignis",
            "name": "Ignis",
            "role": "god",
            "color_hex": "#E8572A",
            "mana": 50,
            "mana_max": 300,
        }
    )
    assert defaulted.enabled is True

    disabled = ApiGod.model_validate(
        {
            "god_id": "ignis",
            "name": "Ignis",
            "role": "god",
            "color_hex": "#E8572A",
            "mana": 0,
            "mana_max": 300,
            "enabled": False,
        }
    )
    assert disabled.enabled is False


def test_api_time_request_and_list_validate() -> None:
    payload = {
        "requests": [
            {
                "request_id": "req-1",
                "god_id": "ignis",
                "action": "speed",
                "speed_id": "x5",
                "reason": "war broke out",
                "wall_time": "2026-12-04T12:00:00Z",
            },
            {
                "request_id": "req-2",
                "god_id": "mira",
                "action": "pause",
                "wall_time": "2026-12-04T12:01:00Z",
            },
        ]
    }
    parsed = ApiTimeRequests.model_validate(payload)
    assert len(parsed.requests) == 2
    assert parsed.requests[0].action == "speed"
    assert parsed.requests[0].speed_id == "x5"
    assert parsed.requests[1].reason is None


@pytest.mark.parametrize(
    "bad",
    [
        {
            "request_id": "",
            "god_id": "ignis",
            "action": "pause",
            "wall_time": "2026-12-04T12:00:00Z",
        },
        {
            "request_id": "req-1",
            "god_id": "ignis",
            "action": "set_speed",
            "speed_id": "x5",
            "wall_time": "2026-12-04T12:00:00Z",
        },
        {
            "request_id": "req-1",
            "god_id": "ignis",
            "action": "pause",
            "extra": 1,
            "wall_time": "2026-12-04T12:00:00Z",
        },
    ],
)
def test_api_time_request_rejects_invalid(bad: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        ApiTimeRequest.model_validate(bad)
