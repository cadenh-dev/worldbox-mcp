"""Build and atomically replace the static HTML wiki folder."""

from __future__ import annotations

import os
import re
import shutil
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.episode import Episode
from aigod.lore.wiki.model import WikiData, _resolve_data_dir, load_wiki_data
from aigod.lore.wiki.render import render_wiki

_REPLACE_BACKOFF_S = (0.02, 0.04, 0.06, 0.08, 0.10)
_WIKI_MARKER = ".aigod-wiki"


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
    ep = episode if isinstance(episode, Episode) else Episode.open(episode)
    target = Path(out_dir) if out_dir is not None else ep.path / "exports" / "wiki"
    resolved_target = target.resolve()
    protected = [ep.path, Path.cwd()]
    resolved_data_dir = _resolve_data_dir(ep.path, data_dir)
    if resolved_data_dir is not None:
        protected.append(resolved_data_dir)
    protected_paths = tuple(path.resolve() for path in protected)
    if _is_link(target) or any(path.is_relative_to(resolved_target) for path in protected_paths):
        raise _refuse_target(target)

    _data, files, report = plan_wiki(
        ep,
        out_dir=target,
        stats_path=stats_path,
        data_dir=data_dir,
    )
    _write_dir_atomic(resolved_target, files, protected_paths)
    return report


def _write_dir_atomic(
    target: Path, files: dict[str, str], protected_paths: tuple[Path, ...] = ()
) -> None:
    with _lock_target(target):
        _check_target(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        _remove_stale_dirs(target, protected_paths)
        _swap_wiki(target, files)


def _swap_wiki(target: Path, files: dict[str, str]) -> None:
    parent = target.parent
    tmp_dir = Path(tempfile.mkdtemp(prefix=f".{target.name}.", suffix=".tmp", dir=parent))
    backup_dir: Path | None = None
    try:
        (tmp_dir / _WIKI_MARKER).touch()
        resolved_tmp = tmp_dir.resolve()
        for rel_path, content in files.items():
            dest = tmp_dir / rel_path
            if (
                not rel_path
                or rel_path == _WIKI_MARKER
                or any(part in rel_path for part in ("/", "\\", "..", ":"))
                or dest.resolve().parent != resolved_tmp
            ):
                raise HubError(HubErrorCode.BAD_ARGS, f"invalid wiki page path {rel_path!r}")
            dest.write_text(content, encoding="utf-8", newline="\n")

        _check_target(target)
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


def _is_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def _refuse_target(target: Path) -> HubError:
    return HubError(HubErrorCode.BAD_ARGS, f"refusing to replace non-wiki folder {target}")


def _has_marker(path: Path) -> bool:
    marker = path / _WIKI_MARKER
    return marker.is_file() and not marker.is_symlink()


def _check_target(target: Path) -> None:
    if _is_link(target) or (
        target.exists()
        and (not target.is_dir() or (not _has_marker(target) and any(target.iterdir())))
    ):
        raise _refuse_target(target)


def _remove_stale_dirs(target: Path, protected_paths: tuple[Path, ...]) -> None:
    prefix = f".{target.name}."
    # Only the exact names this module generates: the tempfile.mkdtemp staging
    # folder and the `<pid>[-n].old` backup. A sibling target such as
    # `wiki.v2` never matches, because its suffix contains another dot.
    generated = re.compile(r"[a-z0-9_]{8}\.tmp|\d+(?:-\d+)?\.old")
    for sibling in target.parent.iterdir():
        if not sibling.name.startswith(prefix) or _is_link(sibling) or not sibling.is_dir():
            continue
        if any(path.is_relative_to(sibling) for path in protected_paths):
            continue
        suffix = sibling.name[len(prefix) :]
        if not generated.fullmatch(suffix):
            continue
        if _has_marker(sibling) or not any(sibling.iterdir()):
            # Best effort: a file still held open elsewhere must not block the build.
            shutil.rmtree(sibling, ignore_errors=True)


@contextmanager
def _lock_target(target: Path) -> Iterator[None]:
    # Keep the lock outside the export tree so its inode is stable across swaps.
    target_key = sha256(os.fsencode(os.path.normcase(target))).hexdigest()
    lock_path = Path(tempfile.gettempdir()) / f"aigod-wiki-{target_key}.lock"
    with lock_path.open("ab") as lock:
        try:
            if os.name == "nt":
                import msvcrt

                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise HubError(
                HubErrorCode.BAD_ARGS, f"wiki build already in progress for {target}"
            ) from exc
        yield


def _unused_backup_path(parent: Path, name: str) -> Path:
    candidate = parent / f".{name}.{os.getpid()}.old"
    suffix = 1
    while candidate.exists() or _is_link(candidate):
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
