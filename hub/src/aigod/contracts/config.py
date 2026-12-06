"""Config file shapes. CONTRACTS.md section 9, plus the scenario file in section 6.6.

These models parse data. They do not read files.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import Field, field_validator, model_validator

from aigod.contracts.common import (
    ContractModel,
    GodId,
    PatronKingdom,
    Role,
    check_god_id,
)
from aigod.contracts.rules import Predicate


class TierName(StrEnum):
    """Mana cost band."""

    free = "free"
    minor = "minor"
    moderate = "moderate"
    major = "major"
    cataclysm = "cataclysm"


class ObjectiveCheck(StrEnum):
    """When a scenario objective is scored."""

    at_end = "at_end"
    always = "always"


class HubServer(ContractModel):
    """`[hub]` in `config/hub.toml`."""

    host: str = Field(min_length=1)
    port: int = Field(ge=1, le=65535)
    episodes_dir: str = Field(min_length=1)
    data_dir: str = Field(min_length=1)


class BridgeConfig(ContractModel):
    """`[bridge]` in `config/hub.toml`."""

    url: str = Field(min_length=1)
    token_env: str = Field(min_length=1)


class GamePaths(ContractModel):
    """`[game]` in `config/hub.toml`.

    `dir` and `stats_db` accept `"auto"` or a path. Resolution lives in
    `aigod.core.config` (h01).
    """

    dir: str = Field(min_length=1)
    stats_db: str = Field(min_length=1)


class EventsConfig(ContractModel):
    """`[events]` in `config/hub.toml`."""

    poll_interval_s: float = Field(gt=0, allow_inf_nan=False)


class SnapshotsConfig(ContractModel):
    """`[snapshots]` in `config/hub.toml`."""

    every_years: int = Field(ge=1)
    keep: int = Field(ge=0)
    pre_destructive: bool


class ObsConfig(ContractModel):
    """`[obs]` in `config/hub.toml`.

    `scenes` (`[obs.scenes]`, CONTRACTS.md section 9.1) maps a preset name
    (`main`, `map`, `credits`) to an OBS scene name. An empty map means a
    caller passes raw OBS scene names.
    """

    enabled: bool
    url: str = Field(min_length=1)
    password_env: str = Field(min_length=1)
    scenes: dict[Annotated[str, Field(min_length=1)], Annotated[str, Field(min_length=1)]] = Field(
        default_factory=dict
    )


class TtsConfig(ContractModel):
    """`[tts]` in `config/hub.toml`. `device` is `auto`, `cpu`, or `cuda`."""

    engine: str = Field(min_length=1)
    device: Literal["auto", "cpu", "cuda"] = "auto"
    live_playback: bool


class ImagesConfig(ContractModel):
    """`[images]` in `config/hub.toml`.

    `model` applies to `openai_images` only; the empty string means the backend
    default, so it parses as `None`.
    """

    backend: str = Field(min_length=1)
    model: str | None = None

    @model_validator(mode="before")
    @classmethod
    def reject_empty_strings(cls, data: Any) -> Any:
        """`model = ""` means the backend default here, not a literal empty model."""
        if isinstance(data, dict) and data.get("model") == "":
            data = {**data, "model": None}
        return super().reject_empty_strings(data)

    @field_validator("model", mode="before")
    @classmethod
    def empty_model_is_default(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        return value.strip() or None


class TimectlConfig(ContractModel):
    """`[timectl]` in `config/hub.toml` (h07; DECISIONS D-11).

    `turns` enables round-robin turn-taking over the enabled gods.
    `turn_timeout_s` is how long a god may hold the turn without acting.
    `auto_apply_every_s` rate-limits the automatic application of
    `request_time_change` when no director is enabled.
    """

    turns: bool = False
    turn_timeout_s: float = Field(default=60, gt=0, allow_inf_nan=False)
    auto_apply_every_s: float = Field(default=30, gt=0, allow_inf_nan=False)


DEFAULT_ZOOM_SCALE = 1.25


class DirectorConfig(ContractModel):
    """Optional `[director]` in `config/hub.toml`."""

    zoom_scale: float = Field(
        default=DEFAULT_ZOOM_SCALE, ge=0.5, le=3.0, allow_inf_nan=False, strict=True
    )


class ThoughtsConfig(ContractModel):
    """Optional `[thoughts]` in `config/hub.toml`."""

    overlay: bool = Field(default=True, strict=True)
    bubbles: bool = Field(default=True, strict=True)
    bubble_duration_s: float = Field(default=6.0, ge=0.5, le=60.0, allow_inf_nan=False, strict=True)
    min_interval_s: float = Field(default=8.0, ge=0.0, allow_inf_nan=False, strict=True)


class HubRunnerConfig(ContractModel):
    """Optional `[runner]` in `config/hub.toml`."""

    episode_budget_usd: float = Field(default=0.0, ge=0, allow_inf_nan=False)
    models_file: str = "models.toml"


class AudienceConfig(ContractModel):
    """Optional `[audience]` in `config/hub.toml` (a01, a02; CONTRACTS.md section 9.1)."""

    enabled: bool = False
    platforms: list[Literal["twitch", "youtube"]] = Field(default_factory=list)
    command_prefix: str = Field(default="!", min_length=1, max_length=4)
    user_cooldown_s: float = Field(default=5.0, ge=0, allow_inf_nan=False)
    banned_users: list[str] = Field(default_factory=list)
    twitch_channel: str | None = None
    youtube_video_id: str | None = None
    youtube_mode: Literal["auto", "official", "pytchat"] = "auto"
    youtube_poll_interval_s: float = Field(default=5.0, ge=5.0, allow_inf_nan=False)

    @model_validator(mode="before")
    @classmethod
    def reject_empty_strings(cls, data: Any) -> Any:
        """Normalize empty or blank channel/video ids to `None` before rejecting empty strings."""
        if isinstance(data, dict):
            updated: dict[str, Any] | None = None
            for key in ("twitch_channel", "youtube_video_id"):
                value = data.get(key)
                if isinstance(value, str) and value.strip() == "":
                    if updated is None:
                        updated = dict(data)
                    updated[key] = None
            if updated is not None:
                data = updated
        return super().reject_empty_strings(data)

    @field_validator("twitch_channel", "youtube_video_id", mode="before")
    @classmethod
    def blank_id_is_none(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        if value.strip() == "":
            return None
        return value

    @field_validator("platforms")
    @classmethod
    def no_duplicate_platforms(
        cls, value: list[Literal["twitch", "youtube"]]
    ) -> list[Literal["twitch", "youtube"]]:
        if len(set(value)) != len(value):
            raise ValueError("platforms must not contain repeats")
        return value

    @field_validator("command_prefix")
    @classmethod
    def prefix_has_no_whitespace(cls, value: str) -> str:
        if any(ch.isspace() for ch in value):
            raise ValueError("command_prefix must not contain whitespace")
        return value


class HubConfig(ContractModel):
    """`config/hub.toml`."""

    hub: HubServer
    bridge: BridgeConfig
    game: GamePaths
    events: EventsConfig
    snapshots: SnapshotsConfig
    obs: ObsConfig
    tts: TtsConfig
    images: ImagesConfig
    timectl: TimectlConfig = Field(default_factory=TimectlConfig)
    director: DirectorConfig = Field(default_factory=DirectorConfig)
    thoughts: ThoughtsConfig = Field(default_factory=ThoughtsConfig)
    runner: HubRunnerConfig | None = None
    audience: AudienceConfig = Field(default_factory=AudienceConfig)


class ManaPool(ContractModel):
    """Starting mana for a god. Absent on roles that do not spend mana."""

    start: int = Field(ge=0)
    max: int = Field(ge=0)
    regen_per_year: int = Field(ge=0)

    @model_validator(mode="after")
    def start_fits_in_max(self) -> ManaPool:
        if self.start > self.max:
            raise ValueError("start exceeds max")
        return self


class RunnerConfig(ContractModel):
    """Optional model loop for any role.

    `mode` (h17): `api` runs pay-per-token models; `cli_mcp` runs a local CLI harness
    on each wake; `mcp_external` starts no loop because an external MCP client drives
    the god.
    """

    enabled: bool
    mode: Literal["api", "cli_mcp", "mcp_external"] = "api"
    routine_model: str | None = Field(default=None, min_length=1)
    major_model: str | None = Field(default=None, min_length=1)
    budget_usd: float = Field(default=0.0, ge=0)
    think_every_s: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    max_calls_per_episode: int | None = Field(default=None, gt=0, strict=True)

    @model_validator(mode="after")
    def enabled_requires_settings(self) -> RunnerConfig:
        if self.mode == "mcp_external":
            extra = [
                name
                for name in ("routine_model", "major_model", "max_calls_per_episode")
                if getattr(self, name) is not None
            ]
            if extra:
                raise ValueError(f"mcp_external runner takes no {', '.join(extra)}")
            return self
        if self.mode == "api" and self.max_calls_per_episode is not None:
            raise ValueError("max_calls_per_episode applies only to mode cli_mcp")
        if self.enabled:
            required = (
                ("routine_model", "major_model", "think_every_s", "max_calls_per_episode")
                if self.mode == "cli_mcp"
                else ("routine_model", "major_model", "budget_usd", "think_every_s")
            )
            missing = [
                name
                for name in required
                if name not in self.model_fields_set or getattr(self, name) is None
            ]
            if missing:
                raise ValueError(f"enabled runner requires {', '.join(missing)}")
        return self


class GodConfig(ContractModel):
    """One `[[god]]` entry.

    `patron_kingdom` and `mana` are optional and default to null, including for
    `role = "god"`. Other roles omit both. `runner` is optional for every role.
    """

    id: GodId
    role: Role
    token_env: str = Field(min_length=1)
    persona: str = Field(min_length=1)
    patron_kingdom: PatronKingdom = None
    patron_religion: Literal["auto", "none"] | Annotated[int, Field(strict=True)] | None = Field(
        default_factory=lambda data: "auto" if data.get("role") == Role.god else None
    )
    mana: ManaPool | None = None
    runner: RunnerConfig | None = None

    @model_validator(mode="after")
    def patron_and_mana_only_for_gods(self) -> GodConfig:
        if self.role != Role.god and self.patron_religion is not None:
            raise ValueError("patron_religion applies only to role god")
        if self.role != Role.god and (self.patron_kingdom is not None or self.mana is not None):
            raise ValueError("patron_kingdom and mana apply only to role god")
        return self


class GodsFile(ContractModel):
    """`config/gods.toml`. The example file is `config/gods.example.toml`."""

    god: list[GodConfig] = Field(min_length=1)

    @model_validator(mode="after")
    def ids_are_unique(self) -> GodsFile:
        seen: set[str] = set()
        for entry in self.god:
            if entry.id in seen:
                raise ValueError(f"duplicate god id: {entry.id}")
            seen.add(entry.id)
        return self


class TierCosts(ContractModel):
    """Mana cost of each tier."""

    free: int = Field(ge=0)
    minor: int = Field(ge=0)
    moderate: int = Field(ge=0)
    major: int = Field(ge=0)
    cataclysm: int = Field(ge=0)


class BalanceModifiers(ContractModel):
    """Extra mana math applied on top of the tier cost."""

    radius_cost_per_unit: int = Field(ge=0)
    pulses_cost_per_10: int = Field(ge=0)
    patron_discount: float = Field(ge=0, le=1)
    rival_patron_multiplier: float = Field(ge=0)


class Cooldowns(ContractModel):
    """Real seconds a god must wait before using a tier again.

    Every tier is optional and defaults to 0, so balance.toml may set any tier.
    """

    free: int = Field(default=0, ge=0)
    minor: int = Field(default=0, ge=0)
    moderate: int = Field(default=0, ge=0)
    major: int = Field(default=0, ge=0)
    cataclysm: int = Field(default=0, ge=0)


class DestructivePowers(ContractModel):
    """Power id globs that force a pre-action snapshot."""

    powers: list[str]


class BalanceConfig(ContractModel):
    """`config/balance.toml`."""

    class Religion(ContractModel):
        """Optional `[religion]` table."""

        enabled: bool = False
        followers_per_mana: int = Field(default=50, gt=0)
        mana_per_city: int = Field(default=1, ge=0)
        mana_per_temple: int = Field(default=2, ge=0)
        max_bonus_per_year: int = Field(default=15, ge=0)
        adopt_cooldown_years: int = Field(default=10, ge=0)
        adopt_price: int = Field(default=20, ge=0)

    tiers: TierCosts
    power_tiers: dict[str, TierName]
    tool_tiers: dict[str, TierName]
    modifiers: BalanceModifiers
    cooldowns_s: Cooldowns
    destructive: DestructivePowers
    audience: ManaPool | None = None
    religion: Religion | None = None


DEFAULT_IMPORTANCE = 30

StrictScore = Annotated[int, Field(strict=True, ge=0, le=100)]

# The power categories of CONTRACTS.md section 3.3, and the keys `[attribution]`
# uses. A `[power_categories]` value must be one of these.
ATTRIBUTION_CATEGORIES: frozenset[str] = frozenset(
    {"disaster", "spawn_monster", "diplomacy", "blessing", "curse"}
)


class ImportanceConfig(ContractModel):
    """`config/importance.toml`.

    Scores are strict ints from 0 to 100. A type missing from the file scores
    `DEFAULT_IMPORTANCE`. `power_categories` maps a power id glob to an
    attribution category (CONTRACTS.md section 3.3). First match wins.
    """

    importance: dict[str, StrictScore]
    attribution: dict[str, list[str]]
    power_categories: dict[str, str] = Field(default_factory=dict)

    @field_validator("importance")
    @classmethod
    def scores_are_in_range(cls, value: dict[str, int]) -> dict[str, int]:
        for key, score in value.items():
            if key == "":
                raise ValueError("importance type must not be empty")
            if not isinstance(score, int) or isinstance(score, bool) or not 0 <= score <= 100:
                raise ValueError(f"{key} importance must be an int from 0 to 100")
        return value

    @field_validator("attribution")
    @classmethod
    def patterns_are_non_empty(cls, value: dict[str, list[str]]) -> dict[str, list[str]]:
        for key, patterns in value.items():
            if key == "" or any(pattern == "" for pattern in patterns):
                raise ValueError("attribution keys and patterns must not be empty")
        return value

    @field_validator("power_categories")
    @classmethod
    def power_categories_are_named(cls, value: dict[str, str]) -> dict[str, str]:
        for key, category in value.items():
            if key == "" or category == "":
                raise ValueError("power category globs and names must not be empty")
            if category not in ATTRIBUTION_CATEGORIES:
                raise ValueError(f"{key} category must be one of {sorted(ATTRIBUTION_CATEGORIES)}")
        return value


class GenerateWorld(ContractModel):
    """Scenario world built from a template."""

    mode: Literal["generate"]
    template: str = Field(min_length=1)
    size: str = Field(min_length=1)
    seed: int


class LoadWorld(ContractModel):
    """Scenario world loaded from a save name."""

    mode: Literal["load"]
    save: str = Field(min_length=1)


WorldSetup = Annotated[GenerateWorld | LoadWorld, Field(discriminator="mode")]


class Objective(ContractModel):
    """One scored goal. `god` is a god id or `*` for each god."""

    id: str = Field(min_length=1)
    god: str = Field(min_length=1)
    predicate: Predicate
    check: ObjectiveCheck
    points: int

    @field_validator("god")
    @classmethod
    def god_id_or_star(cls, value: str) -> str:
        if value == "*":
            return value
        return check_god_id(value)


class ScenarioConfig(ContractModel):
    """`config/scenarios/<id>.toml`."""

    id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    world: WorldSetup
    speed: str = Field(min_length=1)
    max_years: int = Field(ge=1)
    gods: list[GodId] = Field(min_length=1)
    director: GodId | None = None
    objectives: list[Objective] = Field(default_factory=list)
