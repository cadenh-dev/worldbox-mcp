"""Tests for `/api/family_tree`, `overlay.tree.service`, and `/tree/` static files."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fakes.client import FakeBridgeClient
from fakes.fake_bridge import make_app as make_fake_bridge_app
from fakes.fake_world import Actor, FakeWorld
from fakes.handlers.aigod_metaobjects import EXT_KEY
from starlette.applications import Starlette
from starlette.testclient import TestClient

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.container import ServiceContainer
from aigod.overlay.paths import overlay_static_root
from aigod.overlay.routes import make_routes
from aigod.overlay.sink import OverlayHub
from aigod.overlay.tokens import DASHBOARD_TOKEN_ENV, OVERLAY_TOKEN_ENV
from aigod.overlay.tree.route import make_family_tree_route
from aigod.overlay.tree.service import PRIORITY, provide

DASHBOARD_TOKEN = "dash-tree-token-01"
OVERLAY_TOKEN = "overlay-tree-token-01"


class CountingBridge:
    """Wrap a `BridgePort` and count calls by command name."""

    def __init__(self, inner: FakeBridgeClient) -> None:
        self.inner = inner
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((name, dict(args)))
        return await self.inner.call(name, args)

    async def health(self) -> dict[str, Any]:
        return await self.inner.health()


class FailingBridge:
    """Stub `BridgePort` that raises a configured exception."""

    def __init__(self, exc: Exception) -> None:
        self._exc = exc

    async def call(self, _name: str, _args: dict[str, Any]) -> dict[str, Any]:
        raise self._exc

    async def health(self) -> dict[str, Any]:
        return {"ok": True}


def _set_tokens(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(DASHBOARD_TOKEN_ENV, DASHBOARD_TOKEN)
    monkeypatch.setenv(OVERLAY_TOKEN_ENV, OVERLAY_TOKEN)


def _tree_app(
    bridge: Any,
    *,
    monotonic: Callable[[], float] | None = None,
    cache_ttl_s: float = 10.0,
) -> Starlette:
    kwargs: dict[str, Any] = {"cache_ttl_s": cache_ttl_s}
    if monotonic is not None:
        kwargs["monotonic"] = monotonic
    return Starlette(routes=[make_family_tree_route(bridge, **kwargs)])


def _setup_royal_parents(world: FakeWorld) -> tuple[int, int, int]:
    """Ensure kingdom 1 has a king with parents and living children."""
    kingdom = world.kingdom(1)
    assert kingdom is not None
    king_id = kingdom.king_actor_id
    assert king_id is not None

    next_id = max(actor.id for actor in world.actors) + 1
    p1 = Actor(
        id=next_id,
        name="Elder King",
        race="human",
        x=10,
        y=10,
        kingdom_id=1,
        city_id=kingdom.capital_city_id,
        alive=False,
    )
    p2 = Actor(
        id=next_id + 1,
        name="Elder Queen",
        race="human",
        x=12,
        y=10,
        kingdom_id=1,
        city_id=kingdom.capital_city_id,
        alive=False,
    )
    child = Actor(
        id=next_id + 2,
        name="Heir",
        race="human",
        x=14,
        y=10,
        kingdom_id=1,
        city_id=kingdom.capital_city_id,
        alive=True,
    )
    world.actors.extend([p1, p2, child])
    world.ext[EXT_KEY] = {
        "parents": {
            king_id: [p1.id, p2.id],
            child.id: [king_id],
        }
    }
    return kingdom.id, king_id, child.id


def test_actor_id_path_returns_nodes_edges_and_root_id(
    fake_world: FakeWorld,
    bridge: FakeBridgeClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_tokens(monkeypatch)
    _kingdom_id, king_id, child_id = _setup_royal_parents(fake_world)
    app = _tree_app(bridge)

    with TestClient(app) as client:
        resp = client.get(
            f"/api/family_tree?actor_id={king_id}&up=2&down=1",
            headers={"Authorization": f"Bearer {DASHBOARD_TOKEN}"},
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["root_id"] == king_id
    assert "kingdom_id" not in body
    ids = {node["actor_id"] for node in body["nodes"]}
    assert king_id in ids
    assert child_id in ids
    assert any(
        edge["parent_id"] == king_id and edge["child_id"] == child_id for edge in body["edges"]
    )


def test_kingdom_id_resolves_to_king(
    fake_world: FakeWorld,
    bridge: FakeBridgeClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_tokens(monkeypatch)
    kingdom_id, king_id, child_id = _setup_royal_parents(fake_world)
    app = _tree_app(bridge)

    with TestClient(app) as client:
        resp = client.get(
            f"/api/family_tree?kingdom_id={kingdom_id}",
            headers={"Authorization": f"Bearer {OVERLAY_TOKEN}"},
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["root_id"] == king_id
    assert body["kingdom_id"] == kingdom_id
    ids = {node["actor_id"] for node in body["nodes"]}
    assert king_id in ids
    assert child_id in ids


def test_kingdom_without_king_returns_404(
    fake_world: FakeWorld,
    bridge: FakeBridgeClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_tokens(monkeypatch)
    kingdom = fake_world.kingdom(1)
    assert kingdom is not None
    kingdom.king_actor_id = None
    app = _tree_app(bridge)

    with TestClient(app) as client:
        resp = client.get(
            "/api/family_tree?kingdom_id=1",
            headers={"Authorization": f"Bearer {DASHBOARD_TOKEN}"},
        )

    assert resp.status_code == 404
    body = resp.json()
    assert body["error"]["code"] == "NOT_FOUND"
    assert "no king" in body["error"]["message"]


def test_unknown_actor_and_unknown_kingdom_return_404(
    bridge: FakeBridgeClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_tokens(monkeypatch)
    app = _tree_app(bridge)

    with TestClient(app) as client:
        actor_resp = client.get(
            "/api/family_tree?actor_id=999999",
            headers={"Authorization": f"Bearer {DASHBOARD_TOKEN}"},
        )
        kingdom_resp = client.get(
            "/api/family_tree?kingdom_id=999999",
            headers={"Authorization": f"Bearer {DASHBOARD_TOKEN}"},
        )

    assert actor_resp.status_code == 404
    assert actor_resp.json()["error"]["code"] == "NOT_FOUND"
    assert kingdom_resp.status_code == 404
    assert kingdom_resp.json()["error"]["code"] == "NOT_FOUND"


@pytest.mark.parametrize(
    "query",
    [
        "",
        "actor_id=&kingdom_id=",
        "actor_id=1&kingdom_id=2",
        "actor_id=abc",
        "kingdom_id=1.5",
        "actor_id=-1",
        "kingdom_id=-5",
        "actor_id=1&up=-1",
        "actor_id=1&up=7",
        "actor_id=1&down=-1",
        "actor_id=1&down=5",
        "actor_id=1&up=abc",
        "actor_id=1&down=2.0",
    ],
)
def test_bad_or_out_of_range_query_params_return_400(
    bridge: FakeBridgeClient,
    monkeypatch: pytest.MonkeyPatch,
    query: str,
) -> None:
    _set_tokens(monkeypatch)
    app = _tree_app(bridge)

    with TestClient(app) as client:
        resp = client.get(
            f"/api/family_tree?{query}",
            headers={"Authorization": f"Bearer {DASHBOARD_TOKEN}"},
        )

    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "BAD_ARGS"


@pytest.mark.parametrize(
    ("exc", "expected_status", "expected_code"),
    [
        (
            HubError(HubErrorCode.BAD_ARGS, "up must be <= 6", {"bridge_code": "BAD_ARGS"}),
            400,
            "BAD_ARGS",
        ),
        (
            HubError(HubErrorCode.BAD_ARGS, "outside bounds", {"bridge_code": "OUT_OF_BOUNDS"}),
            400,
            "OUT_OF_BOUNDS",
        ),
        (
            HubError(HubErrorCode.BAD_ARGS, "actor 42 not found", {"bridge_code": "BAD_ARGS"}),
            404,
            "NOT_FOUND",
        ),
        (HubError(HubErrorCode.NOT_FOUND, "missing actor"), 404, "NOT_FOUND"),
        (
            HubError(HubErrorCode.BRIDGE_UNAVAILABLE, "connection refused"),
            503,
            "BRIDGE_UNAVAILABLE",
        ),
        (
            HubError(
                HubErrorCode.GAME_REJECTED, "no world loaded", {"bridge_code": "GAME_REJECTED"}
            ),
            502,
            "GAME_REJECTED",
        ),
        (
            HubError(HubErrorCode.INTERNAL, "crash", {"bridge_code": "GAME_CRASH"}),
            502,
            "GAME_CRASH",
        ),
    ],
)
def test_bridge_error_mapping(
    monkeypatch: pytest.MonkeyPatch,
    exc: HubError,
    expected_status: int,
    expected_code: str,
) -> None:
    _set_tokens(monkeypatch)
    app = _tree_app(FailingBridge(exc))

    with TestClient(app) as client:
        resp = client.get(
            "/api/family_tree?actor_id=1",
            headers={"Authorization": f"Bearer {DASHBOARD_TOKEN}"},
        )

    assert resp.status_code == expected_status
    body = resp.json()
    assert body["error"]["code"] == expected_code
    assert body["error"]["message"] == exc.message


def test_missing_bridge_port_returns_503(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_tokens(monkeypatch)
    app = _tree_app(None)

    with TestClient(app) as client:
        resp = client.get(
            "/api/family_tree?actor_id=1",
            headers={"Authorization": f"Bearer {OVERLAY_TOKEN}"},
        )

    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "BRIDGE_UNAVAILABLE"


def test_auth_rejects_missing_or_wrong_token_and_accepts_both_token_types(
    bridge: FakeBridgeClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_tokens(monkeypatch)
    app = _tree_app(bridge)

    with TestClient(app) as client:
        no_tok = client.get("/api/family_tree?actor_id=1")
        bad_bearer = client.get(
            "/api/family_tree?actor_id=1",
            headers={"Authorization": "Bearer wrong-token"},
        )
        bad_query = client.get("/api/family_tree?actor_id=1&token=wrong-token")
        non_bearer = client.get(
            f"/api/family_tree?actor_id=1&token={OVERLAY_TOKEN}",
            headers={"Authorization": "Basic abc"},
        )

        dash_bearer = client.get(
            "/api/family_tree?actor_id=1",
            headers={"Authorization": f"Bearer {DASHBOARD_TOKEN}"},
        )
        overlay_bearer = client.get(
            "/api/family_tree?actor_id=1",
            headers={"Authorization": f"Bearer {OVERLAY_TOKEN}"},
        )
        dash_query = client.get(f"/api/family_tree?actor_id=1&token={DASHBOARD_TOKEN}")
        overlay_query = client.get(f"/api/family_tree?actor_id=1&token={OVERLAY_TOKEN}")

    assert no_tok.status_code == 401
    assert no_tok.json()["error"]["code"] == "UNAUTHORIZED"
    assert bad_bearer.status_code == 401
    assert bad_query.status_code == 401
    assert non_bearer.status_code == 401

    assert dash_bearer.status_code == 200
    assert overlay_bearer.status_code == 200
    assert dash_query.status_code == 200
    assert overlay_query.status_code == 200


def test_cache_hit_within_10s_avoids_second_bridge_call(
    fake_world: FakeWorld,
    bridge: FakeBridgeClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_tokens(monkeypatch)
    kingdom_id, _king_id, _child_id = _setup_royal_parents(fake_world)
    counting = CountingBridge(bridge)
    now = [100.0]
    app = _tree_app(counting, monotonic=lambda: now[0], cache_ttl_s=10.0)

    with TestClient(app) as client:
        r1 = client.get(
            f"/api/family_tree?kingdom_id={kingdom_id}",
            headers={"Authorization": f"Bearer {DASHBOARD_TOKEN}"},
        )
        now[0] = 109.9
        r2 = client.get(
            f"/api/family_tree?kingdom_id={kingdom_id}&up=3&down=2",
            headers={"Authorization": f"Bearer {OVERLAY_TOKEN}"},
        )
        assert r1.status_code == 200
        assert r2.status_code == 200
        assert r2.json() == r1.json()
        assert len(counting.calls) == 2  # 1 meta_get + 1 family_tree

        # Expiry at 10 s triggers fresh bridge calls.
        now[0] = 110.0
        r3 = client.get(
            f"/api/family_tree?kingdom_id={kingdom_id}",
            headers={"Authorization": f"Bearer {DASHBOARD_TOKEN}"},
        )
        assert r3.status_code == 200
        assert len(counting.calls) == 4


def test_service_priority_and_static_tree_files(
    tmp_path: Path,
    fake_world: FakeWorld,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_tokens(monkeypatch)
    assert PRIORITY == 21

    container = ServiceContainer()
    routes = make_routes(
        OverlayHub(),
        static_root=overlay_static_root(),
        episodes_dir=tmp_path / "episodes",
    )
    container.set("http_routes", routes)
    fake_client = FakeBridgeClient(make_fake_bridge_app(fake_world))
    container.set("bridge_port", fake_client)
    provide(container, SimpleNamespace())  # type: ignore[arg-type]

    app = Starlette(routes=container.get("http_routes"))
    with TestClient(app) as client:
        index_resp = client.get("/tree/")
        tree_js = client.get("/tree/tree.js")
        layout_js = client.get("/tree/layout.js")
        tree_css = client.get("/tree/tree.css")
        api_resp = client.get(f"/api/family_tree?actor_id=1&token={OVERLAY_TOKEN}")

    assert index_resp.status_code == 200
    assert "tree.js" in index_resp.text
    assert tree_js.status_code == 200
    assert "layoutFamilyTree" in tree_js.text
    assert layout_js.status_code == 200
    assert "export function layoutFamilyTree" in layout_js.text
    assert tree_css.status_code == 200
    assert "transparent" in tree_css.text
    assert api_resp.status_code == 200
    assert api_resp.json()["root_id"] == 1
