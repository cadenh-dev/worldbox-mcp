"""Scenario listing follow-ups of WP r05 (x11 items 7 and 8)."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest
from scenarios_support import write_scenario

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.rules.scenarios.load import find_scenario, list_scenarios

SCENARIO = """
id = "{scenario_id}"
title = "{title}"
world = {{ mode = "load", save = "save1" }}
speed = "x1"
max_years = 10
gods = ["ignis", "nix"]
"""

# `gods` must be a list of strings, so the model rejects the string.
BROKEN_SCENARIO = """
id = "broken"
title = "Broken"
world = { mode = "load", save = "save1" }
speed = "x1"
max_years = 10
gods = "ignis"
"""


def test_a_broken_scenario_file_is_skipped_with_a_warning_and_still_fails_to_load(
    tmp_path, caplog: pytest.LogCaptureFixture
) -> None:
    cfg_dir = tmp_path / "config"
    write_scenario(cfg_dir, "good", SCENARIO.format(scenario_id="good", title="Good"))
    write_scenario(cfg_dir, "broken", BROKEN_SCENARIO)

    with caplog.at_level(logging.WARNING):
        rows = list_scenarios(cfg_dir)

    ids = [scenario_id for scenario_id, _title, _path in rows]
    assert "good" in ids
    assert "broken" not in ids
    assert "broken.toml" in caplog.text
    with pytest.raises(HubError) as raised:
        find_scenario(cfg_dir, "broken")
    assert raised.value.code is HubErrorCode.BAD_ARGS
    assert "broken.toml" in raised.value.message


def test_a_utf16_scenario_is_skipped_with_a_warning(tmp_path, caplog) -> None:
    cfg_dir = tmp_path / "config"
    good = write_scenario(cfg_dir, "good", SCENARIO.format(scenario_id="good", title="Good"))
    bad = good.with_name("utf16.toml")
    bad.write_text(SCENARIO.format(scenario_id="utf16", title="UTF-16"), encoding="utf-16")

    with caplog.at_level(logging.WARNING):
        rows = list_scenarios(cfg_dir)

    assert ("good", "Good", good) in rows
    assert all(path != bad for _, _, path in rows)
    assert "utf16.toml" in caplog.text


def test_an_unreadable_scenario_is_skipped_with_a_warning(tmp_path, caplog, monkeypatch) -> None:
    cfg_dir = tmp_path / "config"
    good = write_scenario(cfg_dir, "good", SCENARIO.format(scenario_id="good", title="Good"))
    bad = write_scenario(cfg_dir, "locked", SCENARIO.format(scenario_id="locked", title="Locked"))
    read_text = Path.read_text

    def read_or_deny(path: Path, *args, **kwargs) -> str:
        if path == bad:
            raise PermissionError("access denied")
        return read_text(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read_or_deny)
    with caplog.at_level(logging.WARNING):
        rows = list_scenarios(cfg_dir)

    assert ("good", "Good", good) in rows
    assert all(path != bad for _, _, path in rows)
    assert "locked.toml" in caplog.text


def test_an_objective_god_outside_the_scenario_gods_is_bad_args(tmp_path) -> None:
    cfg_dir = tmp_path / "config"
    write_scenario(
        cfg_dir,
        "stray",
        SCENARIO.format(scenario_id="stray", title="Stray")
        + """
[[objectives]]
id = "own_king"
god = "mira"
predicate = { year = { op = ">=", value = 5 } }
check = "always"
points = 10
""",
    )

    with pytest.raises(HubError) as raised:
        find_scenario(cfg_dir, "stray")

    assert raised.value.code is HubErrorCode.BAD_ARGS
    assert "own_king" in raised.value.message
    assert "mira" in raised.value.message
