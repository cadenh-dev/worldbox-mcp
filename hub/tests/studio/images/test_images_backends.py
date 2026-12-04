"""Tests for `ImageBackend` implementations: `local_file`, `openai_images`, `solid_color`."""

from __future__ import annotations

import base64
import inspect
import io
import sys
import types
from pathlib import Path
from typing import Any

import httpx
import pytest
from images_support import make_huge_png_bytes, make_png_bytes
from PIL import Image

import aigod.studio.images.openai_images as openai_images_module
from aigod.contracts.common import Emotion
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.ports import ImageBackend
from aigod.studio.images import (
    DEFAULT_OPENAI_IMAGE_MODEL,
    LocalFileImages,
    OpenAIImages,
    SolidColorImages,
    create_image_backend,
)


def test_backends_implement_image_backend_protocol(tmp_path: Path) -> None:
    expected_params = ["self", "prompt", "width", "height", "seed"]
    for backend in (
        LocalFileImages(data_dir=tmp_path),
        OpenAIImages(),
        SolidColorImages(),
        create_image_backend("local_file", data_dir=tmp_path),
        create_image_backend("openai_images"),
        create_image_backend("solid_color"),
    ):
        assert isinstance(backend, ImageBackend)
        sig = inspect.signature(type(backend).generate)
        assert list(sig.parameters) == expected_params
        assert sig.parameters["seed"].default is None


def test_create_image_backend_rejects_unknown() -> None:
    with pytest.raises(HubError) as exc:
        create_image_backend("midjourney")
    assert exc.value.code == HubErrorCode.BAD_ARGS


async def test_solid_color_backend_renders_transparent_png_with_initials() -> None:
    backend = SolidColorImages()
    png_a = await backend.generate("Ignis fire deity, calm", 256, 256, seed=42)
    png_b = await backend.generate("Ignis fire deity, calm", 256, 256, seed=42)
    png_c = await backend.generate("Ignis fire deity, calm", 256, 256, seed=99)

    assert png_a == png_b
    assert png_a != png_c

    with Image.open(io.BytesIO(png_a)) as img:
        assert img.format == "PNG"
        assert img.mode == "RGBA"
        assert img.size == (256, 256)
        assert img.getpixel((0, 0))[3] == 0
        assert img.getpixel((128, 128))[3] == 255


async def test_solid_color_validates_inputs() -> None:
    with pytest.raises(HubError) as exc:
        SolidColorImages(color_hex="not-a-color")
    assert exc.value.code == HubErrorCode.BAD_ARGS

    backend = SolidColorImages()
    for kwargs in (
        {"prompt": "   ", "width": 256, "height": 256},
        {"prompt": "ok", "width": 0, "height": 256},
        {"prompt": "ok", "width": 256, "height": -1},
        {"prompt": "ok", "width": True, "height": 256},
    ):
        with pytest.raises(HubError) as err:
            await backend.generate(**kwargs)
        assert err.value.code == HubErrorCode.BAD_ARGS


async def test_local_file_backend_copies_and_validates_sizes(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    src_dir = data_dir / "gods" / "ignis" / "portraits_src"
    src_dir.mkdir(parents=True)

    valid_bytes = make_png_bytes(512, 512)
    (src_dir / "neutral.png").write_bytes(valid_bytes)
    (src_dir / "angry.png").write_bytes(make_png_bytes(32, 32))
    (src_dir / "pleased.png").write_bytes(b"")
    (src_dir / "shocked.png").write_bytes(b"not a png file")

    backend = LocalFileImages(data_dir=data_dir, god_id="ignis")
    copied = await backend.generate("bust portrait, calm", 1024, 1024)
    assert copied == valid_bytes

    # Too small -> BAD_ARGS
    with pytest.raises(HubError) as small_exc:
        await backend.generate("bust portrait, furious, glowing eyes", 1024, 1024)
    assert small_exc.value.code == HubErrorCode.BAD_ARGS
    assert "32x32" in small_exc.value.message

    # Empty -> BAD_ARGS
    with pytest.raises(HubError) as empty_exc:
        await backend.generate("bust portrait, warm smile", 1024, 1024)
    assert empty_exc.value.code == HubErrorCode.BAD_ARGS

    # Corrupt / non-PNG -> BAD_ARGS
    with pytest.raises(HubError) as bad_exc:
        await backend.generate("bust portrait, wide eyes", 1024, 1024)
    assert bad_exc.value.code == HubErrorCode.BAD_ARGS

    # Missing file -> NOT_FOUND
    (src_dir / "shocked.png").unlink()
    with pytest.raises(HubError) as missing_exc:
        await backend.generate("bust portrait, wide eyes", 1024, 1024)
    assert missing_exc.value.code == HubErrorCode.NOT_FOUND


async def test_local_file_backend_rejects_non_png_format_and_oversize_bytes(tmp_path: Path) -> None:
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    jpeg_buf = io.BytesIO()
    Image.new("RGB", (256, 256), (10, 20, 30)).save(jpeg_buf, format="JPEG")
    (src_dir / "neutral.png").write_bytes(jpeg_buf.getvalue())
    (src_dir / "angry.png").write_bytes(make_png_bytes(256, 256))

    backend = LocalFileImages(source_dir=src_dir, max_bytes=128)
    with pytest.raises(HubError) as fmt_exc:
        LocalFileImages(source_dir=src_dir)
        await LocalFileImages(source_dir=src_dir).generate("calm", 256, 256)
    assert fmt_exc.value.code == HubErrorCode.BAD_ARGS
    assert "expected PNG" in fmt_exc.value.message

    with pytest.raises(HubError) as size_exc:
        await backend.generate("furious, glowing eyes", 256, 256)
    assert size_exc.value.code == HubErrorCode.BAD_ARGS
    assert "max size" in size_exc.value.message


async def test_openai_images_import_guard_missing_key_and_redaction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret_key = "FAKE-KEY-NOT-REAL"
    backend = OpenAIImages(model=DEFAULT_OPENAI_IMAGE_MODEL, api_key=secret_key)
    assert secret_key not in repr(backend)
    assert secret_key not in str(backend)

    # Missing API key -> UNAUTHORIZED
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    no_key = OpenAIImages(environ={})
    with pytest.raises(HubError) as auth_exc:
        await no_key.generate("deity portrait", 1024, 1024)
    assert auth_exc.value.code == HubErrorCode.UNAUTHORIZED

    # Import guard when `openai` is unavailable -> INTERNAL with extra instructions
    monkeypatch.setitem(sys.modules, "openai", None)
    with pytest.raises(HubError) as import_exc:
        await backend.generate("deity portrait", 1024, 1024)
    assert import_exc.value.code == HubErrorCode.INTERNAL
    assert "uv sync --extra images" in import_exc.value.message


async def test_openai_images_fake_client_calls_images_generate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, Any]] = []
    sample_png = make_png_bytes(256, 256)
    encoded = base64.b64encode(sample_png).decode("ascii")

    class _FakeImagesResource:
        async def generate(self, **kwargs: Any) -> Any:
            calls.append(kwargs)
            return types.SimpleNamespace(data=[types.SimpleNamespace(b64_json=encoded, url=None)])

    class _FakeAsyncOpenAI:
        def __init__(self, **kwargs: Any) -> None:
            self.init_kwargs = kwargs
            self.images = _FakeImagesResource()

        async def close(self) -> None:
            return None

    fake_openai = types.ModuleType("openai")
    fake_openai.AsyncOpenAI = _FakeAsyncOpenAI  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "openai", fake_openai)
    monkeypatch.setenv("OPENAI_API_KEY", "FAKE-KEY-NOT-REAL")

    backend = OpenAIImages(model="gpt-image-1")
    out = await backend.generate("fire deity, calm", 1024, 1024, seed=1234)
    assert out == sample_png
    assert calls == [
        {
            "model": "gpt-image-1",
            "prompt": "fire deity, calm",
            "size": "1024x1024",
            "n": 1,
            "background": "transparent",
            "output_format": "png",
        }
    ]

    dalle = OpenAIImages(model="dall-e-3")
    await dalle.generate("fire deity, wide eyes", 1024, 1024)
    assert calls[1]["response_format"] == "b64_json"
    assert "background" not in calls[1]


async def test_openai_images_optional_extra() -> None:
    pytest.importorskip("openai")
    backend = OpenAIImages()
    assert isinstance(backend, ImageBackend)
    assert backend.backend_name == "openai_images"
    assert Emotion.neutral.value == "neutral"


def _install_fake_openai(monkeypatch: pytest.MonkeyPatch, exc: BaseException) -> None:
    """Install a fake `openai` module whose `images.generate` raises `exc`."""

    class _FailingImages:
        async def generate(self, **kwargs: Any) -> Any:
            raise exc

    class _FakeAsyncOpenAI:
        def __init__(self, **kwargs: Any) -> None:
            self.images = _FailingImages()

        async def close(self) -> None:
            return None

    module = types.ModuleType("openai")
    module.AsyncOpenAI = _FakeAsyncOpenAI  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "openai", module)


def _install_fake_openai_url(monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    """Install a fake `openai` module that answers with an image URL."""

    class _UrlImages:
        async def generate(self, **kwargs: Any) -> Any:
            return types.SimpleNamespace(data=[types.SimpleNamespace(b64_json=None, url=url)])

    class _FakeAsyncOpenAI:
        def __init__(self, **kwargs: Any) -> None:
            self.images = _UrlImages()

        async def close(self) -> None:
            return None

    module = types.ModuleType("openai")
    module.AsyncOpenAI = _FakeAsyncOpenAI  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "openai", module)


def _patch_http_client(monkeypatch: pytest.MonkeyPatch, response: httpx.Response) -> None:
    """Replace `httpx.AsyncClient` so the URL download never touches the network."""

    class _FakeClient:
        async def __aenter__(self) -> _FakeClient:
            return self

        async def __aexit__(self, *args: object) -> bool:
            return False

        async def get(self, url: str) -> httpx.Response:
            return response

    def _factory(**kwargs: Any) -> _FakeClient:
        return _FakeClient()

    monkeypatch.setattr(openai_images_module.httpx, "AsyncClient", _factory)


async def test_openai_images_maps_sdk_failures_to_sanitized_hub_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _RateLimited(Exception):
        status_code = 429

    class _ServerError(Exception):
        status_code = 500

    monkeypatch.setenv("OPENAI_API_KEY", "FAKE-KEY-NOT-REAL")
    cases: list[tuple[BaseException, HubErrorCode]] = [
        (_RateLimited("too many requests for FAKE-KEY-NOT-REAL"), HubErrorCode.RATE_LIMITED),
        (_ServerError("server exploded"), HubErrorCode.INTERNAL),
        (RuntimeError("auth failed for FAKE-KEY-NOT-REAL"), HubErrorCode.INTERNAL),
    ]
    for error, expected in cases:
        _install_fake_openai(monkeypatch, error)
        with pytest.raises(HubError) as caught:
            await OpenAIImages(model="gpt-image-1").generate("deity portrait", 1024, 1024)
        assert caught.value.code == expected
        assert "FAKE-KEY-NOT-REAL" not in caught.value.message
        assert "sk-" not in caught.value.message
        assert caught.value.__cause__ is error


async def test_openai_images_downloads_a_url_response(monkeypatch: pytest.MonkeyPatch) -> None:
    sample_png = make_png_bytes(256, 256)
    url = "https://images.example.invalid/signed.png?token=FAKE-KEY-NOT-REAL"
    _install_fake_openai_url(monkeypatch, url)
    _patch_http_client(
        monkeypatch, httpx.Response(200, content=sample_png, request=httpx.Request("GET", url))
    )
    monkeypatch.setenv("OPENAI_API_KEY", "FAKE-KEY-NOT-REAL")

    out = await OpenAIImages(model="dall-e-3").generate("fire deity, calm", 1024, 1024)
    assert out == sample_png


async def test_openai_images_url_download_failure_is_sanitized(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url = "https://images.example.invalid/signed.png?token=FAKE-KEY-NOT-REAL"
    _install_fake_openai_url(monkeypatch, url)
    _patch_http_client(monkeypatch, httpx.Response(429, request=httpx.Request("GET", url)))
    monkeypatch.setenv("OPENAI_API_KEY", "FAKE-KEY-NOT-REAL")

    with pytest.raises(HubError) as caught:
        await OpenAIImages(model="dall-e-3").generate("fire deity, calm", 1024, 1024)
    assert caught.value.code == HubErrorCode.RATE_LIMITED
    assert "FAKE-KEY-NOT-REAL" not in caught.value.message
    assert "signed.png" not in caught.value.message


async def test_local_file_backend_rejects_a_decompression_bomb_header(tmp_path: Path) -> None:
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    (src_dir / "neutral.png").write_bytes(make_huge_png_bytes())

    backend = LocalFileImages(source_dir=src_dir)
    with pytest.raises(HubError) as caught:
        await backend.generate("calm", 256, 256)
    assert caught.value.code == HubErrorCode.BAD_ARGS
    assert "invalid image data" in caught.value.message
