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
AUDIENCE_GOD_ID = "audience"


@dataclass(frozen=True, slots=True)
class GodIdentity:
    """One caller with a configured or synthetic `GodConfig`."""

    god_id: str
    role: Role
    patron_kingdom_id: int | None
    config: GodConfig


class GodRegistry:
    """Tokens from the environment, and the kill switch.

    A god whose `token_env` is unset or blank is disabled and cannot
    authenticate. `by_token` compares the presented bearer with every stored
    token. `AIGOD_DASHBOARD_TOKEN` maps to a synthetic human (`god_id` `human`).
    The registry's repr, logs and errors never include a token value.

    Construction raises `HubError` (BAD_ARGS) when a `gods.toml` entry uses the
    reserved id `human`, or when two enabled gods, or a god and the dashboard,
    share a token value.

    Notes for callers (h03):

    - Environment variables are read once, in `__init__`. Rotating a token needs
      a hub restart.
    - `by_token` returns a snapshot identity. Its `patron_kingdom_id` does not
      follow later `resolve_patrons` runs. Call `is_enabled(god_id)` and
      `get(god_id)` on every tool call, so the kill switch and the current
      patron apply.
    - The dashboard human is not in the map: `get("human")` and
      `is_enabled("human")` raise NOT_FOUND. Use the identity `by_token`
      returned, and skip the kill switch check for it.
    - `len(registry)` counts the gods in `gods.toml` (the human is not one), so
      a registry built with no gods is falsy. Compare with `None`, not
      truthiness.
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
        self._audience = GodIdentity(
            god_id=AUDIENCE_GOD_ID,
            role=Role.audience,
            patron_kingdom_id=None,
            config=GodConfig(
                id=AUDIENCE_GOD_ID,
                role=Role.audience,
                token_env="UNUSED_AUDIENCE_TOKEN",
                persona="audience",
            ),
        )
        self._reject_equal_tokens()

    def __repr__(self) -> str:
        parts = [
            god_id if self.is_enabled(god_id) else f"{god_id} disabled" for god_id in self._order
        ]
        return "GodRegistry(" + ", ".join(parts) + ")"

    def __len__(self) -> int:
        """Number of gods loaded from `gods.toml`. The dashboard human is not counted."""
        return len(self._order)

    def identities(self) -> list[GodIdentity]:
        """Every god from `gods.toml`, in file order, with the current patron values.

        Disabled gods are included. The dashboard human is not.
        """
        return [self._identities[god_id] for god_id in self._order]

    def get(self, god_id: str) -> GodIdentity:
        """Return the identity loaded from `gods.toml`, with the current patron value.

        Raises NOT_FOUND for an unknown id and for `human`: the dashboard human
        is not in the map.
        """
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

        The bearer is stripped first, and a blank bearer never matches. Every
        stored token is compared, including after a match, so the number of
        comparisons does not reveal which god matched. Disabled gods do not
        authenticate. Construction rejects equal tokens, so at most one source
        matches.

        The result is a snapshot: check `is_enabled(god_id)` and `get(god_id)`
        on every tool call (see the class docstring). The dashboard human is
        returned here only.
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

    def human_identity(self) -> GodIdentity | None:
        """Return the dashboard human, or None when no dashboard token is set.

        `by_token` issues this exact object for the dashboard bearer. Callers
        compare with `is`, never `==`, to tell it from a copy.
        """
        return None if self._dashboard is None else self._human

    def audience_identity(self) -> GodIdentity:
        """Return the tokenless audience identity for in-process poll calls."""
        return self._audience

    async def resolve_patrons(self, bridge: BridgePort) -> None:
        """Assign `auto` patrons from `list_kingdoms`.

        Safe to run again (after a new world loads): every value is recomputed
        from `gods.toml` and the new kingdom list.

        - Integer ids are kept and count as claimed. One that is not in
          `list_kingdoms`, or that two gods claim, logs a warning; the value is
          kept.
        - Entries with no `patron_kingdom` are skipped.
        - Auto gods run in `gods.toml` order and each takes the largest
          unclaimed kingdom. A god that is disabled or has no token still takes
          one, so the assignment does not change when the kill switch flips.
        - Equal populations keep the order `list_kingdoms` returned.
        """
        result = await bridge.call("list_kingdoms", {})
        self.assign_patrons(kingdom_sizes(result))

    def assign_patrons(self, sizes: list[tuple[int, int]]) -> None:
        """Assign patrons from `(kingdom id, population)` pairs, as `resolve_patrons` does.

        An empty list clears every `auto` patron (and warns for each god).
        """
        known = {kingdom_id for kingdom_id, _population in sizes}
        claimed: set[int] = set()
        owners: dict[int, str] = {}
        for god_id in self._order:
            identity = self._identities[god_id]
            patron = identity.config.patron_kingdom
            if isinstance(patron, int):
                if patron not in known:
                    logger.warning(
                        "god %s has patron_kingdom %d, which is not in list_kingdoms",
                        god_id,
                        patron,
                    )
                if patron in owners:
                    logger.warning(
                        "gods %s and %s both claim patron_kingdom %d",
                        owners[patron],
                        god_id,
                        patron,
                    )
                else:
                    owners[patron] = god_id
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
        if entry.id == AUDIENCE_GOD_ID or entry.role == Role.audience:
            raise HubError(
                HubErrorCode.BAD_ARGS,
                "god id and role 'audience' are reserved for the poll identity",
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
