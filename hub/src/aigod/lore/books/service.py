"""Provides `book_store` for hub-authored books (`data/books/`)."""

from __future__ import annotations

from aigod.contracts.config import HubConfig
from aigod.core.container import ServiceContainer
from aigod.lore.books.store import BookStore

# After bible_store (27) and before the MCP server (30).
PRIORITY = 28


def provide(container: ServiceContainer, config: HubConfig) -> None:
    """Register `book_store` in the service container."""
    container.set("book_store", BookStore(config.hub.data_dir))
