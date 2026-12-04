"""Dashboard and overlay websocket tokens.

`AIGOD_DASHBOARD_TOKEN` is valid for every page (overlay, tree, dashboard).
`AIGOD_OVERLAY_TOKEN` is valid only for overlay and tree pages.
Neither value is logged.
"""

from __future__ import annotations

import hmac
import os
from collections.abc import Mapping

from aigod.contracts.overlay import OverlayPage

DASHBOARD_TOKEN_ENV = "AIGOD_DASHBOARD_TOKEN"
OVERLAY_TOKEN_ENV = "AIGOD_OVERLAY_TOKEN"

_PAGE_TOKEN_ENVS: dict[OverlayPage, tuple[str, ...]] = {
    OverlayPage.overlay: (DASHBOARD_TOKEN_ENV, OVERLAY_TOKEN_ENV),
    OverlayPage.tree: (DASHBOARD_TOKEN_ENV, OVERLAY_TOKEN_ENV),
    OverlayPage.dashboard: (DASHBOARD_TOKEN_ENV,),
}


def has_any_token(environ: Mapping[str, str] | None = None) -> bool:
    """True when at least one overlay or dashboard token env var is configured."""
    env = os.environ if environ is None else environ
    return (
        _secret(env.get(DASHBOARD_TOKEN_ENV)) is not None
        or _secret(env.get(OVERLAY_TOKEN_ENV)) is not None
    )


def accepted_token(
    token: str,
    page: OverlayPage = OverlayPage.overlay,
    environ: Mapping[str, str] | None = None,
) -> bool:
    """True when `token` matches an env token permitted for `page`.

    Every allowed env token for `page` is compared, including after a match, so
    timing does not show which variable matched. Missing or blank values never
    match.
    """
    if not isinstance(token, str) or token.strip() == "":
        return False
    env = os.environ if environ is None else environ
    presented = token.encode("utf-8")
    allowed_envs = _PAGE_TOKEN_ENVS.get(page, (DASHBOARD_TOKEN_ENV,))
    matched = False
    for name in allowed_envs:
        secret = _secret(env.get(name))
        if secret is None:
            hmac.compare_digest(presented, presented)
            continue
        if len(secret) != len(presented):
            hmac.compare_digest(secret, secret)
            continue
        if hmac.compare_digest(secret, presented):
            matched = True
    return matched


def _secret(value: str | None) -> bytes | None:
    if value is None:
        return None
    stripped = value.strip()
    if stripped == "":
        return None
    return stripped.encode("utf-8")
