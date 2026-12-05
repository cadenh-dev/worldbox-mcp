"""Build and atomically replace the static HTML wiki folder."""

from __future__ import annotations

import os
import shutil
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from aigod.core.episode import Episode
from aigod.lore.wiki.model import WikiData, load_wiki_data
from aigod.lore.wiki.render import render_wiki

_REPLACE_BACKOFF_S = (0.02, 0.04, 0.06, 0.08, 0.10)


@dataclass(frozen=True)
class BuildReport:
    """Summary returned by `plan_wiki` and `build_wiki`."""

    out_dir: Path
    pages: tuple[str, ...]
    skipped: dict[str, int]
    warnings: tuple[str, ...]


def plan_wiki(
    episode: Episode | str | Path,
    out_dir: str | Path | None = None,
    stats_path: str | Path | None = None,
    *,
    data_dir: str | Path | None = None,
) -> tuple[WikiData, dict[str, str], BuildReport]:
    """Load `WikiData`, render all files in memory, and return `(data, files, report)`."""
    ep = episode if isinstance(episode, Episode) else Episode.open(episode)
    target_dir = Path(out_dir) if out_dir is not None else ep.path / "exports" / "wiki"
    data = load_wiki_data(ep, data_dir=data_dir, stats_path=stats_path)
    files = render_wiki(data)
    report = BuildReport(
        out_dir=target_dir,
        pages=tuple(sorted(files)),
        skipped=dict(data.skipped),
        warnings=data.warnings,
    )
    return data, files, report


def build_wiki(
    episode: Episode | str | Path,
    out_dir: str | Path | None = None,
    stats_path: str | Path | None = None,
    *,
    data_dir: str | Path | None = None,
) -> BuildReport:
    """Render and atomically write the static HTML wiki to `out_dir`."""
    _data, files, report = plan_wiki(
        episode,
        out_dir=out_dir,
        stats_path=stats_path,
        data_dir=data_dir,
    )
    _write_dir_atomic(report.out_dir, files)
    return report


def _write_dir_atomic(target: Path, files: dict[str, str]) -> None:
    parent = target.parent
    parent.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(tempfile.mkdtemp(prefix=f".{target.name}.", suffix=".tmp", dir=parent))
    backup_dir: Path | None = None
    try:
        for rel_path, content in files.items():
            dest = tmp_dir / rel_path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(content, encoding="utf-8", newline="\n")

        if target.exists():
            backup_dir = _unused_backup_path(parent, target.name)
            _rename_with_retry(target, backup_dir)
        try:
            _rename_with_retry(tmp_dir, target)
        except Exception:
            if backup_dir is not None and backup_dir.exists() and not target.exists():
                try:
                    _rename_with_retry(backup_dir, target)
                except OSError:
                    pass
            raise
        if backup_dir is not None and backup_dir.exists():
            shutil.rmtree(backup_dir, ignore_errors=True)
    finally:
        if tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)


def _unused_backup_path(parent: Path, name: str) -> Path:
    candidate = parent / f".{name}.{os.getpid()}.old"
    suffix = 1
    while candidate.exists():
        candidate = parent / f".{name}.{os.getpid()}-{suffix}.old"
        suffix += 1
    return candidate


def _rename_with_retry(src: Path, dst: Path) -> None:
    for delay in _REPLACE_BACKOFF_S:
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            time.sleep(delay)
    os.replace(src, dst)
