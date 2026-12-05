import json
import wave
from datetime import UTC, datetime

import pytest

from aigod.core.episode import Episode


@pytest.fixture
def episode(tmp_path):
    return Episode.create(tmp_path, "test", now=datetime(2026, 1, 1, tzinfo=UTC))


@pytest.fixture
def write_cues(episode):
    def write(*cues, closed=False):
        path = episode.path / ("cues.closed.jsonl" if closed else "cues.jsonl")
        path.write_text("".join(json.dumps(cue) + "\n" for cue in cues), encoding="utf-8")

    return write


@pytest.fixture
def populated_episode(episode, write_cues):
    recording = episode.path / "test recording.mkv"
    recording.touch()
    episode.record.recording.file = str(recording)
    episode.save()
    with wave.open(str(episode.path / "audio" / "speak.wav"), "wb") as wav:
        wav.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        wav.writeframes(b"\x00\x00" * 12000)
    for name in ("custom.wav", "music.mp3", "sfx.wav"):
        (episode.path / "audio" / name).touch()
    write_cues({"cue_id": "raw", "kind": "chapter", "start_rec": 0, "text": "raw log"})
    write_cues(
        {"cue_id": "intro", "kind": "chapter", "start_rec": 0, "text": "Rise & fall"},
        {"cue_id": "speak", "kind": "speech", "start_rec": 1, "end_rec": 1.2, "text": "Hello"},
        {"cue_id": "missing", "kind": "speech", "start_rec": 2, "end_rec": 3},
        {
            "cue_id": "custom",
            "kind": "speech",
            "start_rec": 3,
            "audio_path": "audio/custom.wav",
        },
        {
            "cue_id": "effect",
            "kind": "sfx",
            "start_rec": 2,
            "end_rec": 3,
            "audio_path": "audio/sfx.wav",
        },
        {
            "cue_id": "music",
            "kind": "music",
            "start_rec": 4,
            "end_rec": 6,
            "audio_path": "audio/music.mp3",
        },
        {"cue_id": "nomedia", "kind": "music", "start_rec": 4, "end_rec": 5},
        {"cue_id": "gone", "kind": "sfx", "start_rec": 4, "end_rec": 5, "audio_path": "gone.wav"},
        closed=True,
    )
    highlight = {
        "highlight_id": "high",
        "score": 3.5,
        "title": "The turning point",
        "start_year": 10,
        "end_year": 12,
        "start_rec": 12,
        "end_rec": 14,
        "event_seqs": [],
        "gods": ["zeus"],
    }
    (episode.path / "exports" / "highlights.json").write_text(
        json.dumps([highlight, {**highlight, "highlight_id": "untimed", "start_rec": None}]),
        encoding="utf-8",
    )
    return episode
