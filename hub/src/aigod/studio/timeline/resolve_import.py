"""Import an AiGod FCPXML export from the command line or Resolve's Scripts menu."""

import argparse
import importlib
import json
import os
import sys
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import url2pathname


def module_paths(platform, env):
    """Return the scripting Modules directory and optional shared-library path."""
    if platform == "win32":
        modules = (
            Path(env.get("PROGRAMDATA", "C:/ProgramData"))
            / "Blackmagic Design/DaVinci Resolve/Support/Developer/Scripting/Modules"
        )
        library = Path("C:/Program Files/Blackmagic Design/DaVinci Resolve/fusionscript.dll")
    elif platform == "darwin":
        modules = Path(
            "/Library/Application Support/Blackmagic Design/DaVinci Resolve"
            "/Developer/Scripting/Modules"
        )
        library = None
    else:
        modules = Path("/opt/resolve/Developer/Scripting/Modules")
        library = Path("/opt/resolve/libs/Fusion/fusionscript.so")
    api = env.get("RESOLVE_SCRIPT_API")
    if api:
        modules = Path(api)
        if (
            modules.name.lower() != "modules"
            and not (modules / "DaVinciResolveScript.py").is_file()
        ):
            modules /= "Modules"
    override = env.get("RESOLVE_SCRIPT_LIB")
    if override:
        library = Path(override)
    return modules, library


def project_name(existing, episode_id):
    names = set(existing)
    base = f"aigod_{episode_id}"
    name = base
    suffix = 2
    while name in names:
        name = f"{base}_{suffix}"
        suffix += 1
    return name


def connect():
    modules, library = module_paths(sys.platform, os.environ)
    if library is not None:
        os.environ.setdefault("RESOLVE_SCRIPT_LIB", str(library))
    sys.path.insert(0, str(modules))
    try:
        module = importlib.import_module("DaVinciResolveScript")
        return module.scriptapp("Resolve")
    finally:
        sys.path.pop(0)


def _file_path(uri):
    parts = urlsplit(uri)
    path = f"//{parts.netloc}{parts.path}" if parts.netloc else parts.path
    return url2pathname(path)


def _frames(seconds, fps):
    return round(Fraction(seconds.rstrip("s")) * fps)


def _markers(root, sidecar, fps):
    # Full and rough cuts share the sidecar path. Recover markers from this
    # cut's XML when another export has replaced the sidecar.
    markers = []
    for anchor in root.findall("./library/event/project/sequence/spine/*"):
        offset = _frames(anchor.get("offset", "0s"), fps) - _frames(anchor.get("start", "0s"), fps)
        for element in anchor:
            if element.tag in ("marker", "chapter-marker"):
                markers.append(
                    {
                        "frame": offset + _frames(element.attrib["start"], fps),
                        "duration_frames": _frames(element.attrib["duration"], fps),
                        "color": "blue" if element.tag == "chapter-marker" else "red",
                        "name": element.attrib["value"],
                        "note": element.get("note", ""),
                    }
                )
    if sidecar.is_file():
        entries = json.loads(sidecar.read_text(encoding="utf-8"))

        def times(items):
            return sorted(
                (item["frame"], max(1, item["duration_frames"]), item["name"], item["note"])
                for item in items
            )

        if times(entries) == times(markers):
            return entries
    return markers


def _import_subtitles(project, pool, timeline, path, rough):
    if not path.is_file():
        return
    items = pool.ImportMedia([str(path)])
    add_track = getattr(timeline, "AddTrack", None)
    append = getattr(pool, "AppendToTimeline", None)
    if items and not rough and add_track and append:
        if project.SetCurrentTimeline(timeline) and add_track("subtitle"):
            clip = {
                "mediaPoolItem": items[0],
                "trackIndex": timeline.GetTrackCount("subtitle"),
                "recordFrame": timeline.GetStartFrame(),
            }
            if append([clip]):
                return
    if rough:
        print(f"Subtitles use the original recording times. Retime {path.name} to the rough cut.")
    elif items:
        print(f"Drag {path.name} from the Media Pool onto a subtitle track at the timeline start.")
    else:
        print(f"Import {path} with File > Import > Subtitle, then place it at the timeline start.")


def import_episode(resolve, episode, rough=False):
    episode = Path(episode).resolve()
    exports = episode / "exports"
    stem = "timeline_rough" if rough else "timeline"
    filename = exports / f"{stem}.fcpxml"
    if not filename.is_file():
        raise ValueError(f"{filename} is missing. Export FCPXML with aigod timeline first.")
    root = ET.parse(filename).getroot()
    format_element = root.find("./resources/format")
    fps = 1 / Fraction(format_element.attrib["frameDuration"].rstrip("s"))
    episode_id = json.loads((episode / "episode.json").read_text(encoding="utf-8"))["episode_id"]
    manager = resolve.GetProjectManager()
    name = project_name(manager.GetProjectListInCurrentFolder() or [], episode_id)
    project = manager.CreateProject(name)
    if not project:
        raise ValueError(f"Resolve could not create project {name}.")
    setting = f"{float(fps):.3f}".rstrip("0").rstrip(".")
    if not project.SetSetting("timelineFrameRate", setting):
        raise ValueError(f"Resolve rejected the timeline frame rate {setting}.")
    pool = project.GetMediaPool()
    media = [_file_path(rep.attrib["src"]) for rep in root.findall("./resources/asset/media-rep")]
    if media:
        pool.ImportMedia(media)
    timeline_name = root.find("./library/event/project").attrib["name"]
    timeline = pool.ImportTimelineFromFile(
        str(filename), {"timelineName": timeline_name, "importSourceClips": False}
    )
    if not timeline:
        raise ValueError(f"Resolve could not import {filename}. Check the XML and linked media.")
    if not timeline.GetMarkers():
        for marker in _markers(root, exports / "timeline_markers.json", fps):
            added = timeline.AddMarker(
                marker["frame"],
                marker["color"].title(),
                marker["name"],
                marker["note"],
                max(1, marker["duration_frames"]),
            )
            if not added:
                print(
                    f"Resolve could not add marker {marker['name']!r} at frame {marker['frame']}."
                )
    _import_subtitles(project, pool, timeline, exports / "subtitles.srt", rough)
    print(f"Imported {timeline_name} into {name}.")
    return timeline


def _choose_episode():
    import tkinter
    from tkinter import filedialog

    root = tkinter.Tk()
    root.withdraw()
    try:
        path = filedialog.askopenfilename(
            title="Open the episode's timeline.fcpxml or timeline_rough.fcpxml",
            filetypes=[("FCPXML", "*.fcpxml")],
        )
    finally:
        root.destroy()
    if not path:
        return None, False
    path = Path(path)
    return path.parent.parent, path.stem == "timeline_rough"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("episode", type=Path, nargs="?")
    parser.add_argument("--rough", action="store_true")
    args = parser.parse_args(argv)
    try:
        resolve = connect()
    except (ImportError, OSError, SystemExit) as exc:
        print(
            "Could not load Resolve scripting. "
            f"Check RESOLVE_SCRIPT_API and RESOLVE_SCRIPT_LIB: {exc}",
            file=sys.stderr,
        )
        return 2
    if not resolve:
        print("DaVinci Resolve is not running or external scripting is disabled.", file=sys.stderr)
        return 2
    if args.episode is None:
        try:
            args.episode, selected_rough = _choose_episode()
            args.rough |= selected_rough
        except Exception as exc:
            print(
                f"Use python resolve_import.py <episode folder> [--rough]: {exc}", file=sys.stderr
            )
            return 1
        if args.episode is None:
            return 0
    try:
        import_episode(resolve, args.episode, args.rough)
    except (OSError, ValueError, KeyError, AttributeError, ET.ParseError) as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main([] if "fusion" in globals() else None))
