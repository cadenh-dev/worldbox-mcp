"""Auto patrons from list_kingdoms, including the fake world's four kingdoms."""

from __future__ import annotations

from typing import Any

import pytest

from aigod.contracts.common import Role
from aigod.contracts.config import GodConfig, GodsFile
from aigod.core.config import load_gods
from aigod.gods.registry import GodRegistry


def god_config(
    god_id: str,
    role: str = "god",
    patron: str | int | None = "auto",
) -> GodConfig:
    payload: dict[str, object] = {
        "id": god_id,
        "role": role,
        "token_env": f"AIGOD_TOKEN_{god_id.upper()}",
        "persona": "persona",
    }
    if role == "god":
        if patron is not None:
            payload["patron_kingdom"] = patron
        payload["mana"] = {"start": 10, "max": 20, "regen_per_year": 1}
    return GodConfig.model_validate(payload)


def registry_of(*configs: GodConfig, environ: dict[str, str]) -> GodRegistry:
    return GodRegistry(GodsFile(god=list(configs)), environ=environ)


class _Kingdoms:
    """A bridge whose only command is `list_kingdoms`."""

    def __init__(self, items: list[dict[str, object]]) -> None:
        self.items = items
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((name, args))
        return {"items": self.items}


def test_example_gods_file_loads(config_dir) -> None:
    gods = load_gods(config_dir / "gods.example.toml")
    assert [god.id for god in gods.god] == ["ignis", "mira", "director"]
    ignis = gods.god[0]
    assert ignis.runner is not None
    assert ignis.runner.major_model == "openai:CHOOSE_MODEL"
    assert gods.god[2].patron_kingdom is None
    assert gods.god[2].mana is None

    registry = GodRegistry(
        gods,
        environ={
            "AIGOD_TOKEN_IGNIS": "example-ignis",
            "AIGOD_TOKEN_MIRA": "example-mira",
            "AIGOD_TOKEN_DIRECTOR": "example-director",
        },
    )
    assert registry.get("ignis").config.runner is not None
    assert registry.get("ignis").config.runner.major_model == "openai:CHOOSE_MODEL"
    assert "example-ignis" not in repr(registry)


async def test_auto_patrons_take_the_largest_two_on_the_fake_world(bridge, config_dir) -> None:
    gods = load_gods(config_dir / "gods.example.toml")
    registry = GodRegistry(
        gods,
        environ={
            "AIGOD_TOKEN_IGNIS": "example-ignis",
            "AIGOD_TOKEN_MIRA": "example-mira",
            "AIGOD_TOKEN_DIRECTOR": "example-director",
        },
    )
    await registry.resolve_patrons(bridge)

    result = await bridge.call("list_kingdoms", {})
    pairs = [(int(row["id"]), int(row["units_count"])) for row in result["items"]]
    largest = [kingdom_id for kingdom_id, _pop in sorted(pairs, key=lambda pair: -pair[1])]

    assert len(pairs) == 4
    assert registry.get("ignis").role == Role.god
    assert registry.get("mira").role == Role.god
    assigned = [
        registry.get("ignis").patron_kingdom_id,
        registry.get("mira").patron_kingdom_id,
    ]
    assert assigned == largest[:2]
    assert registry.get("director").patron_kingdom_id is None
    assert registry.get("director").role == Role.director


async def test_integer_patrons_are_kept_and_roles_without_one_are_skipped() -> None:
    registry = registry_of(
        god_config("narrator", role="narrator", patron=None),
        god_config("ignis", patron=2),
        god_config("mira", patron="auto"),
        environ={
            "AIGOD_TOKEN_NARRATOR": "n",
            "AIGOD_TOKEN_IGNIS": "i",
            "AIGOD_TOKEN_MIRA": "m",
        },
    )
    assert registry.get("ignis").patron_kingdom_id == 2
    assert registry.get("mira").patron_kingdom_id is None

    bridge = _Kingdoms(
        [
            {"id": 1, "units_count": 5},
            {"id": 2, "units_count": 90},
            {"id": 3, "units_count": 40},
            {"id": 4, "units_count": 10},
        ]
    )
    await registry.resolve_patrons(bridge)

    assert bridge.calls == [("list_kingdoms", {})]
    assert registry.get("narrator").patron_kingdom_id is None
    assert registry.get("ignis").patron_kingdom_id == 2
    assert registry.get("mira").patron_kingdom_id == 3


async def test_auto_order_follows_the_gods_file_when_sizes_differ() -> None:
    registry = registry_of(
        god_config("ignis", patron="auto"),
        god_config("mira", patron="auto"),
        environ={"AIGOD_TOKEN_IGNIS": "i", "AIGOD_TOKEN_MIRA": "m"},
    )
    bridge = _Kingdoms(
        [
            {"id": 1, "units_count": 5},
            {"id": 2, "units_count": 90},
            {"id": 3, "units_count": 40},
            {"id": 4, "units_count": 10},
        ]
    )
    await registry.resolve_patrons(bridge)
    assert registry.get("ignis").patron_kingdom_id == 2
    assert registry.get("mira").patron_kingdom_id == 3


async def test_auto_stays_unset_when_no_kingdom_is_left(caplog: pytest.LogCaptureFixture) -> None:
    registry = registry_of(
        god_config("ignis", patron=1),
        god_config("mira", patron="auto"),
        environ={"AIGOD_TOKEN_IGNIS": "ignis-token", "AIGOD_TOKEN_MIRA": "mira-token"},
    )
    bridge = _Kingdoms([{"id": 1, "units_count": 4}])
    with caplog.at_level("WARNING"):
        await registry.resolve_patrons(bridge)
    assert registry.get("ignis").patron_kingdom_id == 1
    assert registry.get("mira").patron_kingdom_id is None
    assert "mira" in caplog.text
    assert "ignis-token" not in caplog.text
    assert "mira-token" not in caplog.text


async def test_by_token_identity_is_a_snapshot_and_get_is_current() -> None:
    registry = registry_of(god_config("ignis"), environ={"AIGOD_TOKEN_IGNIS": "i"})
    snapshot = registry.by_token("i")
    assert snapshot is not None
    await registry.resolve_patrons(_Kingdoms([{"id": 7, "units_count": 3}]))
    assert snapshot.patron_kingdom_id is None
    assert registry.get("ignis").patron_kingdom_id == 7
    again = registry.by_token("i")
    assert again is not None
    assert again.patron_kingdom_id == 7  # a new lookup sees the current value


async def test_identities_show_the_resolved_patrons() -> None:
    registry = registry_of(
        god_config("ignis"),
        god_config("mira", patron=4),
        environ={"AIGOD_TOKEN_IGNIS": "i", "AIGOD_TOKEN_MIRA": "m"},
    )
    await registry.resolve_patrons(
        _Kingdoms([{"id": 4, "units_count": 9}, {"id": 8, "units_count": 5}])
    )
    assert [(i.god_id, i.patron_kingdom_id) for i in registry.identities()] == [
        ("ignis", 8),
        ("mira", 4),
    ]


async def test_configured_id_missing_from_list_kingdoms_warns_and_is_kept(
    caplog: pytest.LogCaptureFixture,
) -> None:
    registry = registry_of(
        god_config("ignis", patron=99),
        god_config("mira", patron="auto"),
        environ={"AIGOD_TOKEN_IGNIS": "ignis-token", "AIGOD_TOKEN_MIRA": "mira-token"},
    )
    with caplog.at_level("WARNING"):
        await registry.resolve_patrons(
            _Kingdoms([{"id": 1, "units_count": 5}, {"id": 2, "units_count": 9}])
        )
    assert registry.get("ignis").patron_kingdom_id == 99
    assert registry.get("mira").patron_kingdom_id == 2
    assert "ignis" in caplog.text
    assert "99" in caplog.text
    assert "ignis-token" not in caplog.text


async def test_two_gods_claiming_the_same_id_warn_and_keep_both(
    caplog: pytest.LogCaptureFixture,
) -> None:
    registry = registry_of(
        god_config("ignis", patron=2),
        god_config("mira", patron=2),
        god_config("sol", patron="auto"),
        environ={"AIGOD_TOKEN_IGNIS": "i", "AIGOD_TOKEN_MIRA": "m", "AIGOD_TOKEN_SOL": "s"},
    )
    with caplog.at_level("WARNING"):
        await registry.resolve_patrons(
            _Kingdoms([{"id": 1, "units_count": 5}, {"id": 2, "units_count": 9}])
        )
    assert registry.get("ignis").patron_kingdom_id == 2
    assert registry.get("mira").patron_kingdom_id == 2
    assert registry.get("sol").patron_kingdom_id == 1
    assert "ignis" in caplog.text
    assert "mira" in caplog.text
    assert "both claim" in caplog.text


async def test_valid_distinct_integer_ids_log_no_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    registry = registry_of(
        god_config("ignis", patron=1),
        god_config("mira", patron=2),
        environ={"AIGOD_TOKEN_IGNIS": "i", "AIGOD_TOKEN_MIRA": "m"},
    )
    with caplog.at_level("WARNING"):
        await registry.resolve_patrons(
            _Kingdoms([{"id": 1, "units_count": 5}, {"id": 2, "units_count": 9}])
        )
    assert caplog.text == ""


async def test_equal_populations_keep_the_bridge_order() -> None:
    registry = registry_of(
        god_config("ignis"),
        god_config("mira"),
        god_config("sol"),
        environ={"AIGOD_TOKEN_IGNIS": "i", "AIGOD_TOKEN_MIRA": "m", "AIGOD_TOKEN_SOL": "s"},
    )
    await registry.resolve_patrons(
        _Kingdoms(
            [
                {"id": 5, "units_count": 10},
                {"id": 3, "units_count": 10},
                {"id": 9, "units_count": 10},
                {"id": 1, "units_count": 2},
            ]
        )
    )
    assert [i.patron_kingdom_id for i in registry.identities()] == [5, 3, 9]


async def test_disabled_and_tokenless_auto_gods_still_take_a_kingdom() -> None:
    registry = registry_of(
        god_config("ignis"),  # no token: disabled
        god_config("mira"),
        god_config("sol"),
        environ={"AIGOD_TOKEN_MIRA": "m", "AIGOD_TOKEN_SOL": "s"},
    )
    registry.disable("mira")
    await registry.resolve_patrons(
        _Kingdoms(
            [
                {"id": 1, "units_count": 30},
                {"id": 2, "units_count": 20},
                {"id": 3, "units_count": 10},
            ]
        )
    )
    assert [i.patron_kingdom_id for i in registry.identities()] == [1, 2, 3]


async def test_resolve_patrons_can_run_again_for_a_new_world() -> None:
    registry = registry_of(
        god_config("ignis"),
        god_config("mira"),
        environ={"AIGOD_TOKEN_IGNIS": "i", "AIGOD_TOKEN_MIRA": "m"},
    )
    await registry.resolve_patrons(
        _Kingdoms([{"id": 1, "units_count": 9}, {"id": 2, "units_count": 5}])
    )
    assert [i.patron_kingdom_id for i in registry.identities()] == [1, 2]
    await registry.resolve_patrons(_Kingdoms([{"id": 7, "units_count": 1}]))
    assert [i.patron_kingdom_id for i in registry.identities()] == [7, None]
