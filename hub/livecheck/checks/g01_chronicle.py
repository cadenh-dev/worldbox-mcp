import asyncio
from collections.abc import Mapping
from contextlib import contextmanager, suppress
from datetime import datetime

from aigod.contracts.bridge import EventsPage

WP_ID = "g01"
TITLE = "Chronicle hook and event feed"
COMMAND = "aigod_events_since"
WAR = "diplomacy_war_started"
LOAD = "aigod_world_loaded"


@contextmanager
def _ignore_transient_bridge_error():
    try:
        yield
    except OSError:
        pass
    except Exception as error:
        detail = getattr(error, "detail", None)
        code = (
            detail.get("bridge_code")
            if isinstance(detail, Mapping)
            else getattr(detail, "bridge_code", None)
        )
        if not isinstance(code, str):
            code = getattr(error, "code", None)
        if code not in {"BRIDGE_UNAVAILABLE", "UNKNOWN_COMMAND", "BUSY", "MAIN_THREAD_TIMEOUT"}:
            raise


async def _wait_for_ping(bridge):
    try:
        async with asyncio.timeout(180):
            while True:
                with _ignore_transient_bridge_error():
                    return await bridge.call("aigod_ping", {})
                await asyncio.sleep(1)
    except TimeoutError as error:
        raise TimeoutError("aigod_ping did not respond within 180 seconds") from error


async def _page(bridge, **args):
    return EventsPage.model_validate(await bridge.call(COMMAND, args))


async def _tail(bridge):
    # An empty filter scans every sequence and returns no payloads.
    return (await _page(bridge, types=[])).next_cursor


async def _watch_war(bridge, cursor):
    while True:
        started = datetime.now().astimezone()
        page = await _page(bridge, cursor=cursor, types=[WAR])
        received = datetime.now().astimezone()
        if page.dropped:
            raise ValueError("Events were lost while watching for the war")
        if page.events:
            event = page.events[0]
            if event.seq <= cursor or event.asset_id != WAR:
                raise ValueError("Unexpected event in the filtered war feed")
            return started, received
        cursor = page.next_cursor
        await asyncio.sleep(0.1)


async def _war(bridge, ask):
    watcher = asyncio.create_task(_watch_war(bridge, await _tail(bridge)))
    try:
        await asyncio.sleep(0)  # Start polling before the operator sees the prompt.
        if not await asyncio.to_thread(
            ask, "Start a war with the power. Note its local start time and answer y when done."
        ):
            return False, "War was not confirmed"
        try:
            started, received = await asyncio.wait_for(watcher, 2)
        except TimeoutError:
            return False, "No war observed by two seconds after confirmation"
    finally:
        watcher.cancel()
        with suppress(asyncio.CancelledError):
            await watcher

    detail = (
        f"First positive poll from {started.isoformat(timespec='milliseconds')} "
        f"to {received.isoformat(timespec='milliseconds')}"
    )
    matched = ask(
        f"{detail}. Did this poll finish within 0 to 2 seconds after your in-game war started?"
    )
    return matched, f"{detail}. Operator confirmed timing: {matched}"


async def _load(bridge, ask):
    before = await _tail(bridge)
    if not ask("Load one save or generate one world. Answer y when done."):
        return False, "World change was not confirmed"
    try:
        async with asyncio.timeout(180):
            while True:
                with _ignore_transient_bridge_error():
                    page = await _page(bridge, cursor=before, types=[LOAD], limit=2)
                    if page.dropped or len(page.events) > 1:
                        return False, f"Load events: {len(page.events)}, dropped: {page.dropped}"
                    if page.events:
                        event = page.events[0]
                        if event.asset_id != LOAD or event.seq <= before:
                            return False, f"Unexpected load event after seq {before}: {event}"
                        ping = await bridge.call("aigod_ping", {})
                        if ping["world_loaded"] is True:
                            break
                await asyncio.sleep(0.1)
    except TimeoutError:
        return False, f"No playable world with a new load event after seq {before} within 180 s"
    detail = f"Load event seq {event.seq} after {before}, year {event.year}"
    return ask(f"{detail}. Does the event year match the game display?"), detail


async def run(bridge, ask) -> list[tuple[str, bool, str]]:
    try:
        await _wait_for_ping(bridge)
    except Exception as error:
        return [("aigod_ping", False, str(error))]
    steps = []
    for label, check in ((WAR, _war), (LOAD, _load)):
        try:
            passed, detail = await check(bridge, ask)
        except Exception as error:
            passed, detail = False, str(error)
        steps.append((label, passed, detail))
    return steps
