"""Portrait HTTP route, path safety, URL helpers, and two-god replay fixture."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from PIL import Image
from starlette.applications import Starlette
from starlette.testclient import TestClient

from aigod.contracts.common import Emotion
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.overlay import SpeakEndMessage, SpeakStartMessage
from aigod.contracts.studio import CharacterSheet
from aigod.overlay.portraits import (
    make_portrait_routes,
    portrait_url,
    portrait_urls_for_god,
    portrait_urls_for_sheet,
    safe_portrait_path,
)
from aigod.overlay.replay import load_replay

TWO_GODS_FIXTURE = Path(__file__).parent.parent / "fixtures" / "overlay" / "two_gods.jsonl"


def _png_bytes(color: tuple[int, int, int, int] = (232, 87, 42, 255)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGBA", (8, 8), color).save(buf, format="PNG")
    return buf.getvalue()


def _data_tree(tmp_path: Path) -> tuple[Path, bytes]:
    data_dir = tmp_path / "data"
    ignis_dir = data_dir / "gods" / "ignis"
    portraits = ignis_dir / "portraits"
    portraits_src = ignis_dir / "portraits_src"
    portraits.mkdir(parents=True)
    portraits_src.mkdir(parents=True)

    png = _png_bytes()
    (portraits / "neutral.png").write_bytes(png)
    (portraits / "angry.png").write_bytes(_png_bytes((200, 40, 20, 255)))
    (portraits / "happy.png").write_bytes(png)
    (portraits / "note.txt").write_text("not-an-emotion", encoding="utf-8")
    (portraits_src / "neutral.png").write_bytes(png)
    (ignis_dir / "character.json").write_text('{"god_id":"ignis"}\n', encoding="utf-8")
    (ignis_dir / "journal.jsonl").write_text('{"entry":1}\n', encoding="utf-8")
    (data_dir / "secret.png").write_bytes(png)
    (tmp_path / "outside.png").write_bytes(png)
    return data_dir, png


def _app(data_dir: Path) -> Starlette:
    return Starlette(routes=make_portrait_routes(data_dir))


def test_existing_portrait_is_served_as_png(tmp_path: Path) -> None:
    data_dir, png = _data_tree(tmp_path)
    with TestClient(_app(data_dir)) as client:
        response = client.get("/portraits/ignis/neutral.png")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/png")
    assert response.content == png


def test_portrait_revalidates_after_replacement(tmp_path: Path) -> None:
    data_dir, _ = _data_tree(tmp_path)
    url = "/portraits/ignis/neutral.png"
    with TestClient(_app(data_dir)) as client:
        original = client.get(url)
        assert original.headers["cache-control"] == "no-cache"
        etag = original.headers["etag"]
        headers = {"If-None-Match": f'"old", W/{etag}'}
        cached = client.get(url, headers=headers)
        assert cached.status_code == 304
        assert cached.content == b""
        assert cached.headers["etag"] == etag
        assert cached.headers["cache-control"] == "no-cache"

        replacement = _png_bytes((0, 0, 0, 0))
        (data_dir / "gods/ignis/portraits/neutral.png").write_bytes(replacement)
        changed = client.get(url, headers=headers)
        assert changed.status_code == 200
        assert changed.content == replacement
        assert changed.headers["etag"] != etag


def test_missing_god_or_emotion_is_404(tmp_path: Path) -> None:
    data_dir, _png = _data_tree(tmp_path)
    with TestClient(_app(data_dir)) as client:
        missing_god = client.get("/portraits/mira/neutral.png")
        missing_emotion = client.get("/portraits/ignis/pleased.png")
        unknown_emotion = client.get("/portraits/ignis/happy.png")
    assert missing_god.status_code == 404
    assert missing_emotion.status_code == 404
    assert unknown_emotion.status_code == 404


def test_only_files_under_god_portraits_are_served(tmp_path: Path) -> None:
    data_dir, _png = _data_tree(tmp_path)
    with TestClient(_app(data_dir)) as client:
        sheet = client.get("/portraits/ignis/character.json")
        journal = client.get("/portraits/ignis/journal.jsonl")
        src_img = client.get("/portraits/ignis/portraits_src/neutral.png")
        parent_src = client.get("/portraits/ignis/../portraits_src/neutral.png")
        non_emotion_txt = client.get("/portraits/ignis/note.txt")
        nested = client.get("/portraits/ignis/sub/neutral.png")
        wrong_case = client.get("/portraits/ignis/NEUTRAL.PNG")
    for resp in (sheet, journal, src_img, parent_src, non_emotion_txt, nested, wrong_case):
        assert resp.status_code == 404


@pytest.mark.parametrize(
    "url_path",
    [
        "/portraits/../secret.png",
        "/portraits/%2e%2e/secret.png",
        "/portraits/ignis/../character.json",
        "/portraits/ignis/../../outside.png",
        "/portraits/ignis/%2e%2e/character.json",
        "/portraits/ignis/%2e%2e/%2e%2e/outside.png",
        "/portraits/ignis/..%2fcharacter.json",
        "/portraits/ignis/%252e%252e%252fcharacter.json",
        "/portraits/ignis/..%5Ccharacter.json",
        "/portraits/ignis/..%5C..%5Coutside.png",
        "/portraits/..%5C..%5Coutside.png",
        "/portraits/ignis/C:/Windows/win.ini",
        "/portraits/ignis/C:%5CWindows%5Cwin.ini",
        "/portraits/C:%5CWindows%5Cwin.ini",
        "/portraits/ignis/%5C%5Cserver%5Cshare%5Cneutral.png",
        "/portraits/%5C%5Cserver%5Cshare%5Cneutral.png",
        "/portraits/ignis//etc/passwd",
        "/portraits/Ignis/neutral.png",
    ],
)
def test_portrait_http_blocks_traversal_and_unsafe_paths(tmp_path: Path, url_path: str) -> None:
    data_dir, _png = _data_tree(tmp_path)
    with TestClient(_app(data_dir)) as client:
        response = client.get(url_path)
    assert response.status_code == 404


@pytest.mark.parametrize(
    ("god_id", "filename"),
    [
        ("..", "neutral.png"),
        ("../ignis", "neutral.png"),
        ("ignis\\..", "neutral.png"),
        ("C:", "neutral.png"),
        ("ignis", "../character.json"),
        ("ignis", "..\\character.json"),
        ("ignis", "C:\\Windows\\win.ini"),
        ("ignis", "C:/Windows/win.ini"),
        ("ignis", "\\\\server\\share\\neutral.png"),
        ("ignis", "//server/share/neutral.png"),
        ("ignis", "neutral.png\x00.png"),
        ("ignis", "portraits/neutral.png"),
        ("ignis", "happy.png"),
    ],
)
def test_safe_portrait_path_rejects_unsafe_inputs(
    tmp_path: Path, god_id: str, filename: str
) -> None:
    data_dir, _png = _data_tree(tmp_path)
    assert safe_portrait_path(data_dir, god_id, filename) is None


def test_symlink_escape_is_blocked(tmp_path: Path) -> None:
    data_dir, _png = _data_tree(tmp_path)
    portraits = data_dir / "gods" / "ignis" / "portraits"
    escaped_file = portraits / "pleased.png"
    escaped_dir_god = data_dir / "gods" / "mira"
    escaped_dir_god.mkdir(parents=True)
    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir()
    (outside_dir / "neutral.png").write_bytes(_png_bytes())
    try:
        escaped_file.symlink_to(tmp_path / "outside.png")
        (escaped_dir_god / "portraits").symlink_to(outside_dir, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks are not available")
    assert safe_portrait_path(data_dir, "ignis", "pleased.png") is None
    assert safe_portrait_path(data_dir, "mira", "neutral.png") is None


def test_portrait_url_helpers_point_to_route(tmp_path: Path) -> None:
    data_dir, _png = _data_tree(tmp_path)
    assert portrait_url("ignis", Emotion.angry) == "/portraits/ignis/angry.png"
    assert portrait_url("ignis", "neutral") == "/portraits/ignis/neutral.png"
    with pytest.raises(HubError) as exc:
        portrait_url("../bad", "neutral")
    assert exc.value.code == HubErrorCode.BAD_ARGS

    sheet = CharacterSheet(
        god_id="ignis",
        name="Ignis",
        title="Architect of Ash",
        domain="fire",
        personality="proud",
        appearance_prompt="ember bust",
        color_hex="#E8572A",
        voice={"engine": "kokoro", "voice_id": "am_adam"},
        catchphrases=["From ash, order."],
        portraits={
            Emotion.neutral: "portraits/neutral.png",
            Emotion.angry: "portraits/angry.png",
            Emotion.pleased: "portraits/pleased.png",
        },
        created_with={"image_backend": "local_file", "model": "none"},
        version=1,
    )
    assert portrait_urls_for_sheet(sheet) == {
        Emotion.neutral: "/portraits/ignis/neutral.png",
        Emotion.angry: "/portraits/ignis/angry.png",
        Emotion.pleased: "/portraits/ignis/pleased.png",
    }
    assert portrait_urls_for_sheet(sheet, data_dir=data_dir) == {
        Emotion.neutral: "/portraits/ignis/neutral.png",
        Emotion.angry: "/portraits/ignis/angry.png",
    }
    assert portrait_urls_for_god("ignis", data_dir) == {
        Emotion.neutral: "/portraits/ignis/neutral.png",
        Emotion.angry: "/portraits/ignis/angry.png",
    }


def test_two_gods_replay_fixture_is_valid_and_alternates_speakers() -> None:
    items = load_replay(TWO_GODS_FIXTURE)
    speeches = [
        item.message.root
        for item in items
        if isinstance(item.message.root, SpeakStartMessage | SpeakEndMessage)
    ]
    starts = [msg for msg in speeches if isinstance(msg, SpeakStartMessage)]
    ends = [msg for msg in speeches if isinstance(msg, SpeakEndMessage)]
    assert [msg.god_id for msg in starts] == ["ignis", "mira", "ignis", "mira"]
    assert [msg.emotion for msg in starts] == [
        Emotion.angry,
        Emotion.pleased,
        Emotion.shocked,
        Emotion.neutral,
    ]
    assert len(ends) == 4
    assert [msg.cue_id for msg in ends] == [msg.cue_id for msg in starts]
