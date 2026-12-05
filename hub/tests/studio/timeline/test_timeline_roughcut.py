from fractions import Fraction

from aigod.studio.timeline.model import Clip, Marker, TimelineModel, Track
from aigod.studio.timeline.roughcut import cut_timeline, merge_ranges, remap


def test_range_merge_clamp_and_remap():
    ranges = merge_ranges([(9, 13), (2, 4), (-3, 3), (4.5, 8), (12, 13)], 10)
    assert ranges == [(0, 8), (9, 10)]
    assert [remap(time, ranges) for time in (-1, 0, 7, 8, 9, 9.5, 10)] == [
        None,
        0,
        7,
        None,
        8,
        8.5,
        None,
    ]


def test_cut_trims_audio_and_drops_markers(tmp_path):
    voice = tmp_path / "voice.wav"
    music = tmp_path / "music.wav"
    original = TimelineModel(
        "Episode",
        Fraction(30),
        1920,
        1080,
        360,
        [
            Track("A2", "audio", [Clip(voice, 45, 3, 210, "Voice")]),
            Track("A3", "audio", [Clip(music, 0, 0, 360, "Music")]),
        ],
        [
            Marker(90, 0, "Drop", "", "blue"),
            Marker(210, 90, "Keep", "", "red"),
        ],
    )
    cut = cut_timeline(original, [(1, 2), (6, 8)])
    assert cut.name == "Episode_rough"
    assert cut.duration_frames == 90
    assert cut.tracks[0].clips == [
        Clip(voice, 15, 3, 15, "Voice"),
        Clip(voice, 30, 138, 60, "Voice"),
    ]
    assert cut.tracks[1].clips == [
        Clip(music, 0, 30, 30, "Music"),
        Clip(music, 30, 180, 60, "Music"),
    ]
    assert cut.markers == [Marker(60, 30, "Keep", "", "red")]
    assert cut_timeline(original, []).duration_frames == 0
