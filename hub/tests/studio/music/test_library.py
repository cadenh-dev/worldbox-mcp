"""Library tests: WP p08 acceptance (scan, extensions, deterministic pick, paths)."""

from __future__ import annotations

import logging
import os
import random
from pathlib import Path

import pytest

from aigod.studio.music import library as library_module
from aigod.studio.music.library import MusicLibrary, cue_audio_path
from aigod.studio.music.moods import Mood


def _write(root: Path, relative: str) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"audio")
    return path


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    """A library folder with tracks in two moods and two stingers."""
    music = tmp_path / "data" / "music"
    _write(music, "peace/calm-01.ogg")
    _write(music, "peace/calm-02.mp3")
    _write(music, "peace/notes.txt")  # not an audio extension
    _write(music, "peace/ignored/bundle.wav")  # only files directly in the folder
    _write(music, "war/battle-01.ogg")
    _write(music, "stingers/war_horn.ogg")
    _write(music, "stingers/choir.WAV")  # uppercase extension counts
    return tmp_path / "data"


def test_scan_lists_tracks_per_mood_sorted_and_filters(data_dir: Path) -> None:
    library = MusicLibrary(data_dir)
    assert [p.name for p in library.tracks(Mood.peace)] == ["calm-01.ogg", "calm-02.mp3"]
    assert [p.name for p in library.tracks("war")] == ["battle-01.ogg"]
    assert library.tracks(Mood.disaster) == []  # missing folder is empty
    assert library.stingers() == ["choir", "war_horn"]
    assert library.stinger_path("war_horn") == library.root / "stingers" / "war_horn.ogg"
    assert library.stinger_path("choir").name == "choir.WAV"
    assert library.stinger_path("nope") is None


def test_missing_library_is_empty(tmp_path: Path) -> None:
    library = MusicLibrary(tmp_path / "data")
    assert all(library.tracks(mood) == [] for mood in Mood)
    assert library.stingers() == []
    assert library.pick(Mood.peace, "ep-1", 1, None) is None


def test_rescan_at_most_every_30s(tmp_path: Path) -> None:
    music = tmp_path / "data" / "music"
    _write(music, "peace/a.ogg")
    clock = [0.0]
    library = MusicLibrary(tmp_path / "data", now=lambda: clock[0])
    assert [p.name for p in library.tracks(Mood.peace)] == ["a.ogg"]
    _write(music, "peace/b.ogg")
    clock[0] = 10.0
    assert [p.name for p in library.tracks(Mood.peace)] == ["a.ogg"]  # cached
    clock[0] = 31.0
    assert [p.name for p in library.tracks(Mood.peace)] == ["a.ogg", "b.ogg"]
    _write(music, "peace/c.ogg")
    clock[0] = 40.0
    assert [p.name for p in library.tracks(Mood.peace)] == ["a.ogg", "b.ogg"]  # still cached
    library.scan(force=True)
    assert [p.name for p in library.tracks(Mood.peace)] == ["a.ogg", "b.ogg", "c.ogg"]


def test_pick_is_deterministic_per_episode_mood_and_n(data_dir: Path) -> None:
    library = MusicLibrary(data_dir)
    tracks = library.tracks(Mood.peace)
    expected = random.Random(f"{'ep-1'}:{Mood.peace}:1").choice(tracks)
    first = library.pick(Mood.peace, "ep-1", 1, None)
    again = MusicLibrary(data_dir).pick(Mood.peace, "ep-1", 1, None)
    assert first == expected
    assert again == expected
    assert library.pick(Mood.peace, "ep-2", 1, None) == random.Random("ep-2:peace:1").choice(tracks)
    assert library.pick(Mood.peace, "ep-1", 2, None) == random.Random("ep-1:peace:2").choice(tracks)


def test_pick_never_repeats_previous_with_two_or_more_tracks(data_dir: Path) -> None:
    library = MusicLibrary(data_dir)
    tracks = library.tracks(Mood.peace)
    previous = library.track_id(tracks[0])
    for n in range(1, 10):
        picked = library.pick(Mood.peace, "ep-1", n, previous)
        assert picked is not None
        assert library.track_id(picked) != previous


def test_pick_with_a_single_track_may_repeat_it(data_dir: Path) -> None:
    library = MusicLibrary(data_dir)
    only = library.tracks(Mood.war)[0]
    picked = library.pick(Mood.war, "ep-1", 3, library.track_id(only))
    assert picked == only


def test_track_id_is_the_path_under_the_music_root(data_dir: Path) -> None:
    library = MusicLibrary(data_dir)
    track = library.tracks(Mood.peace)[0]
    assert library.track_id(track) == "peace/calm-01.ogg"


def test_cue_audio_path_is_relative_to_the_episode_folder(tmp_path: Path, data_dir: Path) -> None:
    episode_dir = tmp_path / "episodes" / "20261205-120000-demo"
    episode_dir.mkdir(parents=True)
    library = MusicLibrary(data_dir)
    track = library.tracks(Mood.peace)[0]
    result = cue_audio_path(track, episode_dir)
    assert result == Path(os.path.relpath(track, episode_dir)).as_posix()
    assert "\\" not in result


def test_cue_audio_path_absolute_fallback_warns_once(
    tmp_path: Path,
    data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    def boom(*args: object, **kwargs: object) -> str:
        raise ValueError("different drives")

    monkeypatch.setattr(os.path, "relpath", boom)
    monkeypatch.setattr(library_module, "_warned_absolute", False)
    library = MusicLibrary(data_dir)
    track = library.tracks(Mood.peace)[0]
    with caplog.at_level(logging.WARNING, logger="aigod.studio.music.library"):
        first = cue_audio_path(track, tmp_path / "episodes" / "x")
        second = cue_audio_path(track, tmp_path / "episodes" / "x")
    assert first == str(track)
    assert second == str(track)
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
