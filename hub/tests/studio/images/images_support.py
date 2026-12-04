"""Shared test helpers for `tests/studio/images/`."""

from __future__ import annotations

import io
import struct
import zlib
from pathlib import Path

from PIL import Image, ImageDraw

from aigod.contracts.common import Emotion
from aigod.contracts.config import HubConfig
from aigod.contracts.studio import CharacterSheet, CreatedWith, Voice


def make_hub_config(
    tmp_path: Path, *, images_backend: str = "local_file", images_model: str | None = None
) -> HubConfig:
    """Build a minimal `HubConfig` pointing to temporary directories under `tmp_path`."""
    images: dict[str, str] = {"backend": images_backend}
    if images_model is not None:
        images["model"] = images_model
    return HubConfig.model_validate(
        {
            "hub": {
                "host": "127.0.0.1",
                "port": 8730,
                "episodes_dir": str(tmp_path / "episodes"),
                "data_dir": str(tmp_path / "data"),
            },
            "bridge": {"url": "http://127.0.0.1:8723", "token_env": "WORLDBOX_MCP_TOKEN"},
            "game": {"dir": str(tmp_path / "game"), "stats_db": str(tmp_path / "stats.s3db")},
            "events": {"poll_interval_s": 1.0},
            "snapshots": {"every_years": 25, "keep": 12, "pre_destructive": True},
            "obs": {"enabled": False, "url": "ws://127.0.0.1:4455", "password_env": "OBS_PASSWORD"},
            "tts": {"engine": "kokoro", "live_playback": False},
            "images": images,
        }
    )


def make_sheet(
    god_id: str = "ignis",
    *,
    name: str = "Ignis",
    appearance_prompt: str = "bust portrait of a deity made of embers",
    color_hex: str = "#E8572A",
    portraits: dict[Emotion, str] | None = None,
    seed: int | None = None,
    version: int = 1,
) -> CharacterSheet:
    """Build a valid `CharacterSheet` for portrait tests."""
    return CharacterSheet(
        god_id=god_id,
        name=name,
        title="Architect of Ash",
        domain="fire and renewal",
        personality="proud, impatient, secretly kind",
        appearance_prompt=appearance_prompt,
        color_hex=color_hex,
        voice=Voice(engine="kokoro", voice_id="am_adam", speed=1.0, pitch=0.0),
        catchphrases=["From ash, order."],
        portraits={} if portraits is None else portraits,
        created_with=CreatedWith(image_backend="local_file", model="pending", seed=seed),
        version=version,
    )


def make_png_bytes(
    width: int = 256,
    height: int = 256,
    *,
    fill: tuple[int, int, int, int] = (200, 90, 40, 255),
    transparent_margin: bool = True,
) -> bytes:
    """Create valid PNG bytes in memory using Pillow."""
    image = Image.new("RGBA", (width, height), (0, 0, 0, 0) if transparent_margin else fill)
    if transparent_margin:
        draw = ImageDraw.Draw(image)
        pad_x = max(1, width // 6)
        pad_y = max(1, height // 6)
        draw.ellipse((pad_x, pad_y, width - pad_x, height - pad_y), fill=fill)
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()


def make_huge_png_bytes(width: int = 65535, height: int = 65535) -> bytes:
    """Craft a 45-byte PNG header that claims `width`x`height`: Pillow's decompression bomb."""
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IEND", b"")


def _png_chunk(tag: bytes, payload: bytes) -> bytes:
    crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)


def write_hub_toml(config_dir: Path, *, backend: str = "solid_color", model: str = "") -> Path:
    """Write a complete `hub.toml` under `config_dir`."""
    config_dir.mkdir(parents=True, exist_ok=True)
    path = config_dir / "hub.toml"
    path.write_text(
        "\n".join(
            [
                "[hub]",
                'host = "127.0.0.1"',
                "port = 8730",
                'episodes_dir = "episodes"',
                'data_dir = "data"',
                "[bridge]",
                'url = "http://127.0.0.1:8723"',
                'token_env = "WORLDBOX_MCP_TOKEN"',
                "[game]",
                'dir = "C:/Games/worldbox"',
                'stats_db = "C:/stats.s3db"',
                "[events]",
                "poll_interval_s = 1.0",
                "[snapshots]",
                "every_years = 25",
                "keep = 12",
                "pre_destructive = true",
                "[obs]",
                "enabled = false",
                'url = "ws://127.0.0.1:4455"',
                'password_env = "OBS_PASSWORD"',
                "[tts]",
                'engine = "kokoro"',
                "live_playback = false",
                "[images]",
                f'backend = "{backend}"',
                f'model = "{model}"',
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    return path
