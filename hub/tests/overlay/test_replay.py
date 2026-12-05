"""Fake-hub replay converts events and speech cues into overlay messages."""

from __future__ import annotations

from pathlib import Path

import pytest

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Event
from aigod.contracts.overlay import (
    EventMessage,
    GodStateMessage,
    SpeakEndMessage,
    SpeakStartMessage,
)
from aigod.contracts.studio import Cue
from aigod.core.cli import build_parser
from aigod.core.commands.dev import _fake_hub
from aigod.overlay.replay import load_replay, schedule_record, speech_duration

FIXTURE = Path(__file__).parent / "fixtures" / "replay.jsonl"


def _event(**overrides: object) -> Event:
    data: dict[str, object] = {
        "seq": 1,
        "type": "king_killed",
        "source": "game",
        "year": 142,
        "game_time": 10.0,
        "wall_time": "2026-12-03T19:40:00Z",
        "rec_time": 1.0,
        "text": "King Bob was killed",
        "params": {},
        "caused_by": "ignis",
        "attribution": "heuristic",
        "importance": 70,
    }
    data.update(overrides)
    return Event.model_validate(data)


def test_fixture_replay_converts_events_and_speech() -> None:
    items = load_replay(FIXTURE)
    duration = speech_duration("From ash, order.", None)
    kinds = [(item.at_s, item.message.root.type) for item in items]
    assert kinds == [
        (10.0, "event"),
        (20.0, "speak_start"),
        (20.0 + duration, "speak_end"),
        (30.0, "speak_start"),
        (32.5, "speak_end"),
        (40.0, "event"),
    ]
    first = items[0].message.root
    assert isinstance(first, EventMessage)
    assert first.event.type == "king_killed"
    assert first.event.importance == 70
    spoken = items[1].message.root
    assert isinstance(spoken, SpeakStartMessage)
    assert spoken.cue_id == "line-1"
    assert spoken.god_id == "ignis"
    assert spoken.text == "From ash, order."
    assert spoken.emotion == "angry"
    assert spoken.audio_url is None
    assert spoken.duration_s == duration
    ended = items[2].message.root
    assert isinstance(ended, SpeakEndMessage)
    assert ended.cue_id == "line-1"
    cue = items[3].message.root
    assert isinstance(cue, SpeakStartMessage)
    assert cue.cue_id == "line-2"
    assert cue.god_id == "mira"
    assert cue.duration_s == 2.5
    assert cue.audio_url is None
    last = items[5].message.root
    assert isinstance(last, EventMessage)
    assert last.event.type == "king_new"
    assert last.event.importance == 40


def test_loud_god_spoke_is_speech_only() -> None:
    event = _event(
        type="god_spoke",
        source="hub",
        attribution="direct",
        importance=90,
        text="Ignis spoke",
        params={"text": "Hi", "emotion": "pleased", "cue_id": "c9", "duration_s": 1.25},
    )
    items, _order = schedule_record(event, 0)
    assert [item.message.root.type for item in items] == ["speak_start", "speak_end"]
    assert items[1].at_s == event.rec_time + 1.25


def test_quiet_event_and_marker_cue_are_skipped() -> None:
    quiet, _order = schedule_record(
        _event(type="city_new", importance=25, text="A city", attribution="none", caused_by=None),
        0,
    )
    marker, _order = schedule_record(
        Cue.model_validate({"cue_id": "m", "kind": "marker", "start_rec": 1}),
        0,
    )
    assert quiet == []
    assert marker == []


def test_bad_replay_file(tmp_path: Path) -> None:
    missing = tmp_path / "missing.jsonl"
    with pytest.raises(HubError) as missing_error:
        load_replay(missing)
    assert missing_error.value.code == HubErrorCode.NOT_FOUND
    bad = tmp_path / "bad.jsonl"
    bad.write_text("{}\n", encoding="utf-8")
    with pytest.raises(HubError) as bad_error:
        load_replay(bad)
    assert bad_error.value.code == HubErrorCode.BAD_ARGS


def test_fake_hub_command_parses_replay_and_speed() -> None:
    parser = build_parser()
    args = parser.parse_args(
        ["dev", "fake-hub", "--replay", "events.jsonl", "--speed", "4", "--loop"]
    )
    assert args.handler is _fake_hub
    assert args.replay == "events.jsonl"
    assert args.speed == 4.0
    assert args.loop is True
    stopped = parser.parse_args(["dev", "fake-hub", "--speed", "0"])
    assert stopped.loop is False
    assert stopped.handler(stopped) == 2


def test_replay_accepts_god_state_with_and_without_rec_time(tmp_path: Path) -> None:
    import json

    line1 = json.dumps(
        {
            "type": "god_state",
            "rec_time": 5.5,
            "gods": [
                {
                    "god_id": "ignis",
                    "name": "Ignis",
                    "color_hex": "#E8572A",
                    "mana": 80,
                    "mana_max": 300,
                    "patron_kingdom_id": 1,
                    "patron_kingdom_name": "Aletalda",
                    "portrait_urls": {},
                    "cooldowns": {"major": 12},
                    "recent_actions": [{"tool": "cast", "ok": True, "year": 140, "cost": 50}],
                }
            ],
        }
    )
    line2 = json.dumps(
        {
            "type": "god_state",
            "gods": [
                {
                    "god_id": "mira",
                    "name": "Mira",
                    "color_hex": "#44AAFF",
                    "mana": 200,
                    "mana_max": 300,
                    "portrait_urls": {},
                }
            ],
        }
    )
    replay_file = tmp_path / "god_state.jsonl"
    replay_file.write_text(f"{line1}\n{line2}\n", encoding="utf-8")
    items = load_replay(replay_file)
    assert [(item.at_s, item.message.root.type) for item in items] == [
        (0.0, "god_state"),
        (5.5, "god_state"),
    ]
    first = items[0].message.root
    second = items[1].message.root
    assert isinstance(first, GodStateMessage)
    assert isinstance(second, GodStateMessage)
    assert first.gods[0].god_id == "mira"
    assert second.gods[0].patron_kingdom_name == "Aletalda"
    assert second.gods[0].recent_actions[0].tool == "cast"


@pytest.mark.parametrize(
    "line",
    [
        '{"type":"subtitle","text":"hi","duration_s":2.0}',
        '{"type":"clear","what":"all"}',
        '{"type":"title_card","title":"Era","duration_s":3.0,"style":"era"}',
        '{"type":"god_state","rec_time":-1,"gods":[]}',
        '{"type":"god_state","gods":"not-a-list"}',
    ],
)
def test_replay_rejects_other_overlay_types_and_invalid_god_state(
    tmp_path: Path, line: str
) -> None:
    replay_file = tmp_path / "bad_overlay.jsonl"
    replay_file.write_text(line + "\n", encoding="utf-8")
    with pytest.raises(HubError) as exc:
        load_replay(replay_file)
    assert exc.value.code == HubErrorCode.BAD_ARGS
