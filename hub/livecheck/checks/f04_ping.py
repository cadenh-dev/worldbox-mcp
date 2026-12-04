from collections.abc import Callable
from typing import Any

WP_ID = "f04"
TITLE = "AiGodBridge ping and world time"


# f04 builds independently of the f02 BridgePort contract.
async def run(bridge: Any, ask: Callable[[str], bool]) -> list[tuple[str, bool, str]]:
    """Check the live bridge and compare the reported year with the game display."""
    ping = await bridge.call("aigod_ping", {})
    world_time = await bridge.call("aigod_world_time", {})

    ping_fields = {"plugin_version", "game_version", "world_loaded"}
    if ping.get("world_loaded") is True:
        ping_fields.add("year")
    missing_ping = ping_fields - ping.keys()
    missing_time = {"year", "game_time", "age_id", "paused", "speed_id"} - world_time.keys()

    year = world_time.get("year")
    year_matches = "year" in world_time and ask(
        f"Reported year is {year}. Does the year match the game's year display?"
    )
    return [
        (
            "aigod_ping",
            not missing_ping,
            f"Missing fields: {', '.join(sorted(missing_ping))}"
            if missing_ping
            else "All fields present",
        ),
        (
            "aigod_world_time",
            not missing_time,
            f"Missing fields: {', '.join(sorted(missing_time))}"
            if missing_time
            else "All fields present",
        ),
        ("Compare game year", year_matches, f"Reported year: {year}"),
    ]
