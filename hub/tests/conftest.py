"""Shared pytest fixtures for the hub test suite."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from fakes.client import FakeBridgeClient
from fakes.fake_bridge import make_app
from fakes.fake_world import FakeWorld
from fakes.world_fixture import make_world
from starlette.applications import Starlette

HUB_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = HUB_DIR.parent
CONFIG_DIR = REPO_ROOT / "config"


@pytest.fixture
def hub_dir() -> Path:
    """Path to the `hub` project folder."""
    return HUB_DIR


@pytest.fixture
def repo_root() -> Path:
    """Path to the repository root."""
    return REPO_ROOT


@pytest.fixture
def config_dir() -> Path:
    """Path to the committed `config` folder."""
    return CONFIG_DIR


@pytest.fixture
def fake_world() -> FakeWorld:
    """The deterministic fixture world: 4 kingdoms, 8 cities, 40 actors, 1 war.

    Chronicle seqs run 1..4. No `aigod_world_loaded` event: this world already
    existed before the test started. One appears per load or generate.
    """
    return make_world(seed=1)


@pytest.fixture
def empty_world() -> FakeWorld:
    """A world with no kingdoms, cities or actors: the state after generate_world."""
    world = FakeWorld()
    return world


@pytest.fixture
def fake_bridge_app(fake_world: FakeWorld) -> Starlette:
    """The fake bridge ASGI app for `fake_world`, with the default test token."""
    return make_app(fake_world)


@pytest.fixture
async def bridge(fake_bridge_app: Any) -> AsyncIterator[FakeBridgeClient]:
    """A `BridgePort` over the fake bridge app. Set `bridge.token` for auth tests."""
    client = FakeBridgeClient(fake_bridge_app)
    try:
        yield client
    finally:
        await client.aclose()
