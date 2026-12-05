"""`DecisionLog` records actions, answers queries, and survives a reopen."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pytest

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.logs import ActionRecord
from aigod.core.episode import JsonlReader
from aigod.decisions import DecisionLog


@dataclass
class FakeEpisode:
    """Stand-in for the episode: the log needs only its folder."""

    path: Path


def make_action(seq: int, **overrides: object) -> ActionRecord:
    """A minimal valid record; `overrides` win."""
    fields: dict[str, object] = {
        "seq": seq,
        "god_id": "zeus",
        "role": "god",
        "tool": "spawn_mob",
        "args": {"unit": "human", "x": 10, "y": 20},
        "intent": "seed a village",
        "ok": True,
        "cost": 5,
        "mana_after": 95,
        "year": 12,
        "wall_time": datetime(2025, 1, 1, 12, 0, tzinfo=UTC),
        "rec_time": 34.5,
        "latency_ms": 12,
        "via": "mcp",
    }
    fields.update(overrides)
    return ActionRecord(**fields)


async def test_record_writes_all_fields(tmp_path: Path) -> None:
    log = DecisionLog(FakeEpisode(tmp_path))
    full = make_action(
        1,
        model="mistral-large",
        tokens_in=120,
        tokens_out=30,
        usd=0.25,
        via="runner",
    )
    failed = make_action(
        2,
        ok=False,
        error_code="GAME_REJECTED",
        intent=None,
        year=None,
        rec_time=None,
    )
    await log.record(full)
    await log.record(failed)
    in_file = list(JsonlReader(tmp_path / "decisions.jsonl", ActionRecord))
    assert in_file == [full, failed]


async def test_query_filters_by_god_seq_and_limit(tmp_path: Path) -> None:
    log = DecisionLog(FakeEpisode(tmp_path))
    for seq in range(1, 7):
        god = "zeus" if seq % 2 == 1 else "hera"
        await log.record(make_action(seq, god_id=god))
    assert [record.seq for record in log.query()] == [1, 2, 3, 4, 5, 6]
    assert [record.seq for record in log.query(god_id="zeus")] == [1, 3, 5]
    assert [record.seq for record in log.query(after_seq=3)] == [4, 5, 6]
    assert [record.seq for record in log.query(god_id="hera", after_seq=2)] == [4, 6]
    assert [record.seq for record in log.query(limit=2)] == [5, 6]
    assert log.query(after_seq=6) == []
    assert log.query(god_id="apollo") == []
    # Newest last, even with the default limit of 50.
    assert log.query()[-1].seq == 6


async def test_query_returns_copies(tmp_path: Path) -> None:
    log = DecisionLog(FakeEpisode(tmp_path))
    await log.record(make_action(1))
    stored = log.query()[0]
    stored.args["x"] = 999
    assert log.query()[0].args["x"] == 10


def test_query_rejects_bad_limit(tmp_path: Path) -> None:
    log = DecisionLog(FakeEpisode(tmp_path))
    for bad in (0, 501, "50", True, None):
        with pytest.raises(HubError) as caught:
            log.query(limit=bad)  # type: ignore[arg-type]
        assert caught.value.code == HubErrorCode.BAD_ARGS
    assert log.query(limit=1) == []
    assert log.query(limit=500) == []


async def test_costs_sums_per_god(tmp_path: Path) -> None:
    log = DecisionLog(FakeEpisode(tmp_path))
    await log.record(make_action(1, cost=5, tokens_in=100, tokens_out=20, usd=0.25))
    await log.record(make_action(2, cost=7, ok=False, error_code="GAME_REJECTED"))
    await log.record(make_action(3, god_id="hera", cost=3))
    assert log.costs() == {
        "zeus": {
            "cost": 12,
            "calls": 2,
            "ok": 1,
            "tokens_in": 100,
            "tokens_out": 20,
            "usd": pytest.approx(0.25),
        },
        "hera": {"cost": 3, "calls": 1, "ok": 1},
    }


def test_next_seq_reserves_distinct_values(tmp_path: Path) -> None:
    log = DecisionLog(FakeEpisode(tmp_path))
    assert [log.next_seq(), log.next_seq()] == [1, 2]


async def test_gaps_are_not_renumbered(tmp_path: Path) -> None:
    log = DecisionLog(FakeEpisode(tmp_path))
    await log.record(make_action(1))
    # Seq 2 was a cancelled call and leaves no record.
    await log.record(make_action(3, ok=False, error_code="INSUFFICIENT_MANA"))
    assert log.next_seq() == 4
    in_file = list(JsonlReader(tmp_path / "decisions.jsonl", ActionRecord))
    assert [record.seq for record in in_file] == [1, 3]


async def test_reopen_continues_after_highest_seq(tmp_path: Path) -> None:
    log = DecisionLog(FakeEpisode(tmp_path))
    for seq in (1, 2, 5):
        await log.record(make_action(seq))
    reopened = DecisionLog(FakeEpisode(tmp_path))
    assert reopened.next_seq() == 6
    assert [record.seq for record in reopened.query()] == [1, 2, 5]
    assert reopened.costs()["zeus"]["calls"] == 3
    fresh = make_action(6)
    await reopened.record(fresh)
    assert reopened.query(after_seq=5) == [fresh]
    in_file = list(JsonlReader(tmp_path / "decisions.jsonl", ActionRecord))
    assert [record.seq for record in in_file] == [1, 2, 5, 6]


async def test_reopen_skips_torn_last_line(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    log = DecisionLog(FakeEpisode(tmp_path))
    await log.record(make_action(1))
    with (tmp_path / "decisions.jsonl").open("a", encoding="utf-8") as handle:
        handle.write('{"seq": 2, "god_i')  # a crash cut this write short
    with caplog.at_level(logging.WARNING):
        reopened = DecisionLog(FakeEpisode(tmp_path))
    assert reopened.next_seq() == 2
    assert [record.seq for record in reopened.query()] == [1]
    assert "skipping invalid trailing" in caplog.text


async def test_corrupt_middle_line_raises_internal(tmp_path: Path) -> None:
    log = DecisionLog(FakeEpisode(tmp_path))
    await log.record(make_action(1))
    await log.record(make_action(2))
    lines = (tmp_path / "decisions.jsonl").read_text(encoding="utf-8").splitlines()
    lines.insert(1, "{oops")
    (tmp_path / "decisions.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(HubError) as caught:
        DecisionLog(FakeEpisode(tmp_path))
    assert caught.value.code == HubErrorCode.INTERNAL


@pytest.mark.parametrize("fragment", [b'{"seq": 2, "god_i', b"{}\n", b'{"seq": 2, "name": "\xc3'])
async def test_torn_tail_is_repaired_so_later_records_survive(
    tmp_path: Path, fragment: bytes
) -> None:
    log = DecisionLog(FakeEpisode(tmp_path))
    await log.record(make_action(1))
    with (tmp_path / "decisions.jsonl").open("ab") as handle:
        handle.write(fragment)  # a crash cut this write short
    reopened = DecisionLog(FakeEpisode(tmp_path))
    await reopened.record(make_action(2))
    await reopened.record(make_action(3))
    again = DecisionLog(FakeEpisode(tmp_path))
    assert [record.seq for record in again.query()] == [1, 2, 3]
    in_file = list(JsonlReader(tmp_path / "decisions.jsonl", ActionRecord))
    assert [record.seq for record in in_file] == [1, 2, 3]


async def test_valid_last_line_without_newline_is_kept(tmp_path: Path) -> None:
    path = tmp_path / "decisions.jsonl"
    path.write_text(make_action(1).model_dump_json(), encoding="utf-8")  # no newline
    log = DecisionLog(FakeEpisode(tmp_path))
    await log.record(make_action(2))
    again = DecisionLog(FakeEpisode(tmp_path))
    assert [record.seq for record in again.query()] == [1, 2]


async def test_torn_tail_is_repaired_before_append_while_running(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    log = DecisionLog(FakeEpisode(tmp_path))
    await log.record(make_action(1))
    with (tmp_path / "decisions.jsonl").open("ab") as handle:
        handle.write(b'{"seq": 2, "god_i')  # a crash cut this write short
    with caplog.at_level(logging.WARNING):
        await log.record(make_action(3))
    raw = (tmp_path / "decisions.jsonl").read_bytes()
    assert b'{"seq": 2, "god_i' not in raw
    lines = [line for line in raw.split(b"\n") if line]
    assert len(lines) == 2
    assert [ActionRecord.model_validate_json(line).seq for line in lines] == [1, 3]
    assert "torn" in caplog.text
    reopened = DecisionLog(FakeEpisode(tmp_path))
    assert [record.seq for record in reopened.query()] == [1, 3]
    assert reopened.next_seq() == 4


async def test_valid_last_line_without_newline_is_completed_before_append(
    tmp_path: Path,
) -> None:
    log = DecisionLog(FakeEpisode(tmp_path))
    await log.record(make_action(1))
    path = tmp_path / "decisions.jsonl"
    path.write_bytes(path.read_bytes().rstrip(b"\n"))  # the newline was lost
    await log.record(make_action(2))
    raw = path.read_bytes()
    lines = [line for line in raw.split(b"\n") if line]
    assert len(lines) == 2
    assert [ActionRecord.model_validate_json(line).seq for line in lines] == [1, 2]
    again = DecisionLog(FakeEpisode(tmp_path))
    assert [record.seq for record in again.query()] == [1, 2]


async def test_record_past_unreserved_seq_raises_next_seq(tmp_path: Path) -> None:
    # Ported from the salvage h10-r2 test: a record beyond every reserved
    # seq pushes later reservations past it, so seqs stay increasing.
    log = DecisionLog(FakeEpisode(tmp_path))
    assert log.next_seq() == 1
    await log.record(make_action(7))
    assert log.next_seq() == 8
    await log.record(make_action(8))
    assert log.next_seq() == 9


async def test_line_separator_in_final_record_survives_repair(tmp_path: Path) -> None:
    log = DecisionLog(FakeEpisode(tmp_path))
    record = make_action(1, intent="hold\u2028the line")
    line = json.dumps(record.model_dump(mode="json"), ensure_ascii=False)
    path = tmp_path / "decisions.jsonl"
    # A raw U+2028 inside the record and no trailing newline: the repair
    # must split on b"\n" only, so the record keeps its line.
    path.write_text(line, encoding="utf-8", newline="\n")
    await log.record(make_action(2))
    raw = path.read_bytes()
    lines = [part for part in raw.split(b"\n") if part]
    assert len(lines) == 2
    assert [ActionRecord.model_validate_json(part).seq for part in lines] == [1, 2]
    again = DecisionLog(FakeEpisode(tmp_path))
    assert again.query()[0].intent == "hold\u2028the line"
