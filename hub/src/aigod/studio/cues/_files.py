"""Atomic file rewrites that work on Windows and Linux (DECISIONS D-17)."""

from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path

# `os.replace` can fail on Windows while a reader holds the target open
# (sharing violation). Retry a few times before giving up.
_REPLACE_ATTEMPTS = 5
_REPLACE_RETRY_S = 0.05


def atomic_write_text(path: Path, text: str) -> None:
    """Replace `path` with `text` through a unique temp file and `os.replace`.

    The temp file is created by `mkstemp` in the same folder, so two
    concurrent writers never share a name. It is closed before the
    replace, and removed when the replace finally fails, so a leftover
    temp file never masks the original error.
    """
    path = Path(path)
    temp: Path | None = None
    try:
        fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
        temp = Path(temp_name)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        _replace_with_retry(temp, path)
    finally:
        if temp is not None:
            try:
                temp.unlink()
            except OSError:
                pass


def _replace_with_retry(temp: Path, path: Path) -> None:
    for attempt in range(_REPLACE_ATTEMPTS):
        try:
            os.replace(temp, path)
            return
        except PermissionError:
            if attempt == _REPLACE_ATTEMPTS - 1:
                raise
            time.sleep(_REPLACE_RETRY_S)
