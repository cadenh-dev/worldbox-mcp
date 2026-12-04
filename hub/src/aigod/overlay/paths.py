"""Find the repository `overlay/` folder from the installed package."""

from __future__ import annotations

from pathlib import Path


def repo_root() -> Path:
    """Return the repository root that contains `AGENTS.md` and `overlay/`."""
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "AGENTS.md").is_file() and (parent / "overlay").is_dir():
            return parent
    raise RuntimeError("overlay folder not found above the hub package")


def overlay_static_root() -> Path:
    """Return the `overlay/` directory served as static pages."""
    return repo_root() / "overlay"
