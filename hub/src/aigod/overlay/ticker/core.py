"""Pure state and formatting for the overlay news ticker."""

from __future__ import annotations

from aigod.contracts.events import Event
from aigod.contracts.overlay import TickerItem, TickerMessage


def trim_ticker_text(text: str, max_length: int = 90) -> str:
    """Collapse whitespace and trim `text` to `max_length` on a word boundary."""
    cleaned = " ".join(text.split())
    if max_length <= 0 or not cleaned:
        return ""
    if len(cleaned) <= max_length:
        return cleaned
    if max_length == 1:
        return "…"

    limit = max_length - 1
    if cleaned[limit].isspace():
        prefix = cleaned[:limit].rstrip()
        if prefix:
            return f"{prefix}…"

    cut = cleaned[:limit].rfind(" ")
    prefix = cleaned[:cut].rstrip() if cut > 0 else cleaned[:limit]
    return f"{prefix}…"


def _event_god_id(event: Event) -> str | None:
    caused_by = event.caused_by
    if isinstance(caused_by, str) and caused_by and caused_by != "nature":
        return caused_by
    return None


class TickerState:
    """Keep the latest high-importance events for the bottom news ticker."""

    def __init__(
        self,
        max_items: int = 8,
        min_importance: int = 50,
        max_text: int = 90,
    ) -> None:
        self.max_items = max_items
        self.min_importance = min_importance
        self.max_text = max_text
        self._items: list[tuple[int, TickerItem]] = []
        self._seen_seqs: set[int] = set()

    def clear(self) -> None:
        """Reset state for a new episode."""
        self._items.clear()
        self._seen_seqs.clear()

    def add(self, event: Event) -> bool:
        """Record `event` when it qualifies. Return True if the ticker changed."""
        if not isinstance(event, Event):
            return False
        if self.max_items <= 0:
            return False
        if event.importance < self.min_importance:
            return False
        if event.seq in self._seen_seqs:
            return False

        text = trim_ticker_text(event.text, self.max_text)
        if not text:
            return False

        self._seen_seqs.add(event.seq)
        item = TickerItem(
            text=text,
            importance=event.importance,
            year=event.year,
            god_id=_event_god_id(event),
        )
        self._items.append((event.seq, item))
        self._items.sort(key=lambda entry: entry[0], reverse=True)
        if len(self._items) > self.max_items:
            del self._items[self.max_items :]
        return any(seq == event.seq for seq, _ in self._items)

    def message(self) -> TickerMessage:
        """Build the current `TickerMessage` payload."""
        return TickerMessage(type="ticker", items=[item for _, item in self._items])
