"""Valid fixtures round-trip, invalid fixtures fail, schema export is stable."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import BaseModel, ValidationError

from aigod.contracts.api import (
    AfterQuery,
    ApiCost,
    ApiEvents,
    ApiGod,
    ApiState,
    ApiTime,
    ControlRequest,
    EpisodeRecord,
)
from aigod.contracts.bridge import MapGrid, WorldTimeResult
from aigod.contracts.common import (
    COLOR_HEX_RE,
    EPISODE_ID_RE,
    GOD_ID_RE,
    PageParams,
)
from aigod.contracts.config import GodConfig, TtsConfig
from aigod.contracts.events import Event
from aigod.contracts.export_schemas import export_schemas, iter_models
from aigod.contracts.logs import ManaEntry
from aigod.contracts.overlay import OverlayGod
from aigod.contracts.rules import EventMatch
from aigod.contracts.studio import CharacterSheet, Voice

HUB = Path(__file__).resolve().parents[2]
VALID = HUB / "tests" / "fixtures" / "contracts" / "valid"
LOCAL_VALID = Path(__file__).resolve().parent / "valid"
VALID_FIXTURES = [*VALID.glob("*.json"), *LOCAL_VALID.glob("*.json")]
INVALID = HUB / "tests" / "fixtures" / "contracts" / "invalid"
SCHEMAS = HUB / "schemas"


def _models() -> dict[str, type[BaseModel]]:
    return {model.__name__: model for model in iter_models()}


def test_every_model_has_a_valid_fixture() -> None:
    assert sorted(path.stem for path in VALID_FIXTURES) == sorted(_models())


@pytest.mark.parametrize(
    "path", sorted(VALID_FIXTURES, key=lambda path: path.stem), ids=lambda p: p.stem
)
def test_valid_fixture_round_trips(path: Path) -> None:
    model = _models()[path.stem]
    original = model.model_validate_json(path.read_text(encoding="utf-8"))
    again = model.model_validate_json(original.model_dump_json())
    assert again == original


# One pinned failure per invalid fixture: JSON path location, then pydantic error type.
EXPECTED_INVALID: dict[str, tuple[tuple[str | int, ...], str]] = {
    "BalanceConfig__bad_tier.json": (("power_tiers", "meteorite*"), "enum"),
    "CharacterSheet__bad_color.json": (("color_hex",), "value_error"),
    "ControlRequest__extra_field.json": (("pause", "speed_id"), "extra_forbidden"),
    "ControlRequest__missing_id.json": (("kill_god", "god_id"), "missing"),
    "Cue__empty_text.json": ((), "value_error"),
    "Event__extra_field.json": (("nope",), "extra_forbidden"),
    "Event__importance.json": (("importance",), "less_than_equal"),
    "Event__unknown_source.json": (("source",), "enum"),
    "GodConfig__bad_god_id.json": (("id",), "value_error"),
    "ManaPool__negative.json": (("start",), "greater_than_equal"),
    "OverlayMessage__unknown_type.json": ((), "union_tag_invalid"),
    "Prayer__bad_severity.json": (("severity",), "greater_than_equal"),
    "Predicate__unknown_leaf.json": ((), "union_tag_invalid"),
    "Snapshot__bad_save_name.json": (("save_name",), "value_error"),
    "SpeechRequest__text_too_long.json": (("text",), "string_too_long"),
    "SpeechRequest__unknown_emotion.json": (("emotion",), "enum"),
    "Voice__speed.json": (("speed",), "less_than_equal"),
}


# Message substrings for the three EventMatch fixtures, instead of one shared value_error.
EVENT_MATCH_MESSAGES = {
    "EventMatch__empty.json": "empty",
    "EventMatch__misspelled.json": "misspelled",
    "EventMatch__wrong_type.json": "has the wrong type",
}


@pytest.mark.parametrize(
    "path",
    sorted(INVALID.glob("*.json")),
    ids=lambda path: path.name,
)
def test_invalid_fixture_fails(path: Path) -> None:
    model_name = path.name.split("__", 1)[0]
    model = _models()[model_name]
    with pytest.raises(ValidationError) as caught:
        model.model_validate_json(path.read_text(encoding="utf-8"))
    errors = caught.value.errors()
    if path.name in EVENT_MATCH_MESSAGES:
        needle = EVENT_MATCH_MESSAGES[path.name]
        assert any(needle in err["msg"] for err in errors)
        return
    loc, kind = EXPECTED_INVALID[path.name]
    assert any(tuple(err["loc"]) == loc and err["type"] == kind for err in errors)


def test_at_least_ten_invalid_fixtures() -> None:
    names = {path.name for path in INVALID.glob("*.json")}
    assert names == set(EXPECTED_INVALID) | set(EVENT_MATCH_MESSAGES)
    assert len(names) >= 10


def test_schema_export_is_stable(tmp_path: Path) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    export_schemas(first)
    export_schemas(second)
    names = sorted(path.name for path in first.glob("*.json"))
    assert names
    assert names == sorted(path.name for path in second.glob("*.json"))
    for name in names:
        assert (first / name).read_bytes() == (second / name).read_bytes()


def test_committed_schemas_match_export(tmp_path: Path) -> None:
    exported = export_schemas(tmp_path / "schemas")
    committed = sorted(path.name for path in SCHEMAS.glob("*.json"))
    assert committed == sorted(path.name for path in exported.glob("*.json"))
    for name in committed:
        assert (SCHEMAS / name).read_text(encoding="utf-8") == (exported / name).read_text(
            encoding="utf-8"
        )


CONTRACT_EVENT = {
    "seq": 1532,
    "type": "king_killed",
    "source": "game",
    "year": 142,
    "game_time": 51234.5,
    "wall_time": "2026-12-03T19:40:00Z",
    "rec_time": 812.4,
    "x": 120,
    "y": 80,
    "kingdom_ids": [12],
    "actor_ids": [5531, 6120],
    "text": "King Bob of Aletalda was killed by Grug",
    "params": {"special1": "Aletalda", "special2": "Bob", "special3": "Grug"},
    "caused_by": "ignis",
    "attribution": "heuristic",
    "importance": 70,
}

CONTRACT_SHEET = {
    "god_id": "ignis",
    "name": "Ignis",
    "title": "Architect of Ash",
    "domain": "fire and renewal",
    "personality": "proud, impatient, secretly kind",
    "appearance_prompt": "bust portrait of a deity made of embers ...",
    "color_hex": "#E8572A",
    "voice": {"engine": "kokoro", "voice_id": "am_adam", "speed": 1.0, "pitch": 0.0},
    "catchphrases": ["From ash, order."],
    "portraits": {
        "neutral": "portraits/neutral.png",
        "angry": "portraits/angry.png",
        "pleased": "portraits/pleased.png",
        "shocked": "portraits/shocked.png",
    },
    "created_with": {"image_backend": "openai_images", "model": "…", "seed": 1234},
    "version": 1,
}


def test_contract_event_and_character_sheet_examples() -> None:
    event = Event.model_validate(CONTRACT_EVENT)
    assert event.model_validate(json.loads(event.model_dump_json())) == event
    assert event.importance == 70
    assert event.kingdom_ids == [12]
    sheet = CharacterSheet.model_validate(CONTRACT_SHEET)
    assert sheet.model_validate(json.loads(sheet.model_dump_json())) == sheet
    assert sheet.voice.voice_id == "am_adam"
    assert set(sheet.portraits) == {"neutral", "angry", "pleased", "shocked"}


def test_partial_portrait_maps() -> None:
    sheet = CharacterSheet.model_validate(
        {**CONTRACT_SHEET, "portraits": {"neutral": "portraits/neutral.png"}}
    )
    assert list(sheet.portraits) == ["neutral"]
    god = OverlayGod.model_validate(
        {
            "god_id": "ignis",
            "name": "Ignis",
            "color_hex": "#E8572A",
            "mana": 10,
            "mana_max": 30,
            "portrait_urls": {"angry": "/portraits/angry.png", "shocked": "/portraits/shocked.png"},
        }
    )
    assert set(god.portrait_urls) == {"angry", "shocked"}
    with pytest.raises(ValidationError):
        OverlayGod.model_validate(
            {
                "god_id": "ignis",
                "name": "Ignis",
                "color_hex": "#E8572A",
                "mana": 0,
                "mana_max": 0,
                "portrait_urls": {"furious": "/x.png"},
            }
        )


def test_map_legend_and_mana_amount() -> None:
    assert MapGrid.model_fields["legend"].annotation == dict[str, str]
    grid = MapGrid.model_validate(
        {"width": 1, "height": 1, "cell": 8, "rows": ["a"], "legend": {"a": "12"}}
    )
    assert grid.legend["a"] == "12"
    with pytest.raises(ValidationError):
        MapGrid.model_validate(
            {"width": 1, "height": 1, "cell": 8, "rows": ["a"], "legend": {"a": 12}}
        )
    entry = ManaEntry.model_validate(
        {
            "god_id": "ignis",
            "kind": "grant",
            "amount": 0,
            "balance_after": 0,
            "wall_time": "2026-12-03T19:40:00Z",
        }
    )
    assert entry.amount == 0
    with pytest.raises(ValidationError):
        ManaEntry.model_validate(
            {
                "god_id": "ignis",
                "kind": "grant",
                "amount": -1,
                "balance_after": 0,
                "wall_time": "2026-12-03T19:40:00Z",
            }
        )


def test_speed_id_null_and_missing() -> None:
    clock = {"year": 4, "game_time": 1.5, "age_id": "age_hope", "paused": False}
    assert WorldTimeResult.model_validate({**clock, "speed_id": None}).speed_id is None
    assert WorldTimeResult.model_validate(clock).speed_id is None
    api_clock = {
        "year": 4,
        "game_time": 1.5,
        "wall_time": "2026-12-03T19:40:00Z",
        "paused": False,
    }
    assert ApiTime.model_validate({**api_clock, "speed_id": None}).speed_id is None
    assert ApiTime.model_validate(api_clock).speed_id is None
    with pytest.raises(ValidationError):
        ControlRequest.model_validate({"action": "speed", "speed_id": None})
    with pytest.raises(ValidationError):
        ControlRequest.model_validate({"action": "speed"})
    speed = ControlRequest.model_validate({"action": "speed", "speed_id": "x5"})
    assert speed.root.speed_id == "x5"


def test_page_and_api_query_bounds() -> None:
    page = PageParams()
    assert (page.limit, page.offset) == (50, 0)
    PageParams(limit=500, offset=0)
    with pytest.raises(ValidationError):
        PageParams(limit=0)
    with pytest.raises(ValidationError):
        PageParams(limit=501)
    with pytest.raises(ValidationError):
        PageParams(offset=-1)
    query = AfterQuery()
    assert (query.after, query.limit) == (0, 50)
    with pytest.raises(ValidationError):
        AfterQuery(after=-1)
    with pytest.raises(ValidationError):
        AfterQuery(limit=501)
    assert "mana" not in ApiState.model_fields
    assert set(ApiEvents.model_fields) == {"events", "has_more"}
    assert "budget_usd" in ApiCost.model_fields


def test_id_patterns_are_in_the_schema() -> None:
    god = GodConfig.model_json_schema()
    assert god["properties"]["id"]["pattern"] == GOD_ID_RE.pattern
    patron = god["properties"]["patron_kingdom"]["anyOf"]
    assert {"const": "auto", "type": "string"} in patron
    assert {"minimum": 1, "type": "integer"} in patron
    assert {"type": "null"} in patron
    control = ControlRequest.model_json_schema()
    assert control["$defs"]["_ApproveControl"]["properties"]["request_id"]["minLength"] == 1
    assert control["$defs"]["_RejectControl"]["properties"]["request_id"]["minLength"] == 1
    assert control["$defs"]["_SpeedControl"]["properties"]["speed_id"]["minLength"] == 1
    api_speed = ApiTime.model_json_schema()["properties"]["speed_id"]["anyOf"]
    assert {"minLength": 1, "type": "string"} in api_speed
    api_age = ApiTime.model_json_schema()["properties"]["age_id"]["anyOf"]
    assert {"minLength": 1, "type": "string"} in api_age
    assert {"type": "null"} in api_age
    world_speed = WorldTimeResult.model_json_schema()["properties"]["speed_id"]["anyOf"]
    assert {"minLength": 1, "type": "string"} in world_speed
    for model in (ApiGod, OverlayGod):
        patron_id = model.model_json_schema()["properties"]["patron_kingdom_id"]["anyOf"]
        assert {"minimum": 1, "type": "integer"} in patron_id
        assert {"type": "null"} in patron_id
    sheet = CharacterSheet.model_json_schema()
    assert sheet["properties"]["color_hex"]["pattern"] == COLOR_HEX_RE.pattern
    episode = EpisodeRecord.model_json_schema()
    assert episode["properties"]["episode_id"]["pattern"] == EPISODE_ID_RE.pattern


def _voice(**overrides: object) -> Voice:
    data: dict[str, object] = {
        "engine": "kokoro",
        "voice_id": "am_adam",
        "speed": 1.0,
        "pitch": 0.0,
    }
    data.update(overrides)
    return Voice.model_validate(data)


def _god(**overrides: object) -> GodConfig:
    data: dict[str, object] = {
        "id": "ignis",
        "role": "god",
        "token_env": "AIGOD_TOKEN_IGNIS",
        "persona": "host",
    }
    data.update(overrides)
    return GodConfig.model_validate(data)


def _api_god(**overrides: object) -> ApiGod:
    data: dict[str, object] = {
        "god_id": "ignis",
        "name": "Ignis",
        "role": "god",
        "color_hex": "#E8572A",
        "mana": 0,
        "mana_max": 0,
    }
    data.update(overrides)
    return ApiGod.model_validate(data)


def _overlay_god(**overrides: object) -> OverlayGod:
    data: dict[str, object] = {
        "god_id": "ignis",
        "name": "Ignis",
        "color_hex": "#E8572A",
        "mana": 0,
        "mana_max": 0,
        "portrait_urls": {},
    }
    data.update(overrides)
    return OverlayGod.model_validate(data)


def _api_time(**overrides: object) -> ApiTime:
    data: dict[str, object] = {
        "year": 4,
        "game_time": 1.5,
        "wall_time": "2026-12-03T19:40:00Z",
        "paused": False,
    }
    data.update(overrides)
    return ApiTime.model_validate(data)


def _tts(device: str) -> TtsConfig:
    return TtsConfig.model_validate({"engine": "kokoro", "device": device, "live_playback": False})


@pytest.mark.parametrize(
    ("accepted", "build"),
    [
        pytest.param(
            False,
            lambda: ControlRequest.model_validate({"action": "approve", "request_id": ""}),
            id="approve-empty-request-id",
        ),
        pytest.param(
            False,
            lambda: ControlRequest.model_validate({"action": "reject", "request_id": ""}),
            id="reject-empty-request-id",
        ),
        pytest.param(
            False,
            lambda: ControlRequest.model_validate({"action": "speed", "speed_id": ""}),
            id="speed-empty-speed-id",
        ),
        pytest.param(True, lambda: _voice(speed=0.5), id="voice-speed-0.5"),
        pytest.param(True, lambda: _voice(speed=2.0), id="voice-speed-2.0"),
        pytest.param(True, lambda: _voice(pitch=-12), id="voice-pitch--12"),
        pytest.param(True, lambda: _voice(pitch=12), id="voice-pitch-12"),
        pytest.param(False, lambda: _voice(speed=0.49), id="voice-speed-0.49"),
        pytest.param(False, lambda: _voice(speed=2.01), id="voice-speed-2.01"),
        pytest.param(False, lambda: _voice(pitch=-12.01), id="voice-pitch--12.01"),
        pytest.param(False, lambda: _voice(pitch=12.01), id="voice-pitch-12.01"),
        pytest.param(False, lambda: _voice(speed=True), id="voice-speed-bool"),
        pytest.param(False, lambda: _voice(pitch=True), id="voice-pitch-bool"),
        pytest.param(False, lambda: _tts("gpu"), id="tts-device-gpu"),
        pytest.param(False, lambda: _tts("CUDA"), id="tts-device-CUDA"),
        pytest.param(False, lambda: _god(patron_kingdom=0), id="patron-kingdom-0"),
        pytest.param(True, lambda: _god(patron_kingdom=1), id="patron-kingdom-1"),
        pytest.param(False, lambda: _api_time(age_id=""), id="age-id-empty"),
        pytest.param(True, lambda: _api_time(age_id="age_hope"), id="age-id-present"),
        pytest.param(False, lambda: _api_god(patron_kingdom_id=0), id="api-patron-0"),
        pytest.param(True, lambda: _api_god(patron_kingdom_id=1), id="api-patron-1"),
        pytest.param(True, lambda: _api_god(patron_kingdom_id=None), id="api-patron-null"),
        pytest.param(False, lambda: _overlay_god(patron_kingdom_id=0), id="overlay-patron-0"),
        pytest.param(True, lambda: _overlay_god(patron_kingdom_id=1), id="overlay-patron-1"),
    ],
)
def test_contract_bounds(accepted: bool, build) -> None:
    if accepted:
        build()
        return
    with pytest.raises(ValidationError):
        build()


_WORLD_TIME = {"year": 4, "game_time": 1.5, "age_id": "age_hope", "paused": False}
_API_CLOCK = {
    "year": 4,
    "game_time": 1.5,
    "wall_time": "2026-12-03T19:40:00Z",
    "paused": False,
    "age_id": "age_hope",
}


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
@pytest.mark.parametrize(
    ("model", "field", "base"),
    [
        pytest.param(Event, "game_time", CONTRACT_EVENT, id="Event-game_time"),
        pytest.param(Event, "rec_time", CONTRACT_EVENT, id="Event-rec_time"),
        pytest.param(EventMatch, "game_time", {"type": "king_killed"}, id="EventMatch-game_time"),
        pytest.param(EventMatch, "rec_time", {"type": "king_killed"}, id="EventMatch-rec_time"),
        pytest.param(ApiTime, "game_time", _API_CLOCK, id="ApiTime-game_time"),
        pytest.param(ApiTime, "rec_time", _API_CLOCK, id="ApiTime-rec_time"),
        pytest.param(WorldTimeResult, "game_time", _WORLD_TIME, id="WorldTimeResult-game_time"),
    ],
)
def test_non_finite_times_rejected_from_python_and_json(
    model: type[BaseModel], field: str, base: dict[str, object], bad: float
) -> None:
    payload = {**base, field: bad}
    with pytest.raises(ValidationError):
        model.model_validate(payload)
    with pytest.raises(ValidationError):
        model.model_validate_json(json.dumps(payload))


def test_schema_keys_are_sorted() -> None:
    raw = json.loads((SCHEMAS / "Event.json").read_text(encoding="utf-8"))

    def walk(node: object) -> None:
        if isinstance(node, dict):
            assert list(node) == sorted(node)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(raw)
