import asyncio
import re
from collections.abc import Callable, Mapping
from typing import Any

WP_ID = "f04"
TITLE = "AiGodBridge ping and world time"

_RETRYABLE_PING_CODES = {"BRIDGE_UNAVAILABLE", "UNKNOWN_COMMAND", "BUSY", "MAIN_THREAD_TIMEOUT"}
_VERSION_NUMBER = r"(?:0|[1-9][0-9]*)"
_PRERELEASE_ID = rf"(?:{_VERSION_NUMBER}|[0-9]*[a-zA-Z-][0-9a-zA-Z-]*)"
_SEMVER = re.compile(
    rf"{_VERSION_NUMBER}\.{_VERSION_NUMBER}\.{_VERSION_NUMBER}"
    rf"(?:-{_PRERELEASE_ID}(?:\.{_PRERELEASE_ID})*)?"
    r"(?:\+[0-9a-zA-Z-]+(?:\.[0-9a-zA-Z-]+)*)?"
)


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
    last_error = None
    timeout = asyncio.timeout(180)
    try:
        async with timeout:
            while True:
                try:
                    return await bridge.call("aigod_ping", {})
                except Exception as error:
                    code = _bridge_error_code(error)
                    direct_code = getattr(error, "code", None)
                    retryable = (
                        code in _RETRYABLE_PING_CODES
                        or (isinstance(direct_code, str) and direct_code in _RETRYABLE_PING_CODES)
                        or (code is None and isinstance(error, OSError))
                    )
                    if not retryable:
                        raise
                    last_error = error
                await asyncio.sleep(1)
    except TimeoutError as error:
        if not timeout.expired():
            raise
        message = "aigod_ping did not respond within 180 seconds"
        if last_error is not None:
            message += f". Last error: {last_error}"
        raise TimeoutError(message) from error


def _validate_ping(ping: Any) -> str | None:
    if not isinstance(ping, Mapping):
        return "Expected an object"

    year = ping.get("year")
    version = ping.get("plugin_version")
    invalid = [
        field
        for field, valid in (
            ("plugin_version", isinstance(version, str) and _SEMVER.fullmatch(version)),
            ("game_version", isinstance(ping.get("game_version"), str)),
            ("world_loaded", isinstance(ping.get("world_loaded"), bool)),
            ("year", year is None or type(year) is int),
        )
        if not valid
    ]
    return f"Invalid fields: {', '.join(invalid)}" if invalid else None


def _validate_world_time(world_time: Any) -> str | None:
    if not isinstance(world_time, Mapping):
        return "Expected an object"

    speed_id = world_time.get("speed_id")
    invalid = [
        field
        for field, valid in (
            ("year", type(world_time.get("year")) is int),
            ("game_time", type(world_time.get("game_time")) in (int, float)),
            ("paused", isinstance(world_time.get("paused"), bool)),
            ("age_id", isinstance(world_time.get("age_id"), str)),
            ("speed_id", speed_id is None or isinstance(speed_id, str)),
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

    # The game can advance to a new year between the two calls.
    for attempt in range(2):
        ping_step = "aigod_ping after load" if attempt == 0 else "aigod_ping re-read"
        try:
            ping = await bridge.call("aigod_ping", {})
        except Exception as error:
            steps.append((ping_step, False, str(error)))
            return steps
        if problem := _validate_ping(ping):
            steps.append((ping_step, False, problem))
            return steps
        if not ping["world_loaded"]:
            steps.append((ping_step, False, "world_loaded=false"))
            return steps
        if attempt == 0:
            steps.append((ping_step, True, "world_loaded=true"))

        try:
            world_time = await bridge.call("aigod_world_time", {})
        except Exception as error:
            steps.append(("aigod_world_time", False, str(error)))
            return steps
        if problem := _validate_world_time(world_time):
            steps.append(("aigod_world_time", False, problem))
            return steps

        ping_year = ping.get("year")
        year = world_time["year"]
        if ping_year == year:
            break

    steps.append(("aigod_world_time", True, f"Reported year: {year}"))
    if ping_year != year:
        steps.append(("Compare bridge years", False, f"ping={ping_year}, world_time={year}"))
        return steps
    steps.append(("Compare bridge years", True, f"Reported year: {year}"))
    year_matches = ask(f"Reported year is {year}. Does the year match the game's year display?")
    steps.append(("Compare game year", year_matches, f"Reported year: {year}"))
    return steps
