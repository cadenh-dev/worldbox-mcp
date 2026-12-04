"""h07 timectl fixtures: a factory that builds a hub app over the fake bridge."""

from __future__ import annotations

import pytest
from timectl_support import build_hub


@pytest.fixture
def make_hub(tmp_path, monkeypatch):
    """`make_hub(bridge, turns=..., gods_toml=...) -> HubApp` with a FixedClock."""

    def factory(bridge, **kwargs):
        return build_hub(tmp_path, monkeypatch, bridge, **kwargs)

    return factory
