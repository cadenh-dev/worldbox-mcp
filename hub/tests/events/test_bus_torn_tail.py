"""The event log keeps its record boundaries when the bus restarts."""

import logging
from pathlib import Path

import pytest
from events_support import WALL

from aigod.contracts.config import ImportanceConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Event
from aigod.core.episode import Episode
from aigod.core.testing import FixedClock
from aigod.events.bus import InMemoryEventBus


def _start_bus(episode: Episode) -> InMemoryEventBus:
    return InMemoryEventBus(
        episode,
        ImportanceConfig(importance={}, attribution={}),
        clock_of=lambda: FixedClock(WALL, rec=None),
    )


def _read_events(path: Path) -> list[Event]:
    with path.open("rb") as handle:
        return [Event.model_validate_json(line) for line in handle if line.strip()]


@pytest.mark.parametrize(
    "tail",
    [
        b'{"seq":2,"text":"unfinished',
        b'{"seq":2,"text":"\xe2\x80',
        b"broken\n",
        b"broken\n\n \r\n",
    ],
)
async def test_recovers_invalid_tail_and_appends(tmp_path, caplog, tail: bytes) -> None:
    episode = Episode.create(tmp_path, "recovery", now=WALL)
    first = await _start_bus(episode).publish_hub("note", text="first")
    path = episode.path / "events.jsonl"
    original = path.read_bytes()
    path.write_bytes(original + b" \r\n" + tail)

    with caplog.at_level(logging.WARNING, logger="aigod.events.bus"):
        restarted = _start_bus(episode)

    assert path.read_bytes() == original
    assert any(
        record.levelno == logging.WARNING and "events.jsonl" in record.message
        for record in caplog.records
    )
    second = await restarted.publish_hub("note", text="second")
    assert second.seq == first.seq + 1
    assert _read_events(path) == [first, second]


async def test_restarts_with_unicode_separators_in_event_text(tmp_path) -> None:
    episode = Episode.create(tmp_path, "unicode", now=WALL)
    body = "one\u2028two\u2029three\u0085four"
    first = await _start_bus(episode).publish_hub("note", text=body)
    path = episode.path / "events.jsonl"
    assert body.encode("utf-8") in path.read_bytes()

    second = await _start_bus(episode).publish_hub("note", text="next")

    assert second.seq == first.seq + 1
    assert _read_events(path) == [first, second]


async def test_rejects_invalid_middle_line_without_truncating(tmp_path) -> None:
    episode = Episode.create(tmp_path, "corrupt", now=WALL)
    bus = _start_bus(episode)
    await bus.publish_hub("note", text="first")
    await bus.publish_hub("note", text="second")
    path = episode.path / "events.jsonl"
    first, _, rest = path.read_bytes().partition(b"\n")
    corrupted = first + b"\nbroken\n" + rest
    path.write_bytes(corrupted)

    with pytest.raises(HubError) as exc_info:
        _start_bus(episode)

    assert exc_info.value.code == HubErrorCode.INTERNAL
    assert path.read_bytes() == corrupted


@pytest.mark.parametrize("ending", [b"\r\n", b""], ids=["crlf", "unterminated"])
async def test_restarts_and_appends_at_line_boundary(tmp_path, ending: bytes) -> None:
    episode = Episode.create(tmp_path, "endings", now=WALL)
    first = await _start_bus(episode).publish_hub("note", text="first")
    path = episode.path / "events.jsonl"
    payload = path.read_bytes().removesuffix(b"\n")
    path.write_bytes(payload + ending)

    second = await _start_bus(episode).publish_hub("note", text="second")

    assert second.seq == first.seq + 1
    assert path.read_bytes().startswith(payload + (ending or b"\n"))
    assert _read_events(path) == [first, second]
