"""JSONL delimiters and error handling for episode logs and replay."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import BaseModel, ValidationError

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Attribution, Event, EventSource
from aigod.contracts.overlay import EventMessage
from aigod.core.episode import JsonlReader, JsonlWriter
from aigod.overlay.replay import load_replay


class TextRecord(BaseModel):
    text: str


async def test_writer_reader_round_trip_with_line_separators(tmp_path: Path) -> None:
    path = tmp_path / "records.jsonl"
    records = [
        TextRecord(text="a\u2028b\u2029c\u0085d\x0be\x0cf"),
        TextRecord(text="last\u2028record"),
    ]
    writer = JsonlWriter(path)
    for record in records:
        await writer.append(record)

    assert list(JsonlReader(path, TextRecord)) == records


@pytest.mark.parametrize("last_ending", [b"\r\n", b""])
def test_reader_accepts_crlf_and_unterminated_record(tmp_path: Path, last_ending: bytes) -> None:
    path = tmp_path / "records.jsonl"
    path.write_bytes(b'{"text":"first"}\r\n \t\r\n{"text":"last"}' + last_ending)

    assert list(JsonlReader(path, TextRecord)) == [
        TextRecord(text="first"),
        TextRecord(text="last"),
    ]


def test_reader_skips_torn_final_record_with_blank_lines(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "records.jsonl"
    path.write_bytes(b'{"text":"first"}\n{"text":"torn\n \t\r\n\n')

    assert list(JsonlReader(path, TextRecord)) == [TextRecord(text="first")]
    assert "skipping invalid trailing jsonl line" in caplog.text


def test_reader_raises_on_invalid_middle_record(tmp_path: Path) -> None:
    path = tmp_path / "records.jsonl"
    path.write_bytes(b'{"text":"first"}\n{"text":"torn\n \t\r\n{"text":"last"}')

    with pytest.raises(ValidationError):
        list(JsonlReader(path, TextRecord))


@pytest.mark.parametrize("tail", [b"", b"\n", b"\n \r\n\n"])
def test_reader_skips_a_torn_multibyte_final_record(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, tail: bytes
) -> None:
    path = tmp_path / "records.jsonl"
    # The last record is cut inside a two-byte UTF-8 character.
    path.write_bytes(b'{"text":"first"}\n{"text":"caf\xc3' + tail)

    assert list(JsonlReader(path, TextRecord)) == [TextRecord(text="first")]
    assert "skipping invalid trailing jsonl line" in caplog.text


def test_reader_raises_on_an_undecodable_middle_record(tmp_path: Path) -> None:
    path = tmp_path / "records.jsonl"
    path.write_bytes(b'{"text":"first"}\n{"text":"caf\xc3"}\n{"text":"last"}\n')

    with pytest.raises(UnicodeDecodeError):
        list(JsonlReader(path, TextRecord))


@pytest.fixture
def replay_event() -> Event:
    return Event(
        seq=1,
        type="king_killed",
        source=EventSource.game,
        year=142,
        game_time=10.0,
        wall_time=datetime(2026, 12, 3, 19, 40, tzinfo=UTC),
        text="King Bob\u2028was killed",
        params={},
        attribution=Attribution.none,
        importance=70,
    )


async def test_replay_loads_event_with_unicode_line_separator(
    tmp_path: Path, replay_event: Event
) -> None:
    path = tmp_path / "events.jsonl"
    await JsonlWriter(path).append(replay_event)

    (item,) = load_replay(path)
    assert isinstance(item.message.root, EventMessage)
    assert item.message.root.event == replay_event


def test_replay_error_counts_physical_lines(tmp_path: Path, replay_event: Event) -> None:
    path = tmp_path / "events.jsonl"
    path.write_bytes((replay_event.model_dump_json() + "\r\n \t\r\ninvalid").encode("utf-8"))

    with pytest.raises(HubError, match=r"replay line 3 is not JSON") as error:
        load_replay(path)
    assert error.value.code == HubErrorCode.BAD_ARGS
