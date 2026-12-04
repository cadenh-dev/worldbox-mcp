"""Atomic file rewrites that work on Windows and Linux (DECISIONS D-17)."""

from __future__ import annotations

import os
from pathlib import Path


def atomic_write_text(path: Path, text: str) -> None:
    """Replace `path` with `text` through a closed temp file and `os.replace`.

    The temp file is closed before the replace, so this never renames over
    an open file. A leftover temp file never masks the original error.
    """
    temp = path.with_name(path.name + ".tmp")
    try:
        with temp.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    finally:
        try:
            temp.unlink()
        except OSError:
            pass
