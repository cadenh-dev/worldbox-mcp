# ruff: noqa: E501
import xml.etree.ElementTree as ET
from fractions import Fraction

import pytest

from aigod.studio.timeline.edl import write_edl
from aigod.studio.timeline.fcpxml import render_fcpxml, write_fcpxml
from aigod.studio.timeline.model import Clip, Marker, TimelineModel, Track
from aigod.studio.timeline.otio_writer import write_otio


@pytest.fixture
def model(tmp_path):
    recording = Clip(tmp_path / "capture one.mkv", 0, 30, 45, "Capture")
    voice = Clip(tmp_path / "voice.wav", 15, 0, 15, "Hello")
    music = Clip(tmp_path / "music.wav", 0, 0, 45, "Music")
    return TimelineModel(
        "Episode",
        Fraction(30000, 1001),
        1920,
        1080,
        45,
        [
            Track("V1", "video", [recording]),
            Track("A1", "audio", [recording]),
            Track("A2", "audio", [voice]),
            Track("A3", "audio", [music]),
        ],
        [Marker(0, 0, "Start", "", "blue"), Marker(31, 4, "Rise & fall", "score=2", "red")],
    )


def test_fcpxml_golden(model, tmp_path):
    path = tmp_path / "timeline.fcpxml"
    write_fcpxml(model, path)
    base = tmp_path.as_uri()
    expected = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE fcpxml>
<fcpxml version="1.9">
  <resources>
    <format id="r1" frameDuration="1001/30000s" width="1920" height="1080" />
    <asset id="r2" name="capture one" start="0s" duration="1001/400s" hasVideo="1" hasAudio="1" format="r1">
      <media-rep kind="original-media" src="{base}/capture%20one.mkv" />
    </asset>
    <asset id="r3" name="voice" start="0s" duration="1001/2000s" hasVideo="0" hasAudio="1">
      <media-rep kind="original-media" src="{base}/voice.wav" />
    </asset>
    <asset id="r4" name="music" start="0s" duration="3003/2000s" hasVideo="0" hasAudio="1">
      <media-rep kind="original-media" src="{base}/music.wav" />
    </asset>
  </resources>
  <library>
    <event name="Episode">
      <project name="Episode">
        <sequence format="r1" duration="3003/2000s" tcStart="0s" tcFormat="NDF">
          <spine>
            <asset-clip name="Capture" ref="r2" offset="0s" start="1001/1000s" duration="3003/2000s">
              <asset-clip name="Hello" ref="r3" offset="3003/2000s" start="0s" duration="1001/2000s" lane="-1" audioRole="dialogue" />
              <asset-clip name="Music" ref="r4" offset="1001/1000s" start="0s" duration="3003/2000s" lane="-2" audioRole="effects" />
              <chapter-marker start="1001/1000s" duration="1001/30000s" value="Start" posterOffset="0s" />
              <marker start="61061/30000s" duration="1001/7500s" value="Rise &amp; fall" note="score=2" />
            </asset-clip>
          </spine>
        </sequence>
      </project>
    </event>
  </library>
</fcpxml>
"""
    assert path.read_bytes() == expected.encode()
    assert ET.parse(path).find(".//marker").attrib["value"] == "Rise & fall"


def test_fcpxml_keeps_audio_without_recording(model):
    model.tracks[0].clips.clear()
    model.tracks[1].clips.clear()
    root = ET.fromstring(render_fcpxml(model))
    assert root.find(".//spine/gap/asset-clip").get("lane") == "-1"


def test_edl_golden(model, tmp_path):
    path = tmp_path / "timeline.edl"
    write_edl(model, path)
    assert (
        path.read_bytes()
        == b"""TITLE: Episode
FCM: NON-DROP FRAME

001  AX       AA/V C        00:00:01:00 00:00:02:15 00:00:00:00 00:00:01:15
* FROM CLIP NAME: capture one.mkv

* LOC: 00:00:00:00 BLUE Start
* LOC: 00:00:01:01 RED Rise & fall
"""
    )


def test_otio_round_trip(model, tmp_path):
    otio = pytest.importorskip("opentimelineio")
    path = tmp_path / "timeline.otio"
    assert write_otio(model, path)
    assert b"\r" not in path.read_bytes()
    restored = otio.adapters.read_from_file(str(path))
    assert restored.name == model.name
    assert [track.name for track in restored.tracks] == ["V1", "A1", "A2", "A3"]
    assert [track.kind for track in restored.tracks] == ["Video", "Audio", "Audio", "Audio"]
    for track, expected in zip(restored.tracks, model.tracks, strict=True):
        assert track.duration().value == pytest.approx(45)
        (clip,) = track.find_clips()
        original = expected.clips[0]
        assert clip.media_reference.target_url == original.media.as_uri()
        assert clip.source_range.start_time.value == original.source_in_frame
        assert clip.duration().value == original.duration_frames
        assert track.range_of_child(clip).start_time.value == original.start_frame
    marker = restored.tracks.markers[1]
    assert (marker.name, marker.color, marker.marked_range.start_time.value) == (
        "Rise & fall",
        "RED",
        31,
    )


def test_otio_keeps_overlapping_audio(model, tmp_path):
    otio = pytest.importorskip("opentimelineio")
    path = tmp_path / "timeline.otio"
    model.tracks[2].clips.append(Clip(tmp_path / "overlap.wav", 20, 0, 20, "Overlap"))
    assert write_otio(model, path)
    track = otio.adapters.read_from_file(str(path)).tracks[2]
    stack = track[0]
    assert isinstance(stack, otio.schema.Stack)
    assert [layer.range_of_child(layer[1]).start_time.value for layer in stack] == [15, 20]
