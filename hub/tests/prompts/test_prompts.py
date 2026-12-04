"""Tests for persona prompt packs (`aigod.prompts`)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from aigod.contracts.common import Role
from aigod.contracts.config import GodConfig, ManaPool
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.ports import PromptPacks
from aigod.core.app import build_app
from aigod.core.config import load_balance, load_gods, load_hub_config
from aigod.core.container import ServiceContainer
from aigod.core.testing import make_test_config_dir
from aigod.gods.registry import GodIdentity
from aigod.prompts import (
    REQUIRED_SECTIONS,
    PromptPackStore,
    default_balance_config,
    load_packs,
    parse_pack,
    render,
)
from aigod.prompts.render import render_pack
from aigod.prompts.service import provide

REPO_ROOT = Path(__file__).resolve().parents[3]
EXAMPLE_BALANCE_PATH = REPO_ROOT / "config" / "balance.toml"
EXAMPLE_GODS_PATH = REPO_ROOT / "config" / "gods.example.toml"
EXAMPLE_HUB_PATH = REPO_ROOT / "config" / "hub.toml"

EXPECTED_ROLES: dict[str, frozenset[Role]] = {
    "benevolent_gardener": frozenset({Role.god}),
    "chaotic_trickster": frozenset({Role.god}),
    "historian_narrator": frozenset({Role.narrator}),
    "balance_tester": frozenset({Role.god}),
    "disaster_director": frozenset({Role.director}),
    "rival_patron": frozenset({Role.god}),
}


def _identity_for_role(
    role: Role, *, god_id: str = "tester", patron: int | None = 7
) -> GodIdentity:
    if role is Role.god:
        return GodIdentity(
            god_id=god_id,
            role=role,
            patron_kingdom_id=patron,
            config=GodConfig(
                id=god_id,
                role=role,
                token_env="AIGOD_TOKEN_TESTER",
                persona="chaotic_trickster",
                patron_kingdom="auto" if patron is not None else None,
                mana=ManaPool(start=100, max=300, regen_per_year=10),
            ),
        )
    return GodIdentity(
        god_id=god_id,
        role=role,
        patron_kingdom_id=None,
        config=GodConfig(
            id=god_id,
            role=role,
            token_env="AIGOD_TOKEN_TESTER",
            persona="historian_narrator" if role is Role.narrator else "disaster_director",
        ),
    )


def test_loaded_packs_match_spec_ids_and_roles() -> None:
    packs = load_packs()
    assert set(packs) == set(EXPECTED_ROLES)
    for pack_id, expected_roles in EXPECTED_ROLES.items():
        pack = packs[pack_id]
        assert pack.roles == expected_roles
        assert pack.sections == REQUIRED_SECTIONS


@pytest.mark.parametrize("pack_id", sorted(EXPECTED_ROLES))
@pytest.mark.parametrize("mana_balance", [120, None])
def test_every_pack_renders_cleanly_with_example_configs(
    pack_id: str, mana_balance: int | None
) -> None:
    balance_cfg = load_balance(EXAMPLE_BALANCE_PATH)
    gods_file = load_gods(EXAMPLE_GODS_PATH)
    store = PromptPackStore(balance_config=balance_cfg)

    pack = load_packs()[pack_id]
    role = next(iter(pack.roles))
    if role is Role.god:
        god_cfg = next(g for g in gods_file.god if g.role is Role.god)
        identity = GodIdentity(
            god_id=god_cfg.id,
            role=Role.god,
            patron_kingdom_id=3,
            config=god_cfg,
        )
    else:
        identity = _identity_for_role(role, god_id=f"{role.value}_one", patron=None)

    rendered = store.render(pack_id, identity, mana_balance)
    assert re.search(r"\{[^}]+\}", rendered) is None, f"unreplaced placeholder in {pack_id}"
    assert len(rendered) <= 6_000
    assert "wait_events" in rendered
    assert "intent" in rendered
    for section in REQUIRED_SECTIONS:
        assert f"## {section}" in rendered


def test_store_satisfies_prompt_packs_protocol() -> None:
    store = PromptPackStore(balance_config=default_balance_config())
    assert isinstance(store, PromptPacks)


def test_list_for_filters_by_role() -> None:
    store = PromptPackStore()

    god_ids = {p["id"] for p in store.list_for(_identity_for_role(Role.god))}
    assert god_ids == {"benevolent_gardener", "chaotic_trickster", "balance_tester", "rival_patron"}

    narrator_ids = {p["id"] for p in store.list_for(_identity_for_role(Role.narrator))}
    assert narrator_ids == {"historian_narrator"}

    director_ids = {p["id"] for p in store.list_for(_identity_for_role(Role.director))}
    assert director_ids == {"disaster_director"}

    observer_ids = {p["id"] for p in store.list_for(_identity_for_role(Role.observer))}
    assert observer_ids == set()

    human_ids = {p["id"] for p in store.list_for(_identity_for_role(Role.human))}
    assert human_ids == set(EXPECTED_ROLES)


def test_render_unknown_pack_raises_hub_error() -> None:
    identity = _identity_for_role(Role.god)
    with pytest.raises(HubError) as exc_info:
        render("does_not_exist", identity, 50)
    assert exc_info.value.code is HubErrorCode.NOT_FOUND


def test_render_reflects_live_balance_values() -> None:
    balance_cfg = load_balance(EXAMPLE_BALANCE_PATH)
    balance_cfg.tiers.cataclysm = 250
    balance_cfg.modifiers.patron_discount = 0.25
    store = PromptPackStore(balance_config=balance_cfg)

    rendered = store.render("rival_patron", _identity_for_role(Role.god, patron=12), 88)
    assert "current `88`" in rendered
    assert "max `300`" in rendered
    assert "cataclysm=250" in rendered
    assert "`75%` discount" in rendered
    assert "kingdom #12" in rendered


def test_parse_pack_rejects_missing_sections() -> None:
    bad_md = """\
+++
id = "broken"
title = "Broken"
description = "Missing sections"
roles = ["god"]
+++

## Identity
Only one section.
"""
    with pytest.raises(HubError) as exc_info:
        parse_pack(bad_md, source="broken.md")
    assert exc_info.value.code is HubErrorCode.BAD_ARGS


def test_render_pack_rejects_unknown_placeholder() -> None:
    md = """\
+++
id = "unknown_ph"
title = "Unknown"
description = "Unknown placeholder"
roles = ["god"]
+++

## Identity
{does.not.exist}
## Goals
g
## How the world works
w
## How to act well
a
## Speaking rules
s
## Tool tips
t
"""
    pack = parse_pack(md, source="unknown_ph.md")
    with pytest.raises(HubError) as exc_info:
        render_pack(pack, _identity_for_role(Role.god), 10, default_balance_config())
    assert exc_info.value.code is HubErrorCode.INTERNAL


def test_service_provide_registers_prompt_packs(tmp_path: Path) -> None:
    config_dir = make_test_config_dir(tmp_path)
    hub_cfg = load_hub_config(EXAMPLE_HUB_PATH)
    container = ServiceContainer()
    container.config_dir = config_dir  # type: ignore[attr-defined]

    provide(container, hub_cfg)
    assert container.contains("prompt_packs")
    assert isinstance(container.get("prompt_packs"), PromptPacks)


def test_build_app_wires_prompt_packs_service(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_dir = make_test_config_dir(tmp_path)
    (config_dir / "balance.toml").write_text(
        EXAMPLE_BALANCE_PATH.read_text(encoding="utf-8"), encoding="utf-8"
    )
    monkeypatch.setenv("AIGOD_H01_TEST_GOD", "secret-token")
    hub_cfg = load_hub_config(EXAMPLE_HUB_PATH)
    app = build_app(hub_cfg, config_dir=config_dir)
    packs = app.container.get("prompt_packs")
    assert isinstance(packs, PromptPacks)
    identity = _identity_for_role(Role.god, god_id="ignis")
    assert len(packs.list_for(identity)) == 4


GOD_PACK_IDS = (
    "balance_tester",
    "benevolent_gardener",
    "chaotic_trickster",
    "rival_patron",
)

EXPECTED_SPEAKING_LINES: dict[str, list[str]] = {
    "balance_tester": [
        "- Speak at most 2 sentences per `speak` call.",
        "- Stay in character: calm, curious, and dryly analytical.",
        "- Keep language PG-13: no slurs, no personal insults, no references to real people.",
    ],
    "benevolent_gardener": [
        "- Speak at most 2 sentences per `speak` call.",
        "- Stay in character as a warm, calm caretaker of life.",
        "- Keep language PG-13: no slurs, no hate speech, no references to real people.",
    ],
    "chaotic_trickster": [
        "- Speak at most 2 sentences per `speak` call.",
        "- Stay in character: witty, playful, and theatrical, never cruel or mean-spirited.",
        "- Keep language PG-13: no slurs, no profanity-heavy rants, no references to real people.",
    ],
    "disaster_director": [
        "- Speak at most 2 sentences per `speak` call.",
        "- Stay in character as a crisp, dramatic showrunner calling the shots.",
        "- Keep language PG-13: no slurs, no gratuitous cruelty, no references to real people.",
    ],
    "historian_narrator": [
        "- Speak at most 2 sentences per `speak` call.",
        "- Stay in character as an engaging, authoritative documentary storyteller.",
        "- Keep language PG-13: no slurs, no gratuitous gore, no references to real people.",
    ],
    "rival_patron": [
        "- Speak at most 2 sentences per `speak` call.",
        "- Stay in character: proud, competitive, and fiercely loyal to your realm.",
        (
            "- Keep language PG-13: no slurs, no real-world hate or insults, "
            "no references to real people."
        ),
    ],
}


def _render_by_pack_id(pack_id: str, *, patron: int | None = 7) -> str:
    store = PromptPackStore(balance_config=load_balance(EXAMPLE_BALANCE_PATH))
    role = next(iter(EXPECTED_ROLES[pack_id]))
    return store.render(pack_id, _identity_for_role(role, patron=patron), 100)


@pytest.mark.parametrize("pack_id", GOD_PACK_IDS)
def test_god_packs_without_patron_kingdom(pack_id: str) -> None:
    identity = GodIdentity(
        god_id="ignis",
        role=Role.god,
        patron_kingdom_id=None,
        config=GodConfig(
            id="ignis",
            role=Role.god,
            token_env="AIGOD_TOKEN_IGNIS",
            persona=pack_id,
            patron_kingdom="auto",
            mana=ManaPool(start=100, max=300, regen_per_year=10),
        ),
    )
    rendered = PromptPackStore(balance_config=load_balance(EXAMPLE_BALANCE_PATH)).render(
        pack_id, identity, 100
    )
    assert re.search(r"\{[^}]+\}", rendered) is None
    assert "unassigned" not in rendered.lower()
    assert "You have no patron kingdom yet; use `list_kingdoms` to find one." in rendered
    assert "Patron territories" not in rendered
    assert "discount" not in rendered


@pytest.mark.parametrize("pack_id", sorted(EXPECTED_ROLES))
def test_speaking_rules_exact_lines_for_all_packs(pack_id: str) -> None:
    rendered = _render_by_pack_id(pack_id)
    match = re.search(
        r"## Speaking rules\n(.*?)\n## Tool tips",
        rendered,
        re.DOTALL,
    )
    assert match is not None
    lines = [line for line in match.group(1).splitlines() if line.strip()]
    assert lines == EXPECTED_SPEAKING_LINES[pack_id]
    joined = "\n".join(lines)
    assert "2 sentences" in joined
    assert "PG-13" in joined
    assert "no slurs" in joined
    assert "no references to real people" in joined


@pytest.mark.parametrize("pack_id", ("historian_narrator", "disaster_director"))
def test_non_god_packs_have_no_mana_line(pack_id: str) -> None:
    rendered = _render_by_pack_id(pack_id, patron=None)
    assert "You have no mana." in rendered
    assert "N/A" not in rendered


def test_disaster_director_mentions_time_changed_events() -> None:
    rendered = _render_by_pack_id("disaster_director", patron=None)
    assert "time_changed" in rendered
    assert "recent_events" in rendered
    assert "wait_events" in rendered


def test_chaotic_trickster_uses_tease_not_taunt() -> None:
    rendered = _render_by_pack_id("chaotic_trickster")
    assert "tease" in rendered
    assert "taunt" not in rendered.lower()


@pytest.mark.parametrize("pack_id", sorted(EXPECTED_ROLES))
def test_all_packs_state_cooldowns_in_real_seconds(pack_id: str) -> None:
    rendered = _render_by_pack_id(pack_id)
    assert "in real seconds" in rendered


@pytest.mark.parametrize("role", list(Role))
def test_list_for_item_shape(role: Role) -> None:
    store = PromptPackStore()
    items = store.list_for(_identity_for_role(role, patron=None))
    for item in items:
        assert set(item.keys()) == {"id", "title", "description"}
        for key in ("id", "title", "description"):
            value = item[key]
            assert isinstance(value, str)
            assert value.strip() != ""
