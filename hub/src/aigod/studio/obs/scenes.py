"""Scene presets from `[obs.scenes]` (CONTRACTS.md section 9.1, E5 p02 item 3)."""

from __future__ import annotations

from collections.abc import Mapping

from aigod.contracts.errors import HubError, HubErrorCode


def resolve_scene(scenes: Mapping[str, str], name: str) -> str:
    """The OBS scene name for a preset name or a raw OBS scene name.

    A name that is a key of `[obs.scenes]` (`main`, `map`, `credits` by
    default) resolves to its value; any other name is passed to OBS as it is,
    so a caller may name a scene directly.
    """
    if name == "":
        raise HubError(HubErrorCode.BAD_ARGS, "scene name must not be empty")
    return scenes.get(name, name)
