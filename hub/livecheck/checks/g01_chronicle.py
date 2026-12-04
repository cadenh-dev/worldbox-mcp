import asyncio

from aigod.contracts.bridge import EventsPage

WP_ID = "g01"
TITLE = "Chronicle hook and event feed"


async def run(bridge, ask) -> list[tuple[str, bool, str]]:
    command = "aigod_events_since"
    war = "diplomacy_war_started"
    try:
        # An empty filter scans to the tail without returning historical wars.
        baseline = EventsPage.model_validate(await bridge.call(command, {"types": []}))
        if not ask("Start a war with the in-game power. Confirm as soon as the war starts."):
            return [(command, False, "War was not confirmed")]
        cursor = baseline.next_cursor
        async with asyncio.timeout(2):
            while True:
                page = EventsPage.model_validate(
                    await bridge.call(command, {"cursor": cursor, "types": [war]})
                )
                if any(event.asset_id == war and event.seq > cursor for event in page.events):
                    return [(command, True, "Observed a new diplomacy_war_started event")]
                cursor = page.next_cursor
                await asyncio.sleep(0.1)
    except TimeoutError:
        return [(command, False, "No new war event observed within 2 seconds of confirmation")]
    except Exception as error:
        return [(command, False, str(error))]
