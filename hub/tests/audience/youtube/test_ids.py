"""Tests for YouTube video id and URL parsing."""

from __future__ import annotations

import pytest

from aigod.audience.youtube.ids import extract_video_id
from aigod.contracts.errors import HubError, HubErrorCode


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("dQw4w9WgXcQ", "dQw4w9WgXcQ"),
        ("  a_B-1234567  ", "a_B-1234567"),
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", "dQw4w9WgXcQ"),
        ("https://youtube.com/watch?feature=share&v=dQw4w9WgXcQ&t=42s", "dQw4w9WgXcQ"),
        ("http://m.youtube.com/watch?v=dQw4w9WgXcQ&list=PL123", "dQw4w9WgXcQ"),
        ("https://youtu.be/dQw4w9WgXcQ", "dQw4w9WgXcQ"),
        ("https://youtu.be/dQw4w9WgXcQ?si=abc123", "dQw4w9WgXcQ"),
        ("https://www.youtube.com/live/dQw4w9WgXcQ", "dQw4w9WgXcQ"),
        ("https://youtube.com/live/dQw4w9WgXcQ?feature=share", "dQw4w9WgXcQ"),
    ],
)
def test_extract_video_id_valid(raw: str, expected: str) -> None:
    assert extract_video_id(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "too_short",
        "way_too_long_1234",
        "bad!chars12",
        "https://vimeo.com/12345678901",
        "https://www.youtube.com/watch?list=PL123",
        "https://www.youtube.com/watch?v=bad",
        "https://www.youtube.com/shorts/dQw4w9WgXcQ",
        "https://www.youtube.com/live/",
        "https://youtu.be/dQw4w9WgXcQ/extra",
        "ftp://youtube.com/watch?v=dQw4w9WgXcQ",
    ],
)
def test_extract_video_id_invalid_raises_bad_args(raw: str) -> None:
    with pytest.raises(HubError) as exc_info:
        extract_video_id(raw)
    assert exc_info.value.code is HubErrorCode.BAD_ARGS
