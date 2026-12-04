"""Register the overlay sink, its routes, and the background bridges."""

from __future__ import annotations

import logging
import re
from pathlib import Path

from aigod.contracts.config import HubConfig
from aigod.core.container import ServiceContainer
from aigod.overlay.bridge import run_event_bridge, run_god_state
from aigod.overlay.paths import overlay_static_root
from aigod.overlay.routes import make_routes
from aigod.overlay.sink import OverlayHub
from aigod.overlay.titles import run_titles

# After core (0), which creates `http_routes`. The bridges look up ports when
# the tasks start, so a later service can still provide them.
PRIORITY = 20

_TOKEN_PARAM_RE = re.compile(r'([?&]token=)[^&\s"]*')


def redact_token_query(text: str) -> str:
    """Replace `token=` query values with `[redacted]`."""
    return _TOKEN_PARAM_RE.sub(r"\1[redacted]", text)


class TokenRedactionFilter(logging.Filter):
    """Redact `token=` query parameters from uvicorn access log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_token_query(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(
                redact_token_query(arg) if isinstance(arg, str) else arg for arg in record.args
            )
        elif isinstance(record.args, dict):
            record.args = {
                key: redact_token_query(value) if isinstance(value, str) else value
                for key, value in record.args.items()
            }
        return True


def install_access_log_filter(logger_name: str = "uvicorn.access") -> None:
    """Install `TokenRedactionFilter` once on `logger_name`."""
    access_logger = logging.getLogger(logger_name)
    if any(isinstance(existing, TokenRedactionFilter) for existing in access_logger.filters):
        return
    access_logger.addFilter(TokenRedactionFilter())


def provide(container: ServiceContainer, config: HubConfig) -> None:
    """Store `overlay_sink`, install log redaction, and append overlay routes."""
    install_access_log_filter()
    hub = OverlayHub()
    container.set("overlay_sink", hub)
    data_dir = Path(config.hub.data_dir)
    if container.contains("http_routes"):
        container.get("http_routes").extend(
            make_routes(
                hub,
                static_root=overlay_static_root(),
                episodes_dir=Path(config.hub.episodes_dir),
                data_dir=data_dir,
            )
        )

    async def events() -> None:
        await run_event_bridge(container, hub)

    async def gods() -> None:
        await run_god_state(container, hub, data_dir)

    async def titles() -> None:
        await run_titles(container, hub)

    container.add_task(events)
    container.add_task(gods)
    container.add_task(titles)
