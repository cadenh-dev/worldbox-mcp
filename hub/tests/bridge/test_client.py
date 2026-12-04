"""Bridge client: token file, BUSY retries, and error mapping."""

from __future__ import annotations

import logging
from pathlib import Path

import httpx
import pytest
import respx

from aigod.bridge import client as bridge_client
from aigod.bridge.client import HubBridgeClient
from aigod.contracts.config import HubConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.ports import BridgePort
from aigod.core import config as core_config

TOKEN_ENV = "AIGOD_H01_TOKEN"
TOKEN = "h01-fixture-token-9f3a"
URL = "http://127.0.0.1:8723"


def hub_config(tmp_path: Path, *, game_dir: str | None = None) -> HubConfig:
    game = str(tmp_path / "game") if game_dir is None else game_dir
    return HubConfig.model_validate(
        {
            "hub": {
                "host": "127.0.0.1",
                "port": 8730,
                "episodes_dir": str(tmp_path / "episodes"),
                "data_dir": str(tmp_path / "data"),
            },
            "bridge": {"url": URL, "token_env": TOKEN_ENV},
            "game": {"dir": game, "stats_db": str(tmp_path / "stats.s3db")},
            "events": {"poll_interval_s": 1.0},
            "snapshots": {"every_years": 25, "keep": 12, "pre_destructive": True},
            "obs": {"enabled": False, "url": "ws://127.0.0.1:4455", "password_env": "OBS_PASSWORD"},
            "tts": {"engine": "kokoro", "live_playback": False},
            "images": {"backend": "local_file"},
        }
    )


def _cfg(game_dir: Path, token: str = TOKEN) -> None:
    folder = game_dir / "BepInEx" / "config"
    folder.mkdir(parents=True, exist_ok=True)
    # BOM plus an INI section. This is a fixture, not the installed game file.
    payload = f"[Bridge]\ntoken = {token}\nenabled = true\n".encode()
    (folder / "WorldBoxBridge.cfg").write_bytes(b"\xef\xbb\xbf" + payload)


def _error(code: str, message: str = "no", **extra: object) -> dict:
    body: dict = {"code": code, "message": message, "command": "aigod_ping", "args": {}}
    body.update(extra)
    return {"ok": False, "error": body}


async def test_token_from_cfg_fixture_is_not_repr_or_logged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.delenv(TOKEN_ENV, raising=False)
    monkeypatch.delenv("WORLDBOX_MCP_TOKEN", raising=False)
    game = tmp_path / "game"
    _cfg(game)
    config = hub_config(tmp_path)
    caplog.set_level(logging.DEBUG)
    with respx.mock() as router:
        route = router.get(f"{URL}/health").mock(
            return_value=httpx.Response(
                200,
                json={
                    "ok": True,
                    "result": {
                        "ok": True,
                        "mod_version": "0.6.0",
                        "worldbox_version": "0.51.2",
                        "unity_version": "2022.3.60f1",
                        "tick": 7,
                    },
                    "tick": 8,
                },
            )
        )
        client = HubBridgeClient(config)
        try:
            assert isinstance(client, BridgePort)
            assert TOKEN not in repr(client)
            assert TOKEN not in str(client)
            assert TOKEN not in repr(client.__dict__)
            health = await client.health()
        finally:
            await client.aclose()
    assert health["mod_version"] == "0.6.0"
    assert health["ok"] is True
    assert route.calls[0].request.headers["authorization"] == f"Bearer {TOKEN}"
    assert TOKEN not in caplog.text


async def test_auto_without_a_steam_tree_raises_on_the_token_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(TOKEN_ENV, raising=False)
    monkeypatch.setattr(core_config, "game_dir_path", lambda *_args, **_kwargs: None)
    client = HubBridgeClient(hub_config(tmp_path, game_dir="auto"))
    try:
        with pytest.raises(HubError) as exc:
            await client.health()
    finally:
        await client.aclose()
    assert exc.value.code == HubErrorCode.NOT_FOUND
    assert exc.value.message == "WorldBox folder not found; set game.dir in hub.toml"
    assert TOKEN not in str(exc.value)


async def test_busy_retries_on_the_schedule(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(TOKEN_ENV, TOKEN)
    slept: list[float] = []

    async def fake_sleep(delay: float) -> None:
        slept.append(delay)

    monkeypatch.setattr(bridge_client.asyncio, "sleep", fake_sleep)
    busy = httpx.Response(503, json=_error("BUSY", "busy"))
    ok = httpx.Response(200, json={"ok": True, "result": {"pong": True}, "tick": 1})
    with respx.mock() as router:
        router.post(f"{URL}/cmd").mock(side_effect=[busy, busy, busy, ok])
        client = HubBridgeClient(hub_config(tmp_path))
        try:
            result = await client.call("aigod_ping", {})
        finally:
            await client.aclose()
    assert result == {"pong": True}
    assert slept == [0.2, 0.5, 1.0]


async def test_disabled_is_not_retried(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(TOKEN_ENV, TOKEN)
    slept: list[float] = []

    async def fake_sleep(delay: float) -> None:
        slept.append(delay)

    monkeypatch.setattr(bridge_client.asyncio, "sleep", fake_sleep)
    with respx.mock() as router:
        router.post(f"{URL}/cmd").mock(
            return_value=httpx.Response(503, json=_error("DISABLED", "disabled"))
        )
        client = HubBridgeClient(hub_config(tmp_path))
        try:
            with pytest.raises(HubError) as exc:
                await client.call("aigod_ping", {})
        finally:
            await client.aclose()
    assert slept == []
    assert exc.value.code == HubErrorCode.INTERNAL
    assert exc.value.detail["bridge_code"] == "DISABLED"


async def test_connection_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(TOKEN_ENV, TOKEN)
    with respx.mock() as router:
        router.get(f"{URL}/health").mock(side_effect=httpx.ConnectError("connection refused"))
        client = HubBridgeClient(hub_config(tmp_path))
        try:
            with pytest.raises(HubError) as exc:
                await client.health()
        finally:
            await client.aclose()
    assert exc.value.code == HubErrorCode.BRIDGE_UNAVAILABLE
    assert exc.value.detail == {"reason": "connect", "bridge_code": "BRIDGE_UNAVAILABLE"}
    assert "refused" in exc.value.message
    assert TOKEN not in str(exc.value)


@pytest.mark.parametrize(
    ("bridge_code", "status", "hub_code"),
    [
        ("GAME_REJECTED", 422, HubErrorCode.GAME_REJECTED),
        ("UNKNOWN_ASSET", 400, HubErrorCode.BAD_ARGS),
        ("BAD_ARGS", 400, HubErrorCode.BAD_ARGS),
        ("OUT_OF_BOUNDS", 400, HubErrorCode.BAD_ARGS),
        ("UNKNOWN_COMMAND", 404, HubErrorCode.INTERNAL),
        ("GAME_CRASH", 500, HubErrorCode.INTERNAL),
        ("UNAUTHORIZED", 401, HubErrorCode.INTERNAL),
        ("MAIN_THREAD_TIMEOUT", 504, HubErrorCode.INTERNAL),
    ],
)
async def test_error_mapping(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bridge_code: str,
    status: int,
    hub_code: HubErrorCode,
) -> None:
    monkeypatch.setenv(TOKEN_ENV, TOKEN)
    extra = {"did_you_mean": ["bless"]} if bridge_code == "UNKNOWN_ASSET" else {}
    message = f"failed {TOKEN}" if bridge_code == "GAME_REJECTED" else "failed"
    with respx.mock() as router:
        router.post(f"{URL}/cmd").mock(
            return_value=httpx.Response(status, json=_error(bridge_code, message, **extra))
        )
        client = HubBridgeClient(hub_config(tmp_path))
        try:
            with pytest.raises(HubError) as exc:
                await client.call("spawn", {"x": 1})
        finally:
            await client.aclose()
    assert exc.value.code == hub_code
    assert exc.value.detail["bridge_code"] == bridge_code
    assert TOKEN not in str(exc.value)
    if bridge_code == "UNKNOWN_ASSET":
        assert exc.value.detail["did_you_mean"] == ["bless"]
    else:
        assert "did_you_mean" not in exc.value.detail
    if bridge_code == "GAME_REJECTED":
        assert "[redacted]" in str(exc.value)


async def test_env_token_beats_the_cfg_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(TOKEN_ENV, "env-token")
    game = tmp_path / "game"
    _cfg(game, token="file-token")

    def forbid_game_dir(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("game.dir should not be resolved when the env token is set")

    monkeypatch.setattr(bridge_client, "require_game_dir", forbid_game_dir)
    with respx.mock() as router:
        route = router.get(f"{URL}/health").mock(
            return_value=httpx.Response(
                200,
                json={"ok": True, "result": {"mod_version": "1"}, "tick": 1},
            )
        )
        client = HubBridgeClient(hub_config(tmp_path))
        try:
            await client.health()
        finally:
            await client.aclose()
    assert route.calls[0].request.headers["authorization"] == "Bearer env-token"


async def test_busy_gives_up_after_four_attempts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(TOKEN_ENV, TOKEN)
    slept: list[float] = []

    async def fake_sleep(delay: float) -> None:
        slept.append(delay)

    monkeypatch.setattr(bridge_client.asyncio, "sleep", fake_sleep)
    busy = httpx.Response(503, json=_error("BUSY", "busy"))
    with respx.mock() as router:
        route = router.post(f"{URL}/cmd").mock(side_effect=[busy, busy, busy, busy])
        client = HubBridgeClient(hub_config(tmp_path))
        try:
            with pytest.raises(HubError) as exc:
                await client.call("aigod_ping", {})
        finally:
            await client.aclose()
    assert len(route.calls) == 4
    assert slept == [0.2, 0.5, 1.0]
    assert exc.value.detail["bridge_code"] == "BUSY"


async def test_read_timeout_says_the_command_may_have_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(TOKEN_ENV, TOKEN)
    with respx.mock() as router:
        router.post(f"{URL}/cmd").mock(side_effect=httpx.ReadTimeout("read timed out"))
        client = HubBridgeClient(hub_config(tmp_path))
        try:
            with pytest.raises(HubError) as exc:
                await client.call("spawn", {})
        finally:
            await client.aclose()
    assert exc.value.code == HubErrorCode.BRIDGE_UNAVAILABLE
    assert exc.value.detail == {"reason": "timeout", "bridge_code": "BRIDGE_UNAVAILABLE"}
    assert "read timeout may mean the command ran" in exc.value.message


async def test_protocol_error_uses_protocol_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(TOKEN_ENV, TOKEN)
    with respx.mock() as router:
        router.get(f"{URL}/health").mock(side_effect=httpx.RemoteProtocolError("bad http"))
        client = HubBridgeClient(hub_config(tmp_path))
        try:
            with pytest.raises(HubError) as exc:
                await client.health()
        finally:
            await client.aclose()
    assert exc.value.detail["reason"] == "protocol"
    assert exc.value.detail["bridge_code"] == "BRIDGE_UNAVAILABLE"
    assert "could not be read" in exc.value.message


async def test_non_json_body(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(TOKEN_ENV, TOKEN)
    with respx.mock() as router:
        router.post(f"{URL}/cmd").mock(return_value=httpx.Response(200, text="nope"))
        client = HubBridgeClient(hub_config(tmp_path))
        try:
            with pytest.raises(HubError) as exc:
                await client.call("aigod_ping", {})
        finally:
            await client.aclose()
    assert exc.value.code == HubErrorCode.INTERNAL
    assert "non-JSON" in exc.value.message


async def test_cfg_without_a_bridge_section(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(TOKEN_ENV, raising=False)
    game = tmp_path / "game"
    folder = game / "BepInEx" / "config"
    folder.mkdir(parents=True)
    (folder / "WorldBoxBridge.cfg").write_text("[Other]\nname = x\n", encoding="utf-8")
    client = HubBridgeClient(hub_config(tmp_path))
    try:
        with pytest.raises(HubError) as exc:
            await client.health()
    finally:
        await client.aclose()
    assert exc.value.code == HubErrorCode.NOT_FOUND
    assert "Bridge" in exc.value.message


async def test_unauthorized_rereads_the_cfg_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(TOKEN_ENV, raising=False)
    game = tmp_path / "game"
    _cfg(game, token="token-a")
    refreshed = "token-b"

    def respond(request: httpx.Request) -> httpx.Response:
        if request.headers["authorization"] == "Bearer token-a":
            _cfg(game, token=refreshed)
            return httpx.Response(401, json=_error("UNAUTHORIZED", "no"))
        return httpx.Response(200, json={"ok": True, "result": {"mod_version": "0.6.0"}, "tick": 1})

    with respx.mock() as router:
        route = router.get(f"{URL}/health").mock(side_effect=respond)
        client = HubBridgeClient(hub_config(tmp_path))
        try:
            health = await client.health()
        finally:
            await client.aclose()
    assert health["mod_version"] == "0.6.0"
    assert [call.request.headers["authorization"] for call in route.calls] == [
        "Bearer token-a",
        "Bearer token-b",
    ]


async def test_game_crash_keeps_exception_text_and_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(TOKEN_ENV, TOKEN)
    body = _error(
        "GAME_CRASH",
        f"crash {TOKEN}",
        command="spawn",
        exception={"type": "System.Exception", "message": f"broke {TOKEN}", "stack_top": "at x"},
    )
    with respx.mock() as router:
        router.post(f"{URL}/cmd").mock(return_value=httpx.Response(500, json=body))
        client = HubBridgeClient(hub_config(tmp_path))
        try:
            with pytest.raises(HubError) as exc:
                await client.call("spawn", {})
        finally:
            await client.aclose()
    assert exc.value.code == HubErrorCode.INTERNAL
    assert exc.value.detail["command"] == "spawn"
    assert exc.value.detail["exception"] == "broke [redacted]"
    assert TOKEN not in str(exc.value)
    assert TOKEN not in str(exc.value.detail)
