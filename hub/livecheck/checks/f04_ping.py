import asyncio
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


async def _wait_for_ping(bridge: Any) -> Any:
    try:
        async with asyncio.timeout(180):
            while True:
                try:
                    return await bridge.call("aigod_ping", {})
                except Exception as error:
                    code = _bridge_error_code(error)
                    if code not in {"BRIDGE_UNAVAILABLE", "UNKNOWN_COMMAND"} and not (
                        code is None and isinstance(error, OSError)
                    ):
                        raise
                await asyncio.sleep(1)
    except TimeoutError as error:
        raise TimeoutError("aigod_ping did not respond within 180 seconds") from error


def _validate_ping(ping: Any) -> str | None:
    if not isinstance(ping, Mapping):
        return "Expected an object"

    year = ping.get("year")
    invalid = [
        field
        for field, valid in (
            ("plugin_version", ping.get("plugin_version") == "0.1.0"),
            ("game_version", isinstance(ping.get("game_version"), str)),
            ("world_loaded", isinstance(ping.get("world_loaded"), bool)),
            ("year", year is None or type(year) is int),
        )
        if not valid
    ]
    return f"Invalid fields: {', '.join(invalid)}" if invalid else None


# f04 builds independently of the f02 BridgePort contract.
async def run(bridge: Any, ask: Callable[[str], bool]) -> list[tuple[str, bool, str]]:
    """Check the live bridge and compare the reported year with the game display."""
    try:
        ping = await _wait_for_ping(bridge)
    except Exception as error:
        return [("aigod_ping", False, str(error))]

    if problem := _validate_ping(ping):
        return [("aigod_ping", False, problem)]

    steps = [("aigod_ping", True, f"Game version: {ping['game_version']}")]
    if ping["world_loaded"]:
        steps.append(("no-world rejection", True, "skipped, world already loaded"))
    else:
        try:
            await bridge.call("aigod_world_time", {})
        except Exception as error:
            code = _bridge_error_code(error)
            detail = code or str(error)
            steps.append(("no-world rejection", code == "GAME_REJECTED", detail))
        else:
            steps.append(("no-world rejection", False, "Expected GAME_REJECTED"))

    if not ask("Wait until the world is loaded. Is it loaded now?"):
        steps.append(("Load a world", False, "Retry after loading a world"))
        return steps

    try:
        ping = await bridge.call("aigod_ping", {})
    except Exception as error:
        steps.append(("aigod_ping after load", False, str(error)))
        return steps
    if problem := _validate_ping(ping):
        steps.append(("aigod_ping after load", False, problem))
        return steps
    if not ping["world_loaded"]:
        steps.append(("aigod_ping after load", False, "world_loaded=false"))
        return steps
    steps.append(("aigod_ping after load", True, "world_loaded=true"))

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
    speed_id = world_time.get("speed_id")
    invalid = [
        field
        for field, valid in (
            ("year", type(year) is int),
            ("game_time", type(game_time) in (int, float)),
            ("paused", isinstance(world_time.get("paused"), bool)),
            ("age_id", isinstance(world_time.get("age_id"), str)),
            ("speed_id", speed_id is None or isinstance(speed_id, str)),
        )
        if not valid
    ]
    if invalid:
        steps.append(("aigod_world_time", False, f"Invalid fields: {', '.join(invalid)}"))
        return steps

    steps.append(("aigod_world_time", True, f"Reported year: {year}"))
    ping_year = ping.get("year")
    if ping_year != year:
        steps.append(("Compare bridge years", False, f"ping={ping_year}, world_time={year}"))
        return steps
    steps.append(("Compare bridge years", True, f"Reported year: {year}"))
    year_matches = ask(f"Reported year is {year}. Does the year match the game's year display?")
    steps.append(("Compare game year", year_matches, f"Reported year: {year}"))
    return steps
