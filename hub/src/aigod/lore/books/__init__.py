"""Hub-side book storage and metadata (l01)."""

from aigod.lore.books.store import (
    BOOK_RATE_LIMIT_YEARS,
    TEXT_MAX_LEN,
    TEXT_MIN_LEN,
    TITLE_MAX_LEN,
    TITLE_MIN_LEN,
    BookKind,
    BookStore,
    clean_book_text,
    clean_book_title,
)

__all__ = [
    "BOOK_RATE_LIMIT_YEARS",
    "BookKind",
    "BookStore",
    "TEXT_MAX_LEN",
    "TEXT_MIN_LEN",
    "TITLE_MAX_LEN",
    "TITLE_MIN_LEN",
    "clean_book_text",
    "clean_book_title",
]
