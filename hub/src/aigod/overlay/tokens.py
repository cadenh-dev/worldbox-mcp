"""Dashboard and overlay websocket tokens.

`AIGOD_DASHBOARD_TOKEN` is the dashboard token from CONTRACTS.md.
`AIGOD_OVERLAY_TOKEN` is the overlay token named by the overlay server.
Neither value is logged.
"""

from __future__ import annotations

import hmac
import os
from collections.abc import Mapping

DASHBOARD_TOKEN_ENV = "AIGOD_DASHBOARD_TOKEN"
OVERLAY_TOKEN_ENV = "AIGOD_OVERLAY_TOKEN"

_TOKEN_ENVS = (DASHBOARD_TOKEN_ENV, OVERLAY_TOKEN_ENV)


def accepted_token(token: str, environ: Mapping[str, str] | None = None) -> bool:
    """True when `token` matches the dashboard token or the overlay token.

    Both configured tokens are compared, including after a match, so timing
    does not show which variable matched. A missing or blank variable is not
    a token.
    """
    env = os.environ if environ is None else environ
    presented = token.encode("utf-8")
    matched = False
    for name in _TOKEN_ENVS:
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
    if value is None or value.strip() == "":
        return None
    return value.encode("utf-8")
