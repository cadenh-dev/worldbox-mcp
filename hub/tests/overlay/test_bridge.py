"""Event forwarding, god_state, access log redaction, and service wiring."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

from aigod.contracts.config import GodsFile, HubConfig
from aigod.contracts.events import Event
from aigod.contracts.overlay import (
    EventMessage,
    GodStateMessage,
    OverlayMessage,
    TitleCardMessage,
)
from aigod.contracts.ports import OverlaySink
from aigod.contracts.studio import CharacterSheet
from aigod.core.app import build_app
from aigod.core.container import ServiceContainer
from aigod.core.testing import (
    TEST_DASHBOARD_TOKEN_ENV,
    TEST_GOD_TOKEN_ENV,
    make_test_config_dir,
)
from aigod.gods.registry import GodRegistry
from aigod.overlay import state as state_module
from aigod.overlay.bridge import (
    EVENT_IMPORTANCE_MIN,
    GOD_STATE_INTERVAL_S,
    forward_events,
    god_state_loop,
    run_event_bridge,
    run_god_state,
)
from aigod.overlay.service import (
    TokenRedactionFilter,
    install_access_log_filter,
    provide,
    redact_token_query,
)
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


class FakeSubscription:
    """Subscription double that registers on creation and tracks close."""

    def __init__(
        self,
        registry: list[FakeSubscription],
        events: list[Event],
        *,
        gate: asyncio.Event | None = None,
        use_sync_close: bool = False,
    ) -> None:
        self.events = list(events)
        self.gate = gate
        self.use_sync_close = use_sync_close
        self.closed = False
        self.started = asyncio.Event()
        self.yielded = asyncio.Event()
        registry.append(self)

    def __aiter__(self) -> FakeSubscription:
        return self

    async def __anext__(self) -> Event:
        self.started.set()
        if self.events:
            item = self.events.pop(0)
            self.yielded.set()
            return item
        if self.gate is not None:
            await self.gate.wait()
        raise StopAsyncIteration

    async def aclose(self) -> None:
        if self.use_sync_close:
            raise AssertionError("expected sync close path when aclose is absent")
        self.closed = True


class SyncCloseSubscription:
    """Subscription double with only synchronous `close()`."""

    def __init__(self, registry: list[SyncCloseSubscription]) -> None:
        self.closed = False
        self.started = asyncio.Event()
        registry.append(self)

    def __aiter__(self) -> SyncCloseSubscription:
        return self

    async def __anext__(self) -> Event:
        self.started.set()
        await asyncio.Future()
        raise StopAsyncIteration  # pragma: no cover

    def close(self) -> None:
        self.closed = True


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


class StubRegistry:
    """Registry test double matching `GodRegistry.identities()` and `is_enabled()`."""

    def __init__(
        self,
        identities: list[SimpleNamespace],
        *,
        disabled: set[str] | None = None,
    ) -> None:
        self._items = list(identities)
        self._disabled = disabled or set()

    def identities(self) -> list[SimpleNamespace]:
        return list(self._items)

    def is_enabled(self, god_id: str) -> bool:
        return god_id not in self._disabled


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


async def test_forward_events_closes_subscription_when_cancelled_before_and_during_iteration() -> (
    None
):
    created: list[FakeSubscription] = []
    gate = asyncio.Event()

    class SubscriptionBus:
        def __init__(self, events: list[Event]) -> None:
            self._events = events

        def subscribe(self, include=None):
            del include
            return FakeSubscription(created, self._events, gate=gate)

    # Cancelled before any event is yielded.
    recorder = Recorder()
    task = asyncio.create_task(forward_events(SubscriptionBus([]), recorder))
    await asyncio.sleep(0)
    await created[0].started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert created[0].closed is True

    # Cancelled during iteration after yielding one event.
    first_event = sample_event(seq=1, importance=70)
    container = ServiceContainer()
    container.set("event_bus", SubscriptionBus([first_event]))
    task2 = asyncio.create_task(run_event_bridge(container, recorder))
    await asyncio.sleep(0)
    await created[1].yielded.wait()
    await asyncio.sleep(0)
    task2.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task2
    assert created[1].closed is True
    assert len(recorder.messages) == 1

    # Sync close() fallback when aclose is absent.
    sync_created: list[SyncCloseSubscription] = []

    class SyncBus:
        def subscribe(self, include=None):
            del include
            return SyncCloseSubscription(sync_created)

    task3 = asyncio.create_task(forward_events(SyncBus(), recorder))
    await asyncio.sleep(0)
    await sync_created[0].started.wait()
    task3.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task3
    assert sync_created[0].closed is True


async def test_god_state_filters_speaking_roles_and_disabled_with_real_registry(
    tmp_path: Path,
) -> None:
    gods_file = GodsFile.model_validate(
        {
            "god": [
                {
                    "id": "ignis",
                    "role": "god",
                    "token_env": "TOK_IGNIS",
                    "patron_kingdom": 4,
                    "persona": "fire",
                    "mana": {"start": 100, "max": 300, "regen_per_year": 10},
                },
                {
                    "id": "chronos",
                    "role": "director",
                    "token_env": "TOK_DIR",
                    "persona": "director",
                },
                {
                    "id": "herald",
                    "role": "narrator",
                    "token_env": "TOK_NAR",
                    "persona": "narrator",
                },
                {
                    "id": "watcher",
                    "role": "observer",
                    "token_env": "TOK_OBS",
                    "persona": "observer",
                },
                {
                    "id": "mira",
                    "role": "god",
                    "token_env": "TOK_MIRA",
                    "persona": "water",
                },
                {
                    "id": "offline",
                    "role": "god",
                    "token_env": "TOK_MISSING",
                    "persona": "void",
                },
            ]
        }
    )
    registry = GodRegistry(
        gods_file,
        environ={
            "TOK_IGNIS": "t1",
            "TOK_DIR": "t2",
            "TOK_NAR": "t3",
            "TOK_OBS": "t4",
            "TOK_MIRA": "t5",
            "AIGOD_DASHBOARD_TOKEN": "tdash",
        },
    )
    registry.disable("mira")
    message = await build_god_state(
        registry,
        Ledger({"ignis": 80, "chronos": 0, "herald": 0}),
        tmp_path,
    )
    assert isinstance(message.root, GodStateMessage)
    assert [(god.god_id, god.role) for god in message.root.gods] == [
        ("ignis", "god"),
        ("chronos", "director"),
        ("herald", "narrator"),
    ]
    from pydantic import ValidationError

    from aigod.contracts.overlay import OverlayGod

    with pytest.raises(ValidationError):
        OverlayGod.model_validate(
            {
                "god_id": "watcher",
                "role": "observer",
                "name": "Watcher",
                "color_hex": "#888888",
                "mana": 0,
                "mana_max": 0,
                "portrait_urls": {},
            }
        )


async def test_god_state_from_registry_order_and_character_sheet(tmp_path: Path) -> None:
    ignis = _identity("ignis")
    human = _identity("human", role="human", mana_max=None)
    registry = StubRegistry([human, ignis])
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
    portraits = folder / "portraits"
    portraits.mkdir(parents=True)
    (folder / "character.json").write_text(sheet.model_dump_json(), encoding="utf-8")
    message = await build_god_state(registry, Ledger({"ignis": 80}), tmp_path)
    assert isinstance(message.root, GodStateMessage)
    gods = message.root.gods
    assert [god.god_id for god in gods] == ["ignis"]
    assert gods[0].name == "Ignis"
    assert gods[0].title == "Architect of Ash"
    assert gods[0].color_hex == "#E8572A"
    assert gods[0].mana == 80
    assert gods[0].mana_max == 300
    assert gods[0].patron_kingdom_id == 12
    assert gods[0].portrait_urls == {}

    # Once a portrait file exists on disk, portrait_urls_for_sheet picks it up.
    (portraits / "neutral.png").write_bytes(b"png")
    with_portrait = await build_god_state(registry, Ledger({"ignis": 80}), tmp_path)
    assert isinstance(with_portrait.root, GodStateMessage)
    assert with_portrait.root.gods[0].portrait_urls == {"neutral": "/portraits/ignis/neutral.png"}


async def test_god_state_falls_back_to_god_portraits_and_catches_hub_error(
    tmp_path: Path,
) -> None:
    portraits = tmp_path / "gods" / "mira" / "portraits"
    portraits.mkdir(parents=True)
    (portraits / "angry.png").write_bytes(b"png")

    named = SimpleNamespace(
        god_id="mira",
        role="god",
        name="Mira",
        color_hex="#44AAFF",
        mana_max=200,
        patron_kingdom_id=None,
        portrait_urls={"pleased": "/portraits/mira/pleased.png"},
    )
    message = await build_god_state(StubRegistry([named]), Ledger({"mira": 5}), tmp_path)
    assert isinstance(message.root, GodStateMessage)
    god = message.root.gods[0]
    assert god.name == "Mira"
    assert god.color_hex == "#44AAFF"
    assert god.mana == 5
    assert god.portrait_urls["pleased"] == "/portraits/mira/pleased.png"

    # Without identity.portrait_urls and without character.json, disk portraits are found.
    mira_plain = _identity("mira")
    from_disk = await build_god_state(StubRegistry([mira_plain]), Ledger({}), tmp_path)
    assert isinstance(from_disk.root, GodStateMessage)
    assert from_disk.root.gods[0].portrait_urls == {"angry": "/portraits/mira/angry.png"}

    # An invalid god_id raises HubError inside portrait lookup and is caught cleanly.
    bad = _identity("BadId")
    bad_state = await build_god_state(StubRegistry([bad]), Ledger({}), tmp_path)
    assert isinstance(bad_state.root, GodStateMessage)
    assert bad_state.root.gods == []

    plain = await build_god_state(StubRegistry([_identity("ignis")]), Ledger({}), None)
    assert isinstance(plain.root, GodStateMessage)
    fallback = plain.root.gods[0]
    assert fallback.name == "ignis"
    assert fallback.title is None
    assert fallback.color_hex == FALLBACK_COLOR


async def test_god_state_caches_sheet_by_mtime_and_logs_balance_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    state_module._SHEET_CACHE.clear()
    state_module._FAILED_BALANCE_GODS.clear()
    folder = tmp_path / "gods" / "ignis"
    folder.mkdir(parents=True)
    sheet = CharacterSheet(
        god_id="ignis",
        name="Ignis One",
        title="Architect",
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
    sheet_path = folder / "character.json"
    sheet_path.write_text(sheet.model_dump_json(), encoding="utf-8")

    class BrokenLedger:
        async def balance(self, god_id: str) -> int:
            raise RuntimeError(f"boom for {god_id}")

    registry = StubRegistry([_identity("ignis")])
    with caplog.at_level(logging.WARNING):
        first = await build_god_state(registry, BrokenLedger(), tmp_path)
        assert isinstance(first.root, GodStateMessage)
        assert first.root.gods[0].name == "Ignis One"

        def fail_read(*_args, **_kwargs):
            raise AssertionError("expected mtime cache hit")

        monkeypatch.setattr(CharacterSheet, "model_validate_json", fail_read)
        second = await build_god_state(registry, BrokenLedger(), tmp_path)
        assert isinstance(second.root, GodStateMessage)
        assert second.root.gods[0].name == "Ignis One"

    balance_warnings = [
        rec for rec in caplog.records if "mana balance failed for ignis" in rec.message
    ]
    assert len(balance_warnings) == 1


async def test_god_state_loop_sends_then_waits() -> None:
    assert GOD_STATE_INTERVAL_S == 2.0
    recorder = Recorder()
    task = asyncio.create_task(
        god_state_loop(
            recorder,
            StubRegistry([_identity("ignis")]),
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
    assert len(container.task_factories) == 3
    for factory in container.task_factories:
        await factory()
    assert hub.last_god_state is None
    container.set("god_registry", StubRegistry([_identity("ignis")]))
    await run_god_state(container, hub, str(tmp_path / "data"))
    assert hub.last_god_state is None
    await hub.aclose()


async def test_tasks_run_when_ports_exist(tmp_path: Path) -> None:
    container = ServiceContainer()
    container.set("http_routes", [])
    container.set("god_registry", StubRegistry([_identity("ignis")]))
    container.set("mana_ledger", Ledger({"ignis": 9}))
    age_event = sample_event(
        seq=3,
        type="age_changed",
        importance=60,
        text="Age of Chaos",
        params={"age_id": "age_chaos"},
        caused_by=None,
        attribution="none",
    )
    container.set(
        "event_bus",
        Bus(
            [
                sample_event(importance=70),
                sample_event(seq=2, importance=10, text="Quiet"),
                age_event,
            ]
        ),
    )
    provide(container, hub_config(tmp_path))
    hub = container.get("overlay_sink")
    sent: list[OverlayMessage] = []
    orig_send = hub.send

    async def capture_send(msg: OverlayMessage) -> None:
        sent.append(msg)
        await orig_send(msg)

    hub.send = capture_send
    tasks = [asyncio.create_task(factory()) for factory in container.task_factories]
    try:
        for _ in range(50):
            if hub.last_god_state is not None and any(
                isinstance(msg.root, TitleCardMessage) for msg in sent
            ):
                break
            await asyncio.sleep(0.02)
        assert hub.last_god_state is not None
        assert hub.last_god_state.gods[0].mana == 9
        assert any(isinstance(msg.root, TitleCardMessage) for msg in sent)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await hub.aclose()


def test_access_log_filter_is_idempotent_and_redacts_tokens() -> None:
    logger_name = "uvicorn.access.test_o01"
    test_logger = logging.getLogger(logger_name)
    test_logger.filters.clear()

    install_access_log_filter(logger_name)
    install_access_log_filter(logger_name)
    assert sum(isinstance(flt, TokenRedactionFilter) for flt in test_logger.filters) == 1

    record = test_logger.makeRecord(
        logger_name,
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:1234", "GET", "/overlay/?token=super-secret&view=1", "1.1", 200),
        None,
    )
    assert test_logger.filter(record) is record
    rendered = record.getMessage()
    assert "super-secret" not in rendered
    assert "/overlay/?token=[redacted]&view=1" in rendered
    assert (
        redact_token_query('GET "/ws?foo=1&token=abc" 101')
        == 'GET "/ws?foo=1&token=[redacted]" 101'
    )


async def test_build_app_mounts_overlay_routes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(TOKEN_ENV, "o01-fixture-token")
    monkeypatch.setenv(TEST_GOD_TOKEN_ENV, "o01-god-token")
    monkeypatch.setenv(TEST_DASHBOARD_TOKEN_ENV, "o01-dashboard-token")
    cfg = hub_config(tmp_path)
    portraits = Path(cfg.hub.data_dir) / "gods" / "ignis" / "portraits"
    portraits.mkdir(parents=True)
    (portraits / "neutral.png").write_bytes(b"\x89PNG\r\n\x1a\n")

    app = build_app(cfg, episode_slug="demo", config_dir=make_test_config_dir(tmp_path))
    try:
        import httpx

        transport = httpx.ASGITransport(app=app.http)
        async with httpx.AsyncClient(transport=transport, base_url="http://hub") as http:
            health = await http.get("/healthz")
            listed = await http.get("/overlay/components/")
            page = await http.get("/overlay/index.html")
            portrait = await http.get("/portraits/ignis/neutral.png")
        assert health.status_code == 200
        assert listed.status_code == 200
        assert isinstance(listed.json(), list)
        assert page.status_code == 200
        assert 'id="heads"' in page.text
        assert portrait.status_code == 200
    finally:
        await app.container.get("overlay_sink").aclose()
        await app.container.get("bridge_port").aclose()
