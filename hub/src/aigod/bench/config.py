"""Benchmark configuration and preflight checks."""

import tomllib
from pathlib import Path
from typing import Annotated

from pydantic import Field, StringConstraints, ValidationError

from aigod.contracts.common import ContractModel, GodId, Role
from aigod.contracts.config import GodConfig, HubConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.config import load_gods
from aigod.runner.llm import ModelConfig, load_model_tables

ModelId = Annotated[str, StringConstraints(pattern=r"^[^:\s]+:[^\s]+$")]


class ModelPair(ContractModel, frozen=True):
    routine: ModelId
    major: ModelId

    @property
    def label(self) -> str:
        if self.routine == self.major:
            return self.routine
        return f"{self.routine}+{self.major}"


class BenchConfig(ContractModel):
    bench_id: str = Field(pattern=r"^[a-z0-9-]{1,40}$")
    scenario: str = Field(min_length=1)
    repeats: int = Field(strict=True, ge=1, le=50)
    rotate: bool = Field(strict=True)
    max_wall_s: int = Field(strict=True, ge=60, le=86400)
    seeds: list[int] = Field(default_factory=list)
    seats: dict[GodId, ModelId | ModelPair] = Field(min_length=1)


def load_bench(path: Path) -> BenchConfig:
    try:
        return BenchConfig.model_validate(tomllib.loads(path.read_text(encoding="utf-8-sig")))
    except (OSError, ValueError) as exc:
        raise HubError(HubErrorCode.BAD_ARGS, f"invalid benchmark {path.name}: {exc}") from exc


def as_pair(value: str | ModelPair) -> ModelPair:
    return value if isinstance(value, ModelPair) else ModelPair(routine=value, major=value)


def validate_config(bench: BenchConfig, directory: Path, hub: HubConfig) -> list[GodConfig]:
    """Check all assignments before a scenario subprocess can start."""
    try:
        gods = load_gods(directory / "gods.toml").god
    except (HubError, OSError) as exc:
        raise HubError(HubErrorCode.BAD_ARGS, "expected valid gods.toml") from exc
    entries = {god.id: god for god in gods}
    for seat in bench.seats:
        god = entries.get(seat)
        if god is None or god.role != Role.god:
            raise HubError(HubErrorCode.BAD_ARGS, f"seat {seat} must name a god in gods.toml")
        if god.runner is None or not 0 < god.runner.budget_usd < float("inf"):
            raise HubError(
                HubErrorCode.BAD_ARGS, f"seat {seat} needs a positive finite runner budget"
            )

    models_file = Path(hub.runner.models_file if hub.runner else "models.toml")
    try:
        if models_file.is_absolute() or not (directory / models_file).resolve().is_relative_to(
            directory.resolve()
        ):
            raise ValueError("expected a path within the config directory")
        models = load_model_tables(directory / models_file)
    except (OSError, ValueError) as exc:
        raise HubError(
            HubErrorCode.BAD_ARGS, f"expected a valid model table in {models_file}"
        ) from exc

    pairs: dict[str, ModelPair] = {}
    checked = set()
    for value in bench.seats.values():
        pair = as_pair(value)
        if pairs.setdefault(pair.label, pair) != pair:
            raise HubError(HubErrorCode.BAD_ARGS, f"ambiguous benchmark entry label: {pair.label}")
        for model in (pair.routine, pair.major):
            if model in checked:
                continue
            if "CHOOSE_MODEL" in model or model not in models:
                raise HubError(HubErrorCode.BAD_ARGS, f"unknown or placeholder model: {model}")
            try:
                ModelConfig.model_validate(models[model])
            except ValidationError as exc:
                raise HubError(HubErrorCode.BAD_ARGS, f"invalid model table for {model}") from exc
            checked.add(model)
    return gods
