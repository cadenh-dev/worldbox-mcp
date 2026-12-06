"""Tests for fakehub replay waiting, looping, god_state synthesis, and CLI output."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from aigod.contracts.config import HubConfig
from aigod.contracts.overlay import (
    GodStateMessage,
    OverlayMessage,
    SpeakStartMessage,
    SubtitleMessage,
)
from aigod.contracts.studio import CharacterSheet
from aigod.overlay import fakehub
from aigod.overlay.replay import Scheduled, load_replay, play
from aigod.overlay.tokens import OVERLAY_TOKEN_ENV

FIXTURE = Path(__file__).parent / "fixtures" / "replay.jsonl"
TOKEN = "fakehub-test-token"


def _config(tmp_path: Path) -> HubConfig:
    return HubConfig.model_validate(
        {
            "hub": {
                "host": "127.0.0.1",
                "port": 8730,
                "episodes_dir": str(tmp_path / "episodes"),
                "data_dir": str(tmp_path / "data"),
            },
            "bridge": {"url": "http://127.0.0.1:8723", "token_env": "AIGOD_TEST_BRIDGE"},
            "game": {"dir": str(tmp_path / "game"), "stats_db": str(tmp_path / "stats.s3db")},
            "events": {"poll_interval_s": 1.0},
            "snapshots": {"every_years": 25, "keep": 12, "pre_destructive": True},
            "obs": {"enabled": False, "url": "ws://127.0.0.1:4455", "password_env": "OBS_PASSWORD"},
            "tts": {"engine": "kokoro", "live_playback": False},
            "images": {"backend": "local_file"},
        }
    )


def test_fake_app_waits_for_page_and_streams_synthesized_god_state_and_replay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(OVERLAY_TOKEN_ENV, TOKEN)
    schedule = load_replay(FIXTURE)
    app = fakehub.build_fake_app(_config(tmp_path), schedule=schedule, speed=1000.0)
    with TestClient(app) as client:
        # Even after a short wait before connecting, no replay messages are missed.
        time.sleep(0.05)
        with client.websocket_connect("/ws") as socket:
            socket.send_json({"type": "hello", "page": "overlay", "token": TOKEN})
            received = [socket.receive_json() for _ in range(1 + len(schedule))]

    assert received[0]["type"] == "god_state"
    assert [(god["god_id"], god["role"]) for god in received[0]["gods"]] == [
        ("ignis", "god"),
        ("mira", "god"),
    ]
    assert [msg["type"] for msg in received[1:]] == [item.message.root.type for item in schedule]


def test_fake_app_loop_repeats_replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(OVERLAY_TOKEN_ENV, TOKEN)
    schedule = [
        Scheduled(
            at_s=0.0,
            order=0,
            message=OverlayMessage(SubtitleMessage(type="subtitle", text="ping", duration_s=1.0)),
        )
    ]
    app = fakehub.build_fake_app(_config(tmp_path), schedule=schedule, speed=100.0, loop=True)
    with TestClient(app) as client, client.websocket_connect("/ws") as socket:
        socket.send_json({"type": "hello", "page": "overlay", "token": TOKEN})
        first = socket.receive_json()
        second = socket.receive_json()
    assert first["type"] == "subtitle"
    assert second["type"] == "subtitle"


def test_synthesize_god_state_prefers_character_sheets_and_portraits(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    ignis_dir = data_dir / "gods" / "ignis"
    portraits = ignis_dir / "portraits"
    portraits.mkdir(parents=True)
    (portraits / "neutral.png").write_bytes(b"png")
    sheet = CharacterSheet(
        god_id="ignis",
        name="Ignis Prime",
        title="Architect of Ash",
        domain="fire",
        personality="proud",
        appearance_prompt="ember",
        color_hex="#E8572A",
        voice={"engine": "kokoro", "voice_id": "am_adam"},
        catchphrases=[],
        portraits={"neutral": "portraits/neutral.png"},
        created_with={"image_backend": "local_file", "model": "none"},
        version=1,
    )
    (ignis_dir / "character.json").write_text(sheet.model_dump_json(), encoding="utf-8")

    schedule = [
        Scheduled(
            at_s=0.0,
            order=0,
            message=OverlayMessage(
                SpeakStartMessage(
                    type="speak_start",
                    cue_id="c1",
                    god_id="mira",
                    text="Hello",
                    emotion="neutral",
                    duration_s=1.0,
                )
            ),
        )
    ]
    message = fakehub.synthesize_god_state(data_dir, schedule)
    assert message is not None
    assert isinstance(message.root, GodStateMessage)
    by_id = {god.god_id: god for god in message.root.gods}
    assert set(by_id) == {"ignis", "mira"}
    assert by_id["ignis"].name == "Ignis Prime"
    assert by_id["ignis"].role == "god"
    assert by_id["ignis"].title == "Architect of Ash"
    assert by_id["ignis"].portrait_urls == {"neutral": "/portraits/ignis/neutral.png"}
    assert by_id["mira"].name == "Mira"
    assert by_id["mira"].role == "god"
    assert by_id["mira"].title is None


async def test_play_orders_items_and_scales_delay_by_speed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sleeps: list[float] = []
    now = 100.0

    def fake_monotonic() -> float:
        return now

    async def fake_sleep(delay: float) -> None:
        nonlocal now
        sleeps.append(delay)
        now += delay

    monkeypatch.setattr("aigod.overlay.replay.time.monotonic", fake_monotonic)
    monkeypatch.setattr("aigod.overlay.replay.asyncio.sleep", fake_sleep)

    sent: list[str] = []

    class Sink:
        async def send(self, message: OverlayMessage) -> None:
            assert isinstance(message.root, SubtitleMessage)
            sent.append(message.root.text)

    items = [
        Scheduled(
            at_s=12.0,
            order=1,
            message=OverlayMessage(SubtitleMessage(type="subtitle", text="second", duration_s=1.0)),
        ),
        Scheduled(
            at_s=10.0,
            order=0,
            message=OverlayMessage(SubtitleMessage(type="subtitle", text="first", duration_s=1.0)),
        ),
        Scheduled(
            at_s=12.0,
            order=2,
            message=OverlayMessage(SubtitleMessage(type="subtitle", text="third", duration_s=1.0)),
        ),
    ]
    await play(Sink(), items, speed=4.0)
    assert sent == ["first", "second", "third"]
    assert sleeps == [pytest.approx(0.5)]


def test_serve_fake_hub_prints_url_and_warns_without_tokens(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls: list[dict[str, object]] = []

    def fake_run(app, **kwargs) -> None:
        calls.append({"app": app, **kwargs})

    monkeypatch.setattr("uvicorn.run", fake_run)
    fakehub.serve_fake_hub(_config(tmp_path), None, 1.0, environ={})
    captured = capsys.readouterr()
    assert "http://127.0.0.1:8730/overlay/" in captured.out
    assert "AIGOD_OVERLAY_TOKEN" in captured.err
    assert len(calls) == 1
    assert calls[0]["access_log"] is False

    fakehub.serve_fake_hub(_config(tmp_path), None, 1.0, environ={OVERLAY_TOKEN_ENV: "secret-val"})
    captured2 = capsys.readouterr()
    assert "secret-val" not in captured2.out
    assert "secret-val" not in captured2.err
    assert captured2.err == ""


def test_fake_app_does_not_override_replayed_god_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(OVERLAY_TOKEN_ENV, TOKEN)
    cfg = _config(tmp_path)
    # Even with a character sheet on disk, the replayed god_state must win.
    ignis_dir = Path(cfg.hub.data_dir) / "gods" / "ignis"
    ignis_dir.mkdir(parents=True)
    sheet = CharacterSheet(
        god_id="ignis",
        name="Synthesized Ignis",
        title="Should Not Appear",
        domain="fire",
        personality="proud",
        appearance_prompt="ember",
        color_hex="#E8572A",
        voice={"engine": "kokoro", "voice_id": "am_adam"},
        catchphrases=[],
        portraits={},
        created_with={"image_backend": "local_file", "model": "none"},
        version=1,
    )
    (ignis_dir / "character.json").write_text(sheet.model_dump_json(), encoding="utf-8")

    import json

    god_state_line = json.dumps(
        {
            "type": "god_state",
            "rec_time": 0.0,
            "gods": [
                {
                    "god_id": "ignis",
                    "name": "Replayed Ignis",
                    "title": "Lord of Embers",
                    "color_hex": "#E8572A",
                    "mana": 145,
                    "mana_max": 300,
                    "patron_kingdom_id": 1,
                    "patron_kingdom_name": "Aletalda",
                    "portrait_urls": {},
                    "cooldowns": {"major": 18},
                    "recent_actions": [{"tool": "cast", "ok": True, "year": 141, "cost": 50}],
                }
            ],
        }
    )
    cue_line = json.dumps(
        {
            "cue_id": "c1",
            "kind": "speech",
            "start_rec": 0.5,
            "end_rec": 1.5,
            "god_id": "ignis",
            "text": "Burn.",
            "emotion": "angry",
            "params": {},
        }
    )
    replay_path = tmp_path / "with_god_state.jsonl"
    replay_path.write_text(f"{god_state_line}\n{cue_line}\n", encoding="utf-8")
    schedule = load_replay(replay_path)
    app = fakehub.build_fake_app(cfg, schedule=schedule, speed=1000.0)
    with TestClient(app) as client, client.websocket_connect("/ws") as socket:
        socket.send_json({"type": "hello", "page": "overlay", "token": TOKEN})
        received = [socket.receive_json() for _ in range(len(schedule))]

    assert [msg["type"] for msg in received] == ["god_state", "speak_start", "speak_end"]
    assert received[0]["gods"][0]["name"] == "Replayed Ignis"
    assert received[0]["gods"][0]["patron_kingdom_name"] == "Aletalda"
    assert received[0]["gods"][0]["cooldowns"] == {"major": 18}
    assert received[0]["gods"][0]["recent_actions"][0]["tool"] == "cast"


def test_plain_fake_app_streams_initial_god_state_then_sample_thought(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(OVERLAY_TOKEN_ENV, TOKEN)
    cfg = _config(tmp_path)
    ignis_dir = Path(cfg.hub.data_dir) / "gods" / "ignis"
    ignis_dir.mkdir(parents=True)
    sheet = CharacterSheet(
        god_id="ignis",
        name="Ignis",
        title="Architect of Ash",
        domain="fire",
        personality="proud",
        appearance_prompt="ember",
        color_hex="#E8572A",
        voice={"engine": "kokoro", "voice_id": "am_adam"},
        catchphrases=[],
        portraits={},
        created_with={"image_backend": "local_file", "model": "none"},
        version=1,
    )
    (ignis_dir / "character.json").write_text(sheet.model_dump_json(), encoding="utf-8")

    app = fakehub.build_fake_app(cfg, schedule=None, speed=1000.0)
    with TestClient(app) as client, client.websocket_connect("/ws") as socket:
        socket.send_json({"type": "hello", "page": "overlay", "token": TOKEN})
        first = socket.receive_json()
        second = socket.receive_json()

    assert first["type"] == "god_state"
    assert first["gods"][0]["thought"] is None
    assert second["type"] == "god_state"
    thought = second["gods"][0]["thought"]
    assert thought is not None
    assert thought["seq"] >= 1
    assert thought["text"].strip() != ""
