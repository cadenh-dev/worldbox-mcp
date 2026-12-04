"""Tests for TTS text cleanup."""

from __future__ import annotations

import pytest

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.studio.tts import MAX_SPEECH_CHARS, clean_text


def test_clean_text_strips_markdown() -> None:
    raw = (
        "# Decree\n"
        "> Hear **this**, *mortals* and ~~fools~~!\n"
        "- Look at [the kingdom](https://example.com) and `am_adam`.\n"
        "```py\nburn()\n```"
    )
    cleaned = clean_text(raw)
    assert "#" not in cleaned
    assert "*" not in cleaned
    assert "`" not in cleaned
    assert "~" not in cleaned
    assert "https://example.com" not in cleaned
    assert "am_adam" in cleaned
    assert "Hear this, mortals and fools!" in cleaned
    assert "Look at the kingdom and am_adam." in cleaned
    assert "burn()" in cleaned


def test_clean_text_expands_symbols() -> None:
    raw = "Fire & ice: 50% + 25% = 75% at 100° @dawn -> victory ~10x ×2"
    cleaned = clean_text(raw)
    assert "Fire and ice:" in cleaned
    assert "50 percent plus 25 percent equals 75 percent" in cleaned
    assert "100 degrees" in cleaned
    assert "at dawn to victory" in cleaned
    assert "about 10x" in cleaned
    assert "times 2" in cleaned


def test_clean_text_caps_at_280_chars_and_is_idempotent() -> None:
    long_text = " ".join(f"word{i}" for i in range(100))
    cleaned = clean_text(long_text)
    assert len(cleaned) <= MAX_SPEECH_CHARS
    assert not cleaned.endswith(" ")
    assert clean_text(cleaned) == cleaned

    # Single huge unbroken token also caps cleanly.
    unbroken = "a" * 350
    assert len(clean_text(unbroken)) == MAX_SPEECH_CHARS


def test_clean_text_invalid_max_chars() -> None:
    with pytest.raises(HubError) as exc:
        clean_text("hello", max_chars=0)
    assert exc.value.code == HubErrorCode.BAD_ARGS


def test_clean_text_strips_control_chars_keeping_whitespace() -> None:
    raw = "Hear\x00 me,\x07 mortals!\n\tBy\x1b fire\r\n"
    assert clean_text(raw) == "Hear me, mortals! By fire"
    assert clean_text("\x00\x01\x1f") == ""
