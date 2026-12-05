"""Parse and validate YouTube video IDs and URLs."""

from __future__ import annotations

import re
from urllib.parse import parse_qs, urlsplit

from aigod.contracts.errors import HubError, HubErrorCode

_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_YOUTUBE_HOSTS = frozenset({"youtube.com", "www.youtube.com", "m.youtube.com"})
_SHORT_HOSTS = frozenset({"youtu.be", "www.youtu.be"})


def extract_video_id(value: str) -> str:
    """Extract an 11-character YouTube video id from a bare id or supported URL."""
    if not isinstance(value, str):
        raise HubError(HubErrorCode.BAD_ARGS, "youtube_video_id must be a string")
    text = value.strip()
    if not text:
        raise HubError(HubErrorCode.BAD_ARGS, "youtube_video_id must not be empty")
    if _VIDEO_ID_RE.fullmatch(text):
        return text

    host_prefix = text.split("/", 1)[0].lower()
    if "://" not in text and host_prefix in (*_YOUTUBE_HOSTS, *_SHORT_HOSTS):
        parsed = urlsplit(f"https://{text}")
    else:
        parsed = urlsplit(text)

    if parsed.scheme.lower() not in ("http", "https"):
        raise HubError(HubErrorCode.BAD_ARGS, f"invalid youtube video id: {value!r}")

    host = (parsed.hostname or "").lower()
    parts = [part for part in parsed.path.split("/") if part]
    candidate: str | None = None

    if host in _SHORT_HOSTS:
        if len(parts) == 1:
            candidate = parts[0]
    elif host in _YOUTUBE_HOSTS:
        if parts == ["watch"]:
            values = parse_qs(parsed.query, keep_blank_values=False).get("v")
            if values and len(values) == 1:
                candidate = values[0]
        elif len(parts) == 2 and parts[0] == "live":
            candidate = parts[1]

    if candidate is not None and _VIDEO_ID_RE.fullmatch(candidate):
        return candidate
    raise HubError(HubErrorCode.BAD_ARGS, f"invalid youtube video id: {value!r}")
