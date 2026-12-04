from collections.abc import Callable, Mapping
from typing import Any

WP_ID = "f04"
TITLE = "AiGodBridge ping and world time"


def _bridge_error_code(error: Exception) -> str | None:
    detail = getattr(error, "detail", None)
    code = (
        detail.get("bridge_code")
        if isinstance(detail, Mapping)
        else getattr(detail, "bridge_code", None)
    )
    if not isinstance(code, str):
        code = getattr(error, "code", None)
    return code if isinstance(code, str) else None


# f04 builds independently of the f02 BridgePort contract.
async def run(bridge: Any, ask: Callable[[str], bool]) -> list[tuple[str, bool, str]]:
    """Check the live bridge and compare the reported year with the game display."""
    try:
        ping = await bridge.call("aigod_ping", {})
    except Exception as error:
        return [("aigod_ping", False, str(error))]

    if not isinstance(ping, Mapping):
        return [("aigod_ping", False, "Expected an object")]

    invalid = [
        field
        for field, valid in (
            ("plugin_version", ping.get("plugin_version") == "0.1.0"),
            ("game_version", isinstance(ping.get("game_version"), str)),
            ("world_loaded", isinstance(ping.get("world_loaded"), bool)),
        )
        if not valid
    ]
    if invalid:
        return [("aigod_ping", False, f"Invalid fields: {', '.join(invalid)}")]

    steps = [("aigod_ping", True, f"Game version: {ping['game_version']}")]
    if not ping["world_loaded"]:
        try:
            await bridge.call("aigod_world_time", {})
        except Exception as error:
            code = _bridge_error_code(error)
            detail = code or str(error)
            steps.append(("aigod_world_time at main menu", code == "GAME_REJECTED", detail))
        else:
            steps.append(("aigod_world_time at main menu", False, "Expected GAME_REJECTED"))

        if not ask("Load a world to retry aigod_world_time. Is the world loaded now?"):
            steps.append(("Load a world", False, "Retry after loading a world"))
            return steps

    try:
        world_time = await bridge.call("aigod_world_time", {})
    except Exception as error:
        steps.append(("aigod_world_time", False, str(error)))
        return steps

    if not isinstance(world_time, Mapping):
        steps.append(("aigod_world_time", False, "Expected an object"))
        return steps

    year = world_time.get("year")
    game_time = world_time.get("game_time")
    invalid = [
        field
        for field, valid in (
            ("year", type(year) is int),
            ("game_time", type(game_time) in (int, float)),
            ("paused", isinstance(world_time.get("paused"), bool)),
            ("age_id", isinstance(world_time.get("age_id"), str)),
            (
                "speed_id",
                "speed_id" in world_time
                and (world_time["speed_id"] is None or isinstance(world_time["speed_id"], str)),
            ),
        )
        if not valid
    ]
    if invalid:
        steps.append(("aigod_world_time", False, f"Invalid fields: {', '.join(invalid)}"))
        return steps

    steps.append(("aigod_world_time", True, f"Reported year: {year}"))
    year_matches = ask(f"Reported year is {year}. Does the year match the game's year display?")
    steps.append(("Compare game year", year_matches, f"Reported year: {year}"))
    return steps
