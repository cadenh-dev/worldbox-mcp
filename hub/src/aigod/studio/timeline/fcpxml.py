"""Write FCPXML 1.9 with source-frame offsets for connected clips."""

import xml.etree.ElementTree as ET
from bisect import bisect_right
from pathlib import Path

from aigod.studio.cues._files import atomic_write_text
from aigod.studio.timeline.model import Clip, TimelineModel


def render_fcpxml(model: TimelineModel) -> str:
    def time(frames: int) -> str:
        return f"{frames / model.fps}s"

    root = ET.Element("fcpxml", version="1.9")
    resources = ET.SubElement(root, "resources")
    ET.SubElement(
        resources,
        "format",
        id="r1",
        frameDuration=time(1),
        width=str(model.width),
        height=str(model.height),
    )
    durations: dict[Path, int] = {}
    video = set()
    audio = set()
    for track in model.tracks:
        for clip in track.clips:
            (video if track.kind == "video" else audio).add(clip.media)
            end = clip.source_in_frame + clip.duration_frames
            durations[clip.media] = max(durations.get(clip.media, 0), end)
    refs = {}
    for index, (media, duration) in enumerate(durations.items(), 2):
        ref = refs[media] = f"r{index}"
        asset = ET.SubElement(
            resources,
            "asset",
            id=ref,
            name=media.stem,
            start="0s",
            duration=time(duration),
            hasVideo=str(int(media in video)),
            hasAudio=str(int(media in audio)),
        )
        if media in video:
            asset.set("format", "r1")
        ET.SubElement(asset, "media-rep", kind="original-media", src=media.absolute().as_uri())

    library = ET.SubElement(root, "library")
    event = ET.SubElement(library, "event", name=model.name)
    project = ET.SubElement(event, "project", name=model.name)
    sequence = ET.SubElement(
        project,
        "sequence",
        format="r1",
        duration=time(model.duration_frames),
        tcStart="0s",
        tcFormat="NDF",
    )
    spine = ET.SubElement(sequence, "spine")

    def add_clip(parent: ET.Element, clip: Clip, offset: int, **attrs: str) -> ET.Element:
        return ET.SubElement(
            parent,
            "asset-clip",
            name=clip.name,
            ref=refs[clip.media],
            offset=time(offset),
            start=time(clip.source_in_frame),
            duration=time(clip.duration_frames),
            **attrs,
        )

    anchors: list[tuple[int, int, ET.Element]] = []

    def add_gap(start: int, duration: int) -> None:
        gap = ET.SubElement(spine, "gap", offset=time(start), start="0s", duration=time(duration))
        anchors.append((start, 0, gap))

    end = 0
    for track in model.tracks:
        if track.kind != "video":
            continue
        for clip in track.clips:
            if clip.start_frame > end:
                add_gap(end, clip.start_frame - end)
            element = add_clip(spine, clip, clip.start_frame)
            anchors.append((clip.start_frame, clip.source_in_frame, element))
            end = clip.start_frame + clip.duration_frames
    if end < model.duration_frames:
        add_gap(end, model.duration_frames - end)

    starts = [start for start, _, _ in anchors]

    def anchor(frame: int) -> tuple[ET.Element, int]:
        start, source, element = anchors[bisect_right(starts, frame) - 1]
        return element, source + frame - start

    if anchors:
        for track in model.tracks:
            if track.name in ("A2", "A3"):
                lane, role = ("-1", "dialogue") if track.name == "A2" else ("-2", "effects")
                for clip in track.clips:
                    parent, offset = anchor(clip.start_frame)
                    add_clip(parent, clip, offset, lane=lane, audioRole=role)
        for marker in model.markers:
            parent, offset = anchor(marker.frame)
            attrs = {
                "start": time(offset),
                "duration": time(max(1, marker.duration_frames)),
                "value": marker.name,
            }
            if marker.color == "blue":
                ET.SubElement(parent, "chapter-marker", attrs, posterOffset="0s")
            else:
                ET.SubElement(parent, "marker", attrs, note=marker.note)

    ET.indent(root)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n'
        + ET.tostring(root, encoding="unicode")
        + "\n"
    )


def write_fcpxml(model: TimelineModel, path: Path) -> None:
    atomic_write_text(path, render_fcpxml(model))
