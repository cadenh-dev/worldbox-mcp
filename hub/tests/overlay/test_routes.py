"""Websocket auth, broadcast, media HTTP, and the component list."""

from __future__ import annotations

from pathlib import Path

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from aigod.contracts.overlay import (
    ClearMessage,
    GodStateMessage,
    OverlayGod,
    OverlayMessage,
    OverlayPage,
    SubtitleMessage,
)
from aigod.overlay.paths import overlay_static_root
from aigod.overlay.routes import UNAUTHORIZED_CLOSE, make_routes
from aigod.overlay.sink import OverlayHub
from aigod.overlay.tokens import DASHBOARD_TOKEN_ENV, OVERLAY_TOKEN_ENV, accepted_token

EPISODE = "20261203-194000-demo"
OVERLAY_TOKEN = "overlay-token-o01"
DASHBOARD_TOKEN = "dashboard-token-o01"


def _episodes(tmp_path: Path) -> Path:
    episodes = tmp_path / "episodes"
    ep = episodes / EPISODE
    (ep / "audio").mkdir(parents=True)
    (ep / "images").mkdir(parents=True)
    (ep / "exports").mkdir(parents=True)
    (ep / "audio" / "hello.txt").write_text("hello", encoding="utf-8")
    (ep / "images" / "thumb.png").write_bytes(b"png")
    (ep / "exports" / "highlights.json").write_text("[]", encoding="utf-8")
    (ep / "episode.json").write_text("{}", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("secret", encoding="utf-8")
    return episodes


def _app(
    tmp_path: Path,
    hub: OverlayHub | None = None,
    *,
    data_dir: Path | None = None,
    hello_timeout_s: float = 10.0,
) -> tuple[OverlayHub, Starlette]:
    sink = hub or OverlayHub()
    app = Starlette(
        routes=make_routes(
            sink,
            static_root=overlay_static_root(),
            episodes_dir=_episodes(tmp_path),
            data_dir=data_dir,
            hello_timeout_s=hello_timeout_s,
        )
    )
    return sink, app


def _hello(page: str, token: str) -> dict[str, str]:
    return {"type": "hello", "page": page, "token": token}


def _god_state() -> OverlayMessage:
    return OverlayMessage(
        GodStateMessage(
            type="god_state",
            gods=[
                OverlayGod(
                    god_id="ignis",
                    name="Ignis",
                    color_hex="#E8572A",
                    mana=10,
                    mana_max=300,
                    patron_kingdom_id=4,
                    portrait_urls={},
                )
            ],
        )
    )


def test_token_match_does_not_accept_a_different_length(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(OVERLAY_TOKEN_ENV, f"  {OVERLAY_TOKEN}  ")
    monkeypatch.delenv(DASHBOARD_TOKEN_ENV, raising=False)
    assert accepted_token(OVERLAY_TOKEN)
    assert accepted_token(OVERLAY_TOKEN, OverlayPage.tree)
    assert not accepted_token(OVERLAY_TOKEN, OverlayPage.dashboard)
    assert not accepted_token("nope")
    assert not accepted_token(OVERLAY_TOKEN + "x")


@pytest.mark.parametrize(
    "payload",
    [
        {"type": "hello", "page": "overlay", "token": "wrong-token"},
        {"type": "hello", "page": "overlay"},
        {"type": "hello", "page": "overlay", "token": ""},
        {"type": "hello", "page": "overlay", "token": "   "},
    ],
)
def test_bad_token_is_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, payload: dict[str, object]
) -> None:
    monkeypatch.setenv(OVERLAY_TOKEN_ENV, OVERLAY_TOKEN)
    monkeypatch.setenv(DASHBOARD_TOKEN_ENV, DASHBOARD_TOKEN)
    _sink, app = _app(tmp_path)
    with TestClient(app) as client, client.websocket_connect("/ws") as socket:
        socket.send_json(payload)
        with pytest.raises(WebSocketDisconnect) as caught:
            socket.receive_json()
        assert caught.value.code == UNAUTHORIZED_CLOSE


def test_overlay_token_is_rejected_for_dashboard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(OVERLAY_TOKEN_ENV, OVERLAY_TOKEN)
    monkeypatch.setenv(DASHBOARD_TOKEN_ENV, DASHBOARD_TOKEN)
    _sink, app = _app(tmp_path)
    with TestClient(app) as client, client.websocket_connect("/ws") as socket:
        socket.send_json(_hello("dashboard", OVERLAY_TOKEN))
        with pytest.raises(WebSocketDisconnect) as caught:
            socket.receive_json()
        assert caught.value.code == UNAUTHORIZED_CLOSE


def test_hello_timeout_is_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(OVERLAY_TOKEN_ENV, OVERLAY_TOKEN)
    _sink, app = _app(tmp_path, hello_timeout_s=0.05)
    with TestClient(app) as client, client.websocket_connect("/ws") as socket:
        with pytest.raises(WebSocketDisconnect) as caught:
            socket.receive_json()
        assert caught.value.code == UNAUTHORIZED_CLOSE


def test_non_hello_is_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(OVERLAY_TOKEN_ENV, OVERLAY_TOKEN)
    _sink, app = _app(tmp_path)
    with TestClient(app) as client, client.websocket_connect("/ws") as socket:
        socket.send_text("not-json")
        with pytest.raises(WebSocketDisconnect) as caught:
            socket.receive_json()
        assert caught.value.code == UNAUTHORIZED_CLOSE


@pytest.mark.parametrize(
    ("page", "token"),
    [
        ("overlay", OVERLAY_TOKEN),
        ("tree", OVERLAY_TOKEN),
        ("overlay", DASHBOARD_TOKEN),
        ("tree", DASHBOARD_TOKEN),
        ("dashboard", DASHBOARD_TOKEN),
    ],
)
def test_either_token_can_hello(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, page: str, token: str
) -> None:
    monkeypatch.setenv(OVERLAY_TOKEN_ENV, OVERLAY_TOKEN)
    monkeypatch.setenv(DASHBOARD_TOKEN_ENV, DASHBOARD_TOKEN)
    hub, app = _app(tmp_path)
    with TestClient(app) as client:
        client.portal.call(hub.send, _god_state())
        with client.websocket_connect("/ws") as socket:
            socket.send_json(_hello(page, token))
            assert socket.receive_json()["type"] == "god_state"


def test_broadcast_by_page_and_replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(OVERLAY_TOKEN_ENV, OVERLAY_TOKEN)
    monkeypatch.setenv(DASHBOARD_TOKEN_ENV, DASHBOARD_TOKEN)
    hub, app = _app(tmp_path)
    subtitle = OverlayMessage(SubtitleMessage(type="subtitle", text="Hello there", duration_s=1.5))
    clear = OverlayMessage(ClearMessage(type="clear", what="all"))
    with TestClient(app) as client:
        with (
            client.websocket_connect("/ws") as overlay,
            client.websocket_connect("/ws") as dashboard,
        ):
            overlay.send_json(_hello("overlay", OVERLAY_TOKEN))
            dashboard.send_json(_hello("dashboard", DASHBOARD_TOKEN))
            client.portal.call(hub.wait_for_pages, 2)
            client.portal.call(hub.broadcast, subtitle, OverlayPage.overlay)
            client.portal.call(hub.send, clear)
            assert overlay.receive_json()["type"] == "subtitle"
            assert dashboard.receive_json()["type"] == "clear"
            assert overlay.receive_json()["type"] == "clear"
        client.portal.call(hub.send, _god_state())
        with client.websocket_connect("/ws") as late:
            late.send_json(_hello("tree", OVERLAY_TOKEN))
            replay = late.receive_json()
        assert replay["type"] == "god_state"
        assert replay["gods"][0]["name"] == "Ignis"


@pytest.mark.parametrize(
    "relative",
    [
        "audio/../../secret.txt",
        "audio/%2e%2e/%2e%2e/secret.txt",
        "audio/..%5C..%5Csecret.txt",
        "..%5C..%5Csecret.txt",
        "C:%5CWindows%5Cwin.ini",
        "C:/Windows/win.ini",
        "%5C%5Cserver%5Cshare%5Csecret.txt",
        "/etc/passwd",
    ],
)
def test_media_http_blocks_traversal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, relative: str
) -> None:
    monkeypatch.setenv(OVERLAY_TOKEN_ENV, OVERLAY_TOKEN)
    _sink, app = _app(tmp_path)
    with TestClient(app) as client:
        response = client.get(f"/media/{EPISODE}/{relative}")
    assert response.status_code == 404
    assert response.content != b"secret"


def test_media_http_reads_a_file_inside_the_episode(tmp_path: Path) -> None:
    _sink, app = _app(tmp_path)
    with TestClient(app) as client:
        response = client.get(f"/media/{EPISODE}/audio/hello.txt")
        image = client.get(f"/media/{EPISODE}/images/thumb.png")
        export = client.get(f"/media/{EPISODE}/exports/highlights.json")
        episode_meta = client.get(f"/media/{EPISODE}/episode.json")
        missing = client.get(f"/media/{EPISODE}/audio/missing.txt")
        bad_id = client.get("/media/not-an-episode/audio/hello.txt")
    assert response.status_code == 200
    assert response.text == "hello"
    assert image.status_code == 200
    assert export.status_code == 200
    assert episode_meta.status_code == 404
    assert missing.status_code == 404
    assert bad_id.status_code == 404


def test_portrait_routes_mounted_when_data_dir_is_given(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    portraits = data_dir / "gods" / "ignis" / "portraits"
    portraits.mkdir(parents=True)
    (portraits / "neutral.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    _sink, app = _app(tmp_path, data_dir=data_dir)
    with TestClient(app) as client:
        found = client.get("/portraits/ignis/neutral.png")
        missing = client.get("/portraits/ignis/angry.png")
    assert found.status_code == 200
    assert missing.status_code == 404


def test_component_list_and_overlay_page(tmp_path: Path) -> None:
    root = tmp_path / "static"
    for name in ("overlay", "dashboard", "tree", "shared"):
        (root / name).mkdir(parents=True)
    components = root / "overlay" / "components"
    components.mkdir()
    (components / "heads.js").write_text("export function mount() {}\n", encoding="utf-8")
    (components / "heads.css").write_text("div{}\n", encoding="utf-8")
    (components / "notes.txt").write_text("no\n", encoding="utf-8")
    (root / "overlay" / "index.html").write_text("<div id='heads'></div>\n", encoding="utf-8")
    app = Starlette(
        routes=make_routes(OverlayHub(), static_root=root, episodes_dir=tmp_path / "episodes")
    )
    with TestClient(app) as client:
        listed = client.get("/overlay/components/")
        script = client.get("/overlay/components/heads.js")
        page = client.get("/overlay/index.html")
    assert listed.status_code == 200
    assert listed.json() == ["heads.js"]
    assert "mount" in script.text
    assert "heads" in page.text

    real = Starlette(
        routes=make_routes(
            OverlayHub(),
            static_root=overlay_static_root(),
            episodes_dir=tmp_path / "episodes",
        )
    )
    with TestClient(real) as client:
        css = client.get("/overlay/overlay.css")
        shared = client.get("/shared/ws.js")
        html = client.get("/overlay/index.html")
    assert css.status_code == 200
    assert "transparent" in css.text
    assert "1920px" in css.text
    assert shared.status_code == 200
    assert "function connect" in shared.text
    assert 'id="captions"' in html.text
    assert 'id="charts"' in html.text
