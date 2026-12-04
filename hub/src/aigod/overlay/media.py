"""Read-only files inside one episode folder.

The relative path is checked as text before it is joined, so `..\\`, drive
letters, and UNC paths are rejected on Windows and on Linux.
"""

from __future__ import annotations

from pathlib import Path

from aigod.contracts.common import parse_episode_id


def safe_media_path(episodes_dir: str | Path, episode_id: str, relative: str) -> Path | None:
    """Return the file inside the episode folder, or None when it is not allowed.

    None covers a bad episode id, a missing file, a directory, a symlink that
    leaves the episode folder, and any relative path that is not a safe
    sequence of names.
    """
    try:
        parse_episode_id(episode_id)
    except ValueError:
        return None
    parts = safe_relative_parts(relative)
    if parts is None:
        return None
    root = (Path(episodes_dir) / episode_id).resolve()
    candidate = root.joinpath(*parts).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        return None
    if not candidate.is_file():
        return None
    return candidate


def safe_relative_parts(relative: str) -> list[str] | None:
    """Split a media path into safe segments, or None when it must be rejected."""
    if not isinstance(relative, str) or relative == "":
        return None
    if any(ord(char) < 32 for char in relative):
        return None
    if relative.startswith(("/", "\\")) or relative.startswith("//"):
        return None
    if _has_drive(relative):
        return None
    slash = relative.replace("\\", "/")
    if slash.startswith("/") or _has_drive(slash) or ":" in slash:
        return None
    parts = [part for part in slash.split("/") if part not in ("", ".")]
    if not parts or any(part == ".." for part in parts):
        return None
    return parts


def _has_drive(value: str) -> bool:
    """True for `C:` and `C:name`, including a leading separator."""
    text = value[1:] if value[:1] in ("/", "\\") else value
    return len(text) >= 2 and text[0].isalpha() and text[1] == ":"
