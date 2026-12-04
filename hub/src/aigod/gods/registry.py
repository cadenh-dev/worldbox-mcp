"""God identities, bearer tokens, and patron kingdoms."""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass, replace

from aigod.contracts.common import Role
from aigod.contracts.config import GodConfig, GodsFile
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.ports import BridgePort
from aigod.gods.patrons import kingdom_sizes

logger = logging.getLogger(__name__)

DASHBOARD_TOKEN_ENV = "AIGOD_DASHBOARD_TOKEN"
HUMAN_GOD_ID = "human"


@dataclass(frozen=True, slots=True)
class GodIdentity:
    """One caller. `config` is the `gods.toml` entry, or the synthetic human."""

    god_id: str
    role: Role
    patron_kingdom_id: int | None
    config: GodConfig


class GodRegistry:
    """Tokens from the environment, and the kill switch.

    A god whose `token_env` is unset is disabled and cannot authenticate.
    `by_token` compares the presented bearer with every stored token.
    `AIGOD_DASHBOARD_TOKEN` maps to a synthetic human (`god_id` `human`).
    The registry's repr and logs never include a token value.
    """

    def __init__(
        self,
        gods: GodsFile | None = None,
        *,
        environ: Mapping[str, str] | None = None,
    ) -> None:
        env = os.environ if environ is None else environ
        self._order: list[str] = []
        self._identities: dict[str, GodIdentity] = {}
        self._secrets: dict[str, bytes] = {}
        self._tokenless: set[str] = set()
        self._stopped: set[str] = set()
        if gods is not None:
            for entry in gods.god:
                self._add(entry, env)
        dashboard = _present(env.get(DASHBOARD_TOKEN_ENV))
        self._dashboard: bytes | None = None if dashboard is None else dashboard.encode("utf-8")
        self._human = _human_identity()
        self._reject_equal_tokens()

    def __repr__(self) -> str:
        parts = [
            god_id if self.is_enabled(god_id) else f"{god_id} disabled" for god_id in self._order
        ]
        return "GodRegistry(" + ", ".join(parts) + ")"

    def get(self, god_id: str) -> GodIdentity:
        """Return the identity loaded from `gods.toml`."""
        try:
            return self._identities[god_id]
        except KeyError:
            raise HubError(HubErrorCode.NOT_FOUND, f"unknown god: {god_id}") from None

    def is_enabled(self, god_id: str) -> bool:
        """True when the god has a token and the kill switch is off."""
        self.get(god_id)
        return god_id not in self._stopped and god_id not in self._tokenless

    def disable(self, god_id: str) -> None:
        """Turn the kill switch on. The god can no longer authenticate."""
        self.get(god_id)
        self._stopped.add(god_id)

    def enable(self, god_id: str) -> None:
        """Turn the kill switch off. A god with no token stays unable to authenticate."""
        self.get(god_id)
        self._stopped.discard(god_id)

    def by_token(self, token: str) -> GodIdentity | None:
        """Return the identity for this bearer, or None.

        Every stored token is compared, including after a match, so the number
        of comparisons does not reveal which god matched. Disabled gods do not
        authenticate. The dashboard token matches only when no god token does.
        """
        stripped = token.strip()
        if stripped == "":
            return None
        presented = stripped.encode("utf-8")
        found: GodIdentity | None = None
        for god_id in self._order:
            secret = self._secrets.get(god_id)
            if secret is None:
                continue
            if _same_token(secret, presented) and self.is_enabled(god_id):
                found = self._identities[god_id]
        dashboard = self._dashboard
        dashboard_hit = dashboard is not None and _same_token(dashboard, presented)
        if dashboard_hit and found is None:
            found = self._human
        return found

    async def resolve_patrons(self, bridge: BridgePort) -> None:
        """Assign `auto` patrons from `list_kingdoms`.

        Integer ids are kept and count as claimed. Entries with no
        `patron_kingdom` are skipped. Auto gods run in `gods.toml` order and
        each takes the largest unclaimed kingdom. Equal populations keep the
        list order from the bridge.
        """
        result = await bridge.call("list_kingdoms", {})
        sizes = kingdom_sizes(result)
        claimed: set[int] = set()
        for god_id in self._order:
            identity = self._identities[god_id]
            patron = identity.config.patron_kingdom
            if isinstance(patron, int):
                claimed.add(patron)
                self._identities[god_id] = replace(identity, patron_kingdom_id=patron)
        for god_id in self._order:
            identity = self._identities[god_id]
            if identity.config.patron_kingdom != "auto":
                continue
            chosen = _largest_unclaimed(sizes, claimed)
            if chosen is None:
                logger.warning("god %s has no kingdom left for patron_kingdom auto", god_id)
                self._identities[god_id] = replace(identity, patron_kingdom_id=None)
                continue
            claimed.add(chosen)
            self._identities[god_id] = replace(identity, patron_kingdom_id=chosen)

    def _reject_equal_tokens(self) -> None:
        """Refuse to start when two sources hold the same token value.

        Compared by digest. The error names the sources (god ids and
        `dashboard`), never the values.
        """
        owners: dict[bytes, list[str]] = {}
        for god_id in self._order:
            secret = self._secrets.get(god_id)
            if secret is not None:
                owners.setdefault(hashlib.sha256(secret).digest(), []).append(god_id)
        if self._dashboard is not None:
            owners.setdefault(hashlib.sha256(self._dashboard).digest(), []).append("dashboard")
        groups = [names for names in owners.values() if len(names) > 1]
        if groups:
            listed = "; ".join(" and ".join(names) for names in groups)
            raise HubError(
                HubErrorCode.BAD_ARGS,
                f"equal bearer tokens would be ambiguous: {listed} share a token value. "
                "Give each god and the dashboard its own token.",
            )

    def _add(self, entry: GodConfig, env: Mapping[str, str]) -> None:
        if entry.id == HUMAN_GOD_ID:
            raise HubError(
                HubErrorCode.BAD_ARGS,
                f"god id {HUMAN_GOD_ID!r} is reserved for the dashboard identity",
            )
        token = _present(env.get(entry.token_env))
        patron = entry.patron_kingdom if isinstance(entry.patron_kingdom, int) else None
        self._order.append(entry.id)
        self._identities[entry.id] = GodIdentity(
            god_id=entry.id,
            role=entry.role,
            patron_kingdom_id=patron,
            config=entry,
        )
        if token is None:
            self._tokenless.add(entry.id)
            logger.warning("god %s is disabled because %s is not set", entry.id, entry.token_env)
            return
        self._secrets[entry.id] = token.encode("utf-8")


def _human_identity() -> GodIdentity:
    config = GodConfig(
        id=HUMAN_GOD_ID,
        role=Role.human,
        token_env=DASHBOARD_TOKEN_ENV,
        persona="dashboard",
    )
    return GodIdentity(
        god_id=HUMAN_GOD_ID,
        role=Role.human,
        patron_kingdom_id=None,
        config=config,
    )


def _present(value: str | None) -> str | None:
    """A stripped token from the environment, or None when it is missing or blank."""
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def _same_token(stored: bytes, presented: bytes) -> bool:
    """Constant-time equality. Different lengths still call `compare_digest` once."""
    if len(stored) != len(presented):
        hmac.compare_digest(stored, stored)
        return False
    return hmac.compare_digest(stored, presented)


def _largest_unclaimed(sizes: list[tuple[int, int]], claimed: set[int]) -> int | None:
    """Highest population not in `claimed`. Ties keep the earlier list row."""
    ranked = sorted(
        (pair for pair in sizes if pair[0] not in claimed),
        key=lambda pair: -pair[1],
    )
    if not ranked:
        return None
    return ranked[0][0]
