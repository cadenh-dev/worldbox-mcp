"""Load persona prompt packs shipped inside `aigod.prompts.packs`."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from importlib import resources

from aigod.contracts.common import Role
from aigod.contracts.errors import HubError, HubErrorCode

REQUIRED_SECTIONS: tuple[str, ...] = (
    "Identity",
    "Goals",
    "How the world works",
    "How to act well",
    "Speaking rules",
    "Tool tips",
)

_FRONTMATTER_RE = re.compile(r"\A\+\+\+[ \t]*\r?\n(.*?)\r?\n\+\+\+[ \t]*\r?\n(.*)\Z", re.DOTALL)
_HEADING_RE = re.compile(r"^##\s+(.+?)\s*$", re.MULTILINE)


@dataclass(frozen=True, slots=True)
class PackTemplate:
    """Parsed persona prompt pack template."""

    id: str
    title: str
    description: str
    roles: frozenset[Role]
    body: str
    sections: tuple[str, ...]


def parse_pack(raw: str, *, source: str = "<memory>") -> PackTemplate:
    """Parse a Markdown file with a `+++` TOML header into a `PackTemplate`."""
    match = _FRONTMATTER_RE.match(raw)
    if match is None:
        raise HubError(
            HubErrorCode.BAD_ARGS,
            f"prompt pack {source} is missing +++ TOML frontmatter",
        )
    header_text, body = match.group(1), match.group(2).strip()
    try:
        header = tomllib.loads(header_text)
    except tomllib.TOMLDecodeError as exc:
        raise HubError(
            HubErrorCode.BAD_ARGS,
            f"prompt pack {source} has invalid TOML header: {exc}",
        ) from exc

    pack_id = _require_non_empty_str(header, "id", source)
    title = _require_non_empty_str(header, "title", source)
    description = _require_non_empty_str(header, "description", source)
    roles = _parse_roles(header.get("roles"), source)
    sections = tuple(_HEADING_RE.findall(body))
    missing = [name for name in REQUIRED_SECTIONS if name not in sections]
    if missing:
        raise HubError(
            HubErrorCode.BAD_ARGS,
            f"prompt pack {pack_id} is missing sections: {', '.join(missing)}",
        )
    return PackTemplate(
        id=pack_id,
        title=title,
        description=description,
        roles=roles,
        body=body,
        sections=sections,
    )


def load_packs() -> dict[str, PackTemplate]:
    """Load all `.md` prompt packs from package resources."""
    packs_dir = resources.files("aigod.prompts").joinpath("packs")
    loaded: dict[str, PackTemplate] = {}
    entries = sorted(
        (entry for entry in packs_dir.iterdir() if entry.name.endswith(".md")),
        key=lambda item: item.name,
    )
    for entry in entries:
        raw = entry.read_text(encoding="utf-8")
        pack = parse_pack(raw, source=entry.name)
        if pack.id in loaded:
            raise HubError(HubErrorCode.BAD_ARGS, f"duplicate prompt pack id: {pack.id}")
        loaded[pack.id] = pack
    return loaded


def _require_non_empty_str(header: dict[str, object], key: str, source: str) -> str:
    value = header.get(key)
    if not isinstance(value, str) or not value.strip():
        raise HubError(
            HubErrorCode.BAD_ARGS,
            f"prompt pack {source} header must define non-empty string {key!r}",
        )
    return value.strip()


def _parse_roles(raw_roles: object, source: str) -> frozenset[Role]:
    if not isinstance(raw_roles, list) or not raw_roles:
        raise HubError(
            HubErrorCode.BAD_ARGS,
            f"prompt pack {source} header must define a non-empty 'roles' list",
        )
    roles: set[Role] = set()
    for item in raw_roles:
        if not isinstance(item, str):
            raise HubError(
                HubErrorCode.BAD_ARGS,
                f"prompt pack {source} has non-string role {item!r}",
            )
        try:
            roles.add(Role(item))
        except ValueError as exc:
            raise HubError(
                HubErrorCode.BAD_ARGS,
                f"prompt pack {source} has unknown role {item!r}",
            ) from exc
    return frozenset(roles)
