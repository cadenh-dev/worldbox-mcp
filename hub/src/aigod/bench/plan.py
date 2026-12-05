"""Pure plan generation and per-run TOML changes."""

import json
import re
import tomllib
from decimal import Decimal

from pydantic import Field

from aigod.bench.config import BenchConfig, ModelPair, as_pair
from aigod.contracts.common import ContractModel, GodId
from aigod.contracts.config import BalanceConfig, GodConfig
from aigod.contracts.errors import HubError, HubErrorCode

_GOD_HEADER = re.compile(r"""^[ \t]*\[\[[ \t]*(?:god|"god"|'god')[ \t]*\]\]""", re.M)


class RunPlan(ContractModel):
    n: int = Field(ge=1)
    seats: dict[GodId, ModelPair]


class BenchPlan(ContractModel):
    runs: list[RunPlan]
    balance: BalanceConfig
    seated_budget_usd: Decimal


def make_plan(bench: BenchConfig, gods: list[GodConfig], balance: BalanceConfig) -> BenchPlan:
    seats = list(bench.seats)
    pairs = [as_pair(value) for value in bench.seats.values()]
    runs = []
    for _ in range(bench.repeats):
        for offset in range(len(seats) if bench.rotate else 1):
            ordered = pairs[offset:] + pairs[:offset]
            runs.append(RunPlan(n=len(runs) + 1, seats=dict(zip(seats, ordered, strict=True))))
    budget = sum(
        (
            Decimal(str(god.runner.budget_usd))
            for god in gods
            if god.id in bench.seats and god.runner
        ),
        Decimal(0),
    )
    return BenchPlan(runs=runs, balance=balance, seated_budget_usd=budget * len(runs))


def rewrite_gods(source: str, seats: dict[str, ModelPair]) -> str:
    """Replace seated tables and preserve every byte of the other tables."""
    text = source.removeprefix("\ufeff")
    gods = tomllib.loads(text)["god"]
    starts = []
    for match in _GOD_HEADER.finditer(text):
        # A header-shaped line inside a multiline TOML string is not a boundary.
        try:
            prefix = tomllib.loads(text[: match.start()])
        except tomllib.TOMLDecodeError:
            continue
        if len(prefix.get("god", [])) == len(starts):
            starts.append(match.start())
    if len(starts) != len(gods):
        raise HubError(HubErrorCode.BAD_ARGS, "gods.toml must use [[god]] tables")
    parts = [source[: len(source) - len(text)], text[: starts[0]]]
    ends = starts[1:] + [len(text)]
    for start, end, god in zip(starts, ends, gods, strict=True):
        pair = seats.get(god["id"])
        if pair is None:
            parts.append(text[start:end])
            continue
        god["runner"].update(enabled=True, routine_model=pair.routine, major_model=pair.major)
        parts.append("[[god]]\n" + toml_fields(god) + "\n")
    return "".join(parts)


def toml_fields(values: dict) -> str:
    """Write the basic TOML types used by the validated hub and god configs."""
    return "".join(f"{_string(key)} = {_toml(value)}\n" for key, value in values.items())


def _string(value: str) -> str:
    # TOML accepts JSON string escapes and Unicode, but DEL must be escaped too.
    return json.dumps(value, ensure_ascii=False).replace("\x7f", r"\u007f")


def _toml(value: object) -> str:
    if isinstance(value, dict):
        fields = ", ".join(f"{_string(key)} = {_toml(item)}" for key, item in value.items())
        return "{ " + fields + " }"
    if isinstance(value, str):
        return _string(value)
    return json.dumps(value)
