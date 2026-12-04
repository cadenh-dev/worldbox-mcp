"""Episode media paths. Traversal is rejected on every separator."""

from __future__ import annotations

from pathlib import Path

import pytest

from aigod.overlay.media import safe_media_path, safe_relative_parts

EPISODE = "20261203-194000-demo"


def _tree(tmp_path: Path) -> Path:
    episodes = tmp_path / "episodes"
    ep = episodes / EPISODE
    for folder in ("audio", "images", "exports", "other"):
        (ep / folder).mkdir(parents=True)
    (ep / "audio" / "hello.txt").write_text("hello", encoding="utf-8")
    (ep / "images" / "thumb.png").write_bytes(b"png")
    (ep / "exports" / "highlights.json").write_text("[]", encoding="utf-8")
    (ep / "other" / "hidden.txt").write_text("no", encoding="utf-8")
    (ep / "episode.json").write_text("{}", encoding="utf-8")
    (ep / "events.jsonl").write_text("", encoding="utf-8")
    (ep / "decisions.jsonl").write_text("", encoding="utf-8")
    (ep / "rules.json").write_text("{}", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("secret", encoding="utf-8")
    return episodes


def test_relative_file_is_readable(tmp_path: Path) -> None:
    episodes = _tree(tmp_path)
    found = safe_media_path(episodes, EPISODE, "audio/hello.txt")
    assert found is not None
    assert found.read_text(encoding="utf-8") == "hello"
    windows = safe_media_path(episodes, EPISODE, "audio\\hello.txt")
    assert windows == found
    assert safe_media_path(episodes, EPISODE, "images/thumb.png") is not None
    assert safe_media_path(episodes, EPISODE, "exports/highlights.json") is not None


@pytest.mark.parametrize(
    "relative",
    [
        "episode.json",
        "events.jsonl",
        "decisions.jsonl",
        "rules.json",
        "other/hidden.txt",
        "audio",
        "audio/",
    ],
)
def test_non_allowlisted_episode_paths_are_blocked(tmp_path: Path, relative: str) -> None:
    episodes = _tree(tmp_path)
    assert safe_relative_parts(relative) is None
    assert safe_media_path(episodes, EPISODE, relative) is None


@pytest.mark.parametrize(
    "relative",
    [
        "../secret.txt",
        "audio/../../secret.txt",
        "..\\..\\secret.txt",
        "audio\\..\\..\\secret.txt",
        "audio/..\\..\\secret.txt",
        "/etc/passwd",
        "\\etc\\passwd",
        "C:/Windows/win.ini",
        "C:\\Windows\\win.ini",
        "C:secret.txt",
        "\\\\server\\share\\secret.txt",
        "//server/share/secret.txt",
        "audio/\x00hello.txt",
    ],
)
def test_traversal_and_absolute_paths_are_blocked(tmp_path: Path, relative: str) -> None:
    episodes = _tree(tmp_path)
    assert safe_relative_parts(relative) is None
    assert safe_media_path(episodes, EPISODE, relative) is None


def test_bad_episode_id_is_blocked(tmp_path: Path) -> None:
    episodes = _tree(tmp_path)
    assert safe_media_path(episodes, "..", "audio/hello.txt") is None
    assert safe_media_path(episodes, "C:/episodes", "audio/hello.txt") is None


def test_symlink_escape_is_blocked(tmp_path: Path) -> None:
    episodes = _tree(tmp_path)
    link = episodes / EPISODE / "audio" / "link.txt"
    try:
        link.symlink_to(tmp_path / "secret.txt")
    except OSError:
        pytest.skip("symlinks are not available")
    assert safe_media_path(episodes, EPISODE, "audio/link.txt") is None
