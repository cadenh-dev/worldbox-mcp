"""Tests for `aigod.studio.images.service`."""

from __future__ import annotations

from pathlib import Path

from images_support import make_hub_config

from aigod.contracts.ports import ImageBackend
from aigod.core.app import discover_service_modules
from aigod.core.container import ServiceContainer
from aigod.studio.characters import service as characters_service
from aigod.studio.images import LocalFileImages, OpenAIImages, SolidColorImages
from aigod.studio.images.service import PRIORITY, provide


def test_images_service_discovery_and_priority() -> None:
    names = [mod.__name__ for mod in discover_service_modules()]
    assert "aigod.studio.images.service" in names
    assert PRIORITY < characters_service.PRIORITY


def test_images_service_provides_configured_backend_without_side_effects(tmp_path: Path) -> None:
    for backend_name, expected_cls in (
        ("local_file", LocalFileImages),
        ("openai_images", OpenAIImages),
        ("solid_color", SolidColorImages),
    ):
        container = ServiceContainer()
        provide(container, make_hub_config(tmp_path, images_backend=backend_name))
        backend = container.get("image_backend")
        assert isinstance(backend, expected_cls)
        assert isinstance(backend, ImageBackend)
        assert container.task_factories == []
