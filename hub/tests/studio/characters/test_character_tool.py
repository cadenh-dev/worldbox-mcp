"""Tests for the `create_character` tool, permissions, voice mapping, and color shift."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from characters_support import FakeEventBus, make_hub_config, make_sheet

from aigod.contracts.common import Role
from aigod.contracts.config import GodConfig, GodsFile
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.studio import CharacterSheet
from aigod.core.app import build_app
from aigod.core.testing import FixedClock, write_test_importance
from aigod.gods.registry import DASHBOARD_TOKEN_ENV
from aigod.studio.characters.colors import cie76_delta_e, shift_hue
from aigod.tools import load_all

_GODS_TOML = """\
[[god]]
id = "ignis"
role = "god"
token_env = "C01_TEST_IGNIS"
persona = "chaotic_trickster"
patron_kingdom = 1

[[god]]
id = "mira"
role = "god"
token_env = "C01_TEST_MIRA"
persona = "kind_healer"
patron_kingdom = 2

[[god]]
id = "chronicler"
role = "narrator"
token_env = "C01_TEST_NARRATOR"
persona = "narrator"

[[god]]
id = "director"
role = "director"
token_env = "C01_TEST_DIRECTOR"
persona = "director"

[[god]]
id = "watcher"
role = "observer"
token_env = "C01_TEST_OBSERVER"
persona = "observer"
"""


@pytest.fixture
def character_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bridge):
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    (cfg_dir / "gods.toml").write_text(_GODS_TOML, encoding="utf-8")
    write_test_importance(cfg_dir)
    monkeypatch.setenv("C01_TEST_IGNIS", "tok-ignis")
    monkeypatch.setenv("C01_TEST_MIRA", "tok-mira")
    monkeypatch.setenv("C01_TEST_NARRATOR", "tok-narrator")
    monkeypatch.setenv("C01_TEST_DIRECTOR", "tok-director")
    monkeypatch.setenv("C01_TEST_OBSERVER", "tok-observer")
    monkeypatch.setenv(DASHBOARD_TOKEN_ENV, "tok-dashboard")

    app = build_app(make_hub_config(tmp_path), episode_slug="c01-test", config_dir=cfg_dir)
    app.container.set("bridge_port", bridge)
    return app


def _valid_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "name": "Ignis",
        "title": "Architect of Ash",
        "domain": "fire and renewal",
        "personality": "proud, impatient, secretly kind",
        "appearance_prompt": "bust portrait of a deity made of embers",
        "color_hex": "#E8572A",
        "voice_hint": "deep, slow, old, ancient",
        "catchphrases": ["From ash, order."],
    }
    payload.update(overrides)
    return payload


def test_load_all_registers_create_character_for_expected_roles() -> None:
    registry = load_all()
    spec = registry.get("create_character")
    assert spec.group == "speech"
    assert spec.acting is False
    assert spec.roles == frozenset({Role.god, Role.narrator, Role.director})

    gods = GodsFile.model_validate(
        {
            "god": [
                {"id": "ignis", "role": "god", "token_env": "T1", "persona": "p"},
                {"id": "narr", "role": "narrator", "token_env": "T2", "persona": "p"},
                {"id": "dir", "role": "director", "token_env": "T3", "persona": "p"},
                {"id": "obs", "role": "observer", "token_env": "T4", "persona": "p"},
            ]
        }
    )
    from aigod.gods.registry import GodRegistry

    god_reg = GodRegistry(gods)
    for gid in ("ignis", "narr", "dir"):
        assert "create_character" in {s.name for s in registry.list_for(god_reg.get(gid))}
    assert "create_character" not in {s.name for s in registry.list_for(god_reg.get("obs"))}

    human = GodConfig(id="human", role=Role.human, token_env=DASHBOARD_TOKEN_ENV, persona="dash")
    from aigod.gods.registry import GodIdentity

    human_id = GodIdentity(god_id="human", role=Role.human, patron_kingdom_id=None, config=human)
    assert "create_character" not in {s.name for s in registry.list_for(human_id)}


async def test_create_character_round_trip_voice_and_second_call_rejected(character_app) -> None:
    container = character_app.container
    bus = FakeEventBus()
    container.set("event_bus", bus)
    pipeline = container.get("tool_pipeline")
    registry = container.get("god_registry")
    store = container.get("character_store")
    ignis = registry.get("ignis")

    result = await pipeline.call(ignis, "create_character", _valid_payload(), via="mcp")
    assert bus.events == []

    sheet = CharacterSheet.model_validate(result.data)
    assert sheet.god_id == "ignis"
    assert sheet.version == 1
    assert sheet.voice.engine == "kokoro"
    assert sheet.voice.voice_id == "am_onyx"
    assert sheet.portraits == {}
    assert store.get("ignis") == sheet

    # Second call is refused with GAME_REJECTED.
    with pytest.raises(HubError) as excinfo:
        await pipeline.call(ignis, "create_character", _valid_payload(), via="mcp")
    assert excinfo.value.code == HubErrorCode.GAME_REJECTED
    assert "character already exists for ignis" in excinfo.value.message


async def test_create_character_allowed_for_narrator_and_director_denied_for_observer_and_human(
    character_app,
) -> None:
    container = character_app.container
    pipeline = container.get("tool_pipeline")
    registry = container.get("god_registry")

    narrator = registry.get("chronicler")
    res_narr = await pipeline.call(
        narrator,
        "create_character",
        _valid_payload(name="Chronicler", color_hex="#2A8BE8"),
        via="runner",
    )
    assert res_narr.data["god_id"] == "chronicler"

    director = registry.get("director")
    res_dir = await pipeline.call(
        director,
        "create_character",
        _valid_payload(name="Director", color_hex="#2AE869"),
        via="runner",
    )
    assert res_dir.data["god_id"] == "director"

    observer = registry.get("watcher")
    with pytest.raises(HubError) as excinfo:
        await pipeline.call(observer, "create_character", _valid_payload(), via="mcp")
    assert excinfo.value.code == HubErrorCode.FORBIDDEN_ROLE

    human = registry.by_token("tok-dashboard")
    assert human is not None
    with pytest.raises(HubError) as excinfo:
        await pipeline.call(human, "create_character", _valid_payload(), via="dashboard")
    assert excinfo.value.code == HubErrorCode.FORBIDDEN_ROLE


async def test_create_character_color_separation_shifts_and_informs(character_app) -> None:
    container = character_app.container
    store = container.get("character_store")
    store.save(make_sheet("ignis", color_hex="#E8572A"))

    pipeline = container.get("tool_pipeline")
    mira = container.get("god_registry").get("mira")

    chosen = "#EA5A2E"
    result = await pipeline.call(
        mira,
        "create_character",
        _valid_payload(name="Mira", color_hex=chosen, voice_hint="british female refined"),
        via="mcp",
    )
    expected_color = shift_hue(chosen, 40.0)
    assert result.data["color_hex"] == expected_color
    assert cie76_delta_e(result.data["color_hex"], "#E8572A") >= 25.0
    assert result.data["color_adjusted"] is True
    assert "40°" in result.data["color_note"]
    assert "ignis" in result.data["color_note"]
    assert store.get("mira").color_hex == expected_color


async def test_create_character_color_separation_reports_total_hue_shift(character_app) -> None:
    container = character_app.container
    store = container.get("character_store")
    first = "#E8572A"
    second = shift_hue(first, 40.0)
    store.save(make_sheet("ignis", color_hex=first))
    store.save(make_sheet("chronicler", color_hex=second))

    pipeline = container.get("tool_pipeline")
    mira = container.get("god_registry").get("mira")

    chosen = "#EA5A2E"
    result = await pipeline.call(
        mira,
        "create_character",
        _valid_payload(name="Mira", color_hex=chosen),
        via="mcp",
    )
    assert result.data["color_adjusted"] is True
    assert "80°" in result.data["color_note"]
    assert "ignis" in result.data["color_note"]
    assert cie76_delta_e(result.data["color_hex"], first) >= 25.0
    assert cie76_delta_e(result.data["color_hex"], second) >= 25.0


async def test_create_character_normalizes_lowercase_color_hex_and_ignores_corrupt_neighbour(
    character_app,
) -> None:
    container = character_app.container
    store = container.get("character_store")
    broken = store.sheet_path("broken")
    broken.parent.mkdir(parents=True)
    broken.write_text("{corrupt", encoding="utf-8")

    pipeline = container.get("tool_pipeline")
    ignis = container.get("god_registry").get("ignis")
    result = await pipeline.call(
        ignis,
        "create_character",
        _valid_payload(color_hex="#e8572a"),
        via="mcp",
    )
    assert result.data["color_hex"] == "#E8572A"


async def test_create_character_rejects_god_id_argument(character_app) -> None:
    pipeline = character_app.container.get("tool_pipeline")
    store = character_app.container.get("character_store")
    ignis = character_app.container.get("god_registry").get("ignis")

    with pytest.raises(HubError) as excinfo:
        await pipeline.call(
            ignis,
            "create_character",
            _valid_payload(god_id="mira"),
            via="mcp",
        )
    assert excinfo.value.code == HubErrorCode.BAD_ARGS
    assert not store.exists("mira")
    assert not store.exists("ignis")


async def test_create_character_reports_could_not_separate_note(
    character_app, monkeypatch: pytest.MonkeyPatch
) -> None:
    from aigod.studio.characters.colors import ColorSeparation

    container = character_app.container
    store = container.get("character_store")
    store.save(make_sheet("ignis", color_hex="#E8572A"))

    monkeypatch.setattr(
        "aigod.tools.character.separate_color",
        lambda _color, _existing: ColorSeparation(
            color_hex="#EA5A2E",
            adjusted=False,
            shift_degrees=0.0,
            note="could not separate #EA5A2E by CIE76 delta E 25 from existing colors",
        ),
    )

    pipeline = container.get("tool_pipeline")
    mira = container.get("god_registry").get("mira")
    result = await pipeline.call(
        mira,
        "create_character",
        _valid_payload(name="Mira", color_hex="#EA5A2E"),
        via="mcp",
    )
    assert result.data["color_adjusted"] is False
    assert "ignis" in result.data["color_note"]
    assert "could not separate" in result.data["color_note"].lower()


async def test_create_character_falls_back_to_default_voice_without_c03(
    character_app, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "aigod.studio.tts.voices", None)
    pipeline = character_app.container.get("tool_pipeline")
    ignis = character_app.container.get("god_registry").get("ignis")

    result = await pipeline.call(ignis, "create_character", _valid_payload(), via="mcp")
    assert result.data["voice"] == {
        "engine": "kokoro",
        "voice_id": "am_adam",
        "speed": 1.0,
        "pitch": 0.0,
    }


async def test_create_character_empty_voice_hint_uses_default_voice(character_app) -> None:
    pipeline = character_app.container.get("tool_pipeline")
    ignis = character_app.container.get("god_registry").get("ignis")

    result = await pipeline.call(
        ignis, "create_character", _valid_payload(voice_hint="   "), via="mcp"
    )
    assert result.data["voice"]["voice_id"] == "am_adam"


@pytest.mark.parametrize(
    "bad_fields",
    [
        {"name": "n" * 25},
        {"title": "t" * 41},
        {"appearance_prompt": "a" * 601},
        {"catchphrases": ["one", "two", "three", "four"]},
        {"color_hex": "blue"},
    ],
)
async def test_create_character_rejects_invalid_args_with_bad_args(
    character_app, bad_fields: dict[str, object]
) -> None:
    pipeline = character_app.container.get("tool_pipeline")
    ignis = character_app.container.get("god_registry").get("ignis")
    with pytest.raises(HubError) as excinfo:
        await pipeline.call(ignis, "create_character", _valid_payload(**bad_fields), via="mcp")
    assert excinfo.value.code == HubErrorCode.BAD_ARGS


def test_fixed_clock_import_sanity() -> None:
    from datetime import UTC, datetime

    clock = FixedClock(datetime(2026, 12, 4, tzinfo=UTC))
    assert clock.now_wall().year == 2026
