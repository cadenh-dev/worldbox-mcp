"""Event forwarding and god_state, with the ports present and absent."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from aigod.contracts.config import HubConfig
from aigod.contracts.events import Event
from aigod.contracts.overlay import EventMessage, GodStateMessage, OverlayMessage
from aigod.contracts.ports import OverlaySink
from aigod.contracts.studio import CharacterSheet
from aigod.core.app import build_app
from aigod.core.container import ServiceContainer
from aigod.overlay.bridge import (
    EVENT_IMPORTANCE_MIN,
    GOD_STATE_INTERVAL_S,
    forward_events,
    god_state_loop,
    run_god_state,
)
from aigod.overlay.service import provide
from aigod.overlay.state import FALLBACK_COLOR, build_god_state

TOKEN_ENV = "AIGOD_O01_TOKEN"


def hub_config(tmp_path: Path) -> HubConfig:
    return HubConfig.model_validate(
        {
            "hub": {
                "host": "127.0.0.1",
                "port": 8730,
                "episodes_dir": str(tmp_path / "episodes"),
                "data_dir": str(tmp_path / "data"),
            },
            "bridge": {"url": "http://127.0.0.1:8723", "token_env": TOKEN_ENV},
            "game": {"dir": str(tmp_path / "game"), "stats_db": str(tmp_path / "stats.s3db")},
            "events": {"poll_interval_s": 1.0},
            "snapshots": {"every_years": 25, "keep": 12, "pre_destructive": True},
            "obs": {"enabled": False, "url": "ws://127.0.0.1:4455", "password_env": "OBS_PASSWORD"},
            "tts": {"engine": "kokoro", "live_playback": False},
            "images": {"backend": "local_file"},
        }
    )


def sample_event(**overrides: object) -> Event:
    data: dict[str, object] = {
        "seq": 1,
        "type": "king_killed",
        "source": "game",
        "year": 142,
        "game_time": 10.0,
        "wall_time": "2026-12-03T19:40:00Z",
        "text": "King Bob was killed",
        "params": {},
        "caused_by": "ignis",
        "attribution": "heuristic",
        "importance": 70,
    }
    data.update(overrides)
    return Event.model_validate(data)


class Recorder:
    def __init__(self) -> None:
        self.messages: list[OverlayMessage] = []

    async def send(self, message: OverlayMessage) -> None:
        self.messages.append(message)


class Bus:
    def __init__(self, events: list[Event]) -> None:
        self.events = events

    def subscribe(self, include=None):
        events = self.events

        async def stream():
            for event in events:
                if include is None or include(event):
                    yield event

        return stream()


class Ledger:
    def __init__(self, balances: dict[str, int]) -> None:
        self.balances = balances

    async def balance(self, god_id: str) -> int:
        return self.balances.get(god_id, 0)


def _identity(god_id: str, *, role: str = "god", mana_max: int | None = 300) -> SimpleNamespace:
    pool = None if mana_max is None else SimpleNamespace(max=mana_max)
    return SimpleNamespace(
        god_id=god_id,
        role=role,
        patron_kingdom_id=12 if role == "god" else None,
        config=SimpleNamespace(mana=pool),
    )


class OrderRegistry:
    """Same shape as the h02 registry: `_order` plus `get`."""

    def __init__(self, identities: list[SimpleNamespace]) -> None:
        self._order = [item.god_id for item in identities]
        self._items = {item.god_id: item for item in identities}

    def get(self, god_id: str) -> SimpleNamespace:
        return self._items[god_id]


async def test_forward_events_keeps_importance_at_least_40() -> None:
    loud = sample_event(seq=1, importance=EVENT_IMPORTANCE_MIN, type="king_new", text="A new king")
    quiet = sample_event(seq=2, importance=39, type="city_new", text="A city", attribution="none")
    spoke = sample_event(
        seq=3,
        type="god_spoke",
        importance=80,
        text="Ignis spoke",
        source="hub",
        attribution="direct",
        params={"text": "Hi", "emotion": "pleased", "cue_id": "c1"},
    )
    recorder = Recorder()
    await forward_events(Bus([quiet, loud, spoke]), recorder)
    assert len(recorder.messages) == 2
    seqs = []
    for message in recorder.messages:
        assert isinstance(message.root, EventMessage)
        seqs.append(message.root.event.seq)
    assert seqs == [1, 3]


async def test_god_state_from_registry_order_and_character_sheet(tmp_path: Path) -> None:
    ignis = _identity("ignis")
    human = _identity("human", role="human", mana_max=None)
    registry = OrderRegistry([human, ignis])
    sheet = CharacterSheet(
        god_id="ignis",
        name="Ignis",
        title="Architect of Ash",
        domain="fire",
        personality="proud",
        appearance_prompt="ember bust",
        color_hex="#E8572A",
        voice={"engine": "kokoro", "voice_id": "am_adam"},
        catchphrases=["From ash, order."],
        portraits={"neutral": "portraits/neutral.png"},
        created_with={"image_backend": "local_file", "model": "none"},
        version=1,
    )
    folder = tmp_path / "gods" / "ignis"
    folder.mkdir(parents=True)
    (folder / "character.json").write_text(sheet.model_dump_json(), encoding="utf-8")
    message = await build_god_state(registry, Ledger({"ignis": 80}), tmp_path)
    assert isinstance(message.root, GodStateMessage)
    gods = message.root.gods
    assert [god.god_id for god in gods] == ["ignis"]
    assert gods[0].name == "Ignis"
    assert gods[0].color_hex == "#E8572A"
    assert gods[0].mana == 80
    assert gods[0].mana_max == 300
    assert gods[0].patron_kingdom_id == 12
    assert gods[0].portrait_urls == {}


async def test_god_state_falls_back_without_a_sheet() -> None:
    named = SimpleNamespace(
        god_id="mira",
        role="god",
        name="Mira",
        color_hex="#44AAFF",
        mana_max=200,
        patron_kingdom_id=None,
        portrait_urls={"pleased": "/portraits/mira/pleased.png"},
    )

    class PublicRegistry:
        def identities(self) -> list[SimpleNamespace]:
            return [named]

    message = await build_god_state(PublicRegistry(), Ledger({"mira": 5}), None)
    assert isinstance(message.root, GodStateMessage)
    god = message.root.gods[0]
    assert god.name == "Mira"
    assert god.color_hex == "#44AAFF"
    assert god.mana == 5
    assert god.portrait_urls["pleased"] == "/portraits/mira/pleased.png"

    plain = await build_god_state(OrderRegistry([_identity("ignis")]), Ledger({}), None)
    assert isinstance(plain.root, GodStateMessage)
    fallback = plain.root.gods[0]
    assert fallback.name == "ignis"
    assert fallback.color_hex == FALLBACK_COLOR


async def test_god_state_loop_sends_then_waits() -> None:
    assert GOD_STATE_INTERVAL_S == 2.0
    recorder = Recorder()
    task = asyncio.create_task(
        god_state_loop(
            recorder,
            OrderRegistry([_identity("ignis")]),
            Ledger({"ignis": 1}),
            None,
            30,
        )
    )
    for _ in range(50):
        if recorder.messages:
            break
        await asyncio.sleep(0.02)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert recorder.messages[0].root.type == "god_state"


async def test_tasks_skip_when_ports_are_missing(tmp_path: Path) -> None:
    container = ServiceContainer()
    container.set("http_routes", [])
    provide(container, hub_config(tmp_path))
    hub = container.get("overlay_sink")
    assert isinstance(hub, OverlaySink)
    assert len(container.task_factories) == 2
    for factory in container.task_factories:
        await factory()
    assert hub.last_god_state is None
    container.set("god_registry", OrderRegistry([_identity("ignis")]))
    await run_god_state(container, hub, str(tmp_path / "data"))
    assert hub.last_god_state is None


async def test_tasks_run_when_ports_exist(tmp_path: Path) -> None:
    container = ServiceContainer()
    container.set("http_routes", [])
    container.set("god_registry", OrderRegistry([_identity("ignis")]))
    container.set("mana_ledger", Ledger({"ignis": 9}))
    container.set(
        "event_bus",
        Bus([sample_event(importance=70), sample_event(seq=2, importance=10, text="Quiet")]),
    )
    provide(container, hub_config(tmp_path))
    hub = container.get("overlay_sink")
    tasks = [asyncio.create_task(factory()) for factory in container.task_factories]
    try:
        for _ in range(50):
            if hub.last_god_state is not None:
                break
            await asyncio.sleep(0.02)
        assert hub.last_god_state is not None
        assert hub.last_god_state.gods[0].mana == 9
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def test_build_app_mounts_overlay_routes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(TOKEN_ENV, "o01-fixture-token")
    app = build_app(hub_config(tmp_path), episode_slug="demo")
    try:
        import httpx

        transport = httpx.ASGITransport(app=app.http)
        async with httpx.AsyncClient(transport=transport, base_url="http://hub") as http:
            health = await http.get("/healthz")
            listed = await http.get("/overlay/components/")
            page = await http.get("/overlay/index.html")
        assert health.status_code == 200
        assert listed.status_code == 200
        assert isinstance(listed.json(), list)
        assert page.status_code == 200
        assert 'id="heads"' in page.text
    finally:
        await app.container.get("bridge_port").aclose()
