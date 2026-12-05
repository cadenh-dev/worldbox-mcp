"""Export a full or rough-cut episode timeline for editing."""

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.commands._support import add_config_argument, fail, load_config
from aigod.core.commands.subtitles import _find
from aigod.studio.cues._files import atomic_write_text
from aigod.studio.timeline import resolve_import
from aigod.studio.timeline.build import build_timeline
from aigod.studio.timeline.edl import write_edl
from aigod.studio.timeline.fcpxml import write_fcpxml
from aigod.studio.timeline.otio_writer import write_otio


def _timeline(args: argparse.Namespace) -> int:
    try:
        config = load_config(args)
        episode = _find(config.hub.episodes_dir, args.episode)
        model, report = build_timeline(
            episode, fps=args.fps, rough_cut=args.rough_cut, pad_s=args.pad
        )
        if report.warning:
            print(f"warning: {report.warning}", file=sys.stderr)
        exports = episode.path / "exports"
        exports.mkdir(parents=True, exist_ok=True)
        stem = "timeline_rough" if args.rough_cut else "timeline"
        for extension, write in (
            ("fcpxml", write_fcpxml),
            ("edl", write_edl),
            ("otio", write_otio),
        ):
            if args.format in ("all", extension):
                path = exports / f"{stem}.{extension}"
                if write(model, path) is False:
                    message = (
                        f"the video extra (opentimelineio) is unavailable: .{extension} not written"
                    )
                    if args.format == extension:
                        # The format was asked for by name: a skip is a failure.
                        print(message, file=sys.stderr)
                        return 1
                    print("Skipping .otio because the video extra (opentimelineio) is unavailable.")
                else:
                    print(path)
        sidecar = exports / "timeline_markers.json"
        markers = [asdict(marker) for marker in model.markers]
        atomic_write_text(sidecar, json.dumps(markers, ensure_ascii=False, indent=2) + "\n")
        script = exports / "resolve_import.py"
        atomic_write_text(script, Path(resolve_import.__file__).read_text(encoding="utf-8"))
        print(sidecar)
        print(script)
    except HubError as exc:
        return fail(exc)
    except OSError as exc:
        return fail(HubError(HubErrorCode.INTERNAL, f"timeline export failed: {exc}"))
    print(f"{model.fps} fps ({report.fps_source})")
    print(
        "Skipped cues: "
        + ", ".join(f"{reason}={count}" for reason, count in report.skipped.items())
    )
    return 0


def register(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("timeline", help="export an episode timeline for editing")
    parser.add_argument("episode", help="episode id or folder")
    parser.add_argument("--rough-cut", action="store_true", help="keep highlights and speech")
    parser.add_argument("--pad", type=float, default=3.0, help="seconds around each highlight")
    parser.add_argument("--fps", help="override recording fps, e.g. 30 or 30000/1001")
    parser.add_argument("--format", choices=("all", "otio", "fcpxml", "edl"), default="all")
    add_config_argument(parser)
    parser.set_defaults(handler=_timeline)
