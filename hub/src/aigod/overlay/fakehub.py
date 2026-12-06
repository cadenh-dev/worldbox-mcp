"""Overlay server with no game bridge, for page development."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from pydantic import ValidationError
from starlette.applications import Starlette

from aigod.contracts.common import GOD_ID_RE
from aigod.contracts.config import HubConfig
from aigod.contracts.errors import HubError
from aigod.contracts.overlay import (
    EventMessage,
    GodStateMessage,
    OverlayGod,
    OverlayMessage,
    SpeakEndMessage,
    SpeakStartMessage,
    _Thought,
)
from aigod.contracts.studio import CharacterSheet
from aigod.overlay.paths import overlay_static_root
from aigod.overlay.portraits import portrait_urls_for_god, portrait_urls_for_sheet
from aigod.overlay.replay import Scheduled, play
from aigod.overlay.routes import make_routes
from aigod.overlay.sink import OverlayHub
from aigod.overlay.tokens import DASHBOARD_TOKEN_ENV, OVERLAY_TOKEN_ENV, has_any_token

_FALLBACK_COLORS = ("#E8572A", "#44AAFF", "#57C878", "#D9A441")


_SAMPLE_THOUGHT_DELAY_S = 2.0


def synthesize_god_state(
    data_dir: str | Path,
    schedule: list[Scheduled] | None = None,
    *,
    include_thought: bool = True,
) -> OverlayMessage | None:
    """Build a `god_state` from `data/gods/*/character.json` or replay god ids."""
    root = Path(data_dir)
    gods: list[OverlayGod] = []
    seen: set[str] = set()

    gods_dir = root / "gods"
    if gods_dir.is_dir():
        for entry in sorted(gods_dir.iterdir(), key=lambda path: path.name):
            if not entry.is_dir():
                continue
            sheet_path = entry / "character.json"
            if not sheet_path.is_file():
                continue
            try:
                sheet = CharacterSheet.model_validate_json(sheet_path.read_text(encoding="utf-8"))
            except (OSError, ValidationError, UnicodeError):
                continue
            if sheet.god_id in seen:
                continue
            seen.add(sheet.god_id)
            urls = _sheet_portraits(sheet, root)
            gods.append(
                OverlayGod(
                    god_id=sheet.god_id,
                    role="god",
                    name=sheet.name,
                    title=sheet.title,
                    color_hex=sheet.color_hex,
                    mana=100,
                    mana_max=300,
                    patron_kingdom_id=None,
                    portrait_urls=urls,
                )
            )

    if schedule:
        for god_id in _replay_god_ids(schedule):
            if god_id in seen:
                continue
            seen.add(god_id)
            color = _FALLBACK_COLORS[(len(gods)) % len(_FALLBACK_COLORS)]
            urls = _god_portraits(god_id, root)
            gods.append(
                OverlayGod(
                    god_id=god_id,
                    role="god",
                    name=god_id.replace("_", " ").title(),
                    title=None,
                    color_hex=color,
                    mana=100,
                    mana_max=300,
                    patron_kingdom_id=None,
                    portrait_urls=urls,
                )
            )

    if not gods:
        return None
    if include_thought:
        gods[0] = gods[0].model_copy(
            update={
                "thought": _Thought(
                    seq=1,
                    tool="cast",
                    text="The mortal realm grows too quiet; a spark shall test their resolve.",
                    year=140,
                )
            }
        )
    return OverlayMessage(GodStateMessage(type="god_state", gods=gods))


def _plain_thought_schedule(data_dir: str | Path) -> list[Scheduled] | None:
    initial = synthesize_god_state(data_dir, include_thought=False)
    with_thought = synthesize_god_state(data_dir, include_thought=True)
    if initial is None or with_thought is None:
        return None
    return [
        Scheduled(at_s=0.0, order=0, message=initial),
        Scheduled(at_s=_SAMPLE_THOUGHT_DELAY_S, order=1, message=with_thought),
    ]


def build_fake_app(
    config: HubConfig,
    schedule: list[Scheduled] | None = None,
    speed: float = 1.0,
    *,
    loop: bool = False,
) -> Starlette:
    """Starlette app that serves the overlay pages and an optional replay."""
    hub = OverlayHub()
    data_dir = Path(config.hub.data_dir)
    routes = make_routes(
        hub,
        static_root=overlay_static_root(),
        episodes_dir=Path(config.hub.episodes_dir),
        data_dir=data_dir,
    )
    has_replayed_god_state = bool(
        schedule and any(isinstance(item.message.root, GodStateMessage) for item in schedule)
    )
    if schedule is None:
        initial_state = None
        active_schedule = _plain_thought_schedule(data_dir)
    else:
        initial_state = None if has_replayed_god_state else synthesize_god_state(data_dir, schedule)
        active_schedule = schedule

    @asynccontextmanager
    async def lifespan(_app: Starlette) -> AsyncIterator[None]:
        if initial_state is not None:
            await hub.send(initial_state)
        task: asyncio.Task[None] | None = None
        if active_schedule:
            task = asyncio.create_task(_run_replay(hub, active_schedule, speed, loop=loop))
        try:
            yield
        finally:
            if task is not None:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
            await hub.aclose()

    return Starlette(routes=routes, lifespan=lifespan)


def serve_fake_hub(
    config: HubConfig,
    schedule: list[Scheduled] | None,
    speed: float,
    *,
    loop: bool = False,
    environ: Mapping[str, str] | None = None,
) -> None:
    """Serve on `hub.host:hub.port`. The access log is off so a URL token is not written."""
    import uvicorn

    if not has_any_token(environ):
        print(
            f"Warning: neither {OVERLAY_TOKEN_ENV} nor {DASHBOARD_TOKEN_ENV} is set; "
            "websocket clients will be rejected (4401).",
            file=sys.stderr,
        )
    print(f"Overlay URL: http://{config.hub.host}:{config.hub.port}/overlay/?token=<token>")
    uvicorn.run(
        build_fake_app(config, schedule, speed, loop=loop),
        host=config.hub.host,
        port=config.hub.port,
        access_log=False,
    )


async def _run_replay(
    hub: OverlayHub,
    schedule: list[Scheduled],
    speed: float,
    *,
    loop: bool = False,
) -> None:
    ordered = sorted(schedule, key=lambda item: (item.at_s, item.order))
    while True:
        await hub.wait_for_pages(1)
        await play(hub, ordered, speed)
        if not loop:
            break
        if ordered[-1].at_s <= ordered[0].at_s:
            await asyncio.sleep(0.05)


def _replay_god_ids(schedule: list[Scheduled]) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for item in schedule:
        msg = item.message.root
        candidate: str | None = None
        if isinstance(msg, SpeakStartMessage | SpeakEndMessage):
            candidate = msg.god_id
        elif isinstance(msg, EventMessage):
            candidate = msg.event.caused_by
        if (
            isinstance(candidate, str)
            and candidate != "nature"
            and GOD_ID_RE.fullmatch(candidate) is not None
            and candidate not in seen
        ):
            seen.add(candidate)
            found.append(candidate)
    return found


def _sheet_portraits(sheet: CharacterSheet, data_dir: Path) -> dict:
    try:
        if sheet.portraits:
            return portrait_urls_for_sheet(sheet, data_dir=data_dir)
        return portrait_urls_for_god(sheet.god_id, data_dir)
    except HubError:
        return {}


def _god_portraits(god_id: str, data_dir: Path) -> dict:
    try:
        return portrait_urls_for_god(god_id, data_dir)
    except HubError:
        return {}
