"""Compose the in-process runner after the shared hub services."""

from __future__ import annotations

import logging
from decimal import Decimal
from functools import partial
from importlib import import_module
from math import isfinite
from pathlib import Path
from typing import Any

from aigod.contracts.config import HubConfig, RunnerConfig
from aigod.core.container import ServiceContainer
from aigod.gods.registry import GodRegistry
from aigod.runner.budget import AccountingError, Budget
from aigod.runner.llm import (
    AnthropicClient,
    LlmRequestError,
    ModelConfig,
    OpenAICompatClient,
    api_key,
    load_model_tables,
)
from aigod.runner.loop import MAX_OUTPUT_TOKENS, GodLoop, publish_stop

logger = logging.getLogger(__name__)
PRIORITY = 60


def provide(container: ServiceContainer, config: HubConfig) -> None:
    registry: GodRegistry = container.get("god_registry")
    runners = {
        identity.god_id: identity.config.runner
        for identity in registry.identities()
        if identity.config.runner is not None
        and identity.config.runner.enabled
        and registry.is_enabled(identity.god_id)
    }
    if not runners:
        return
    if config.runner is None or config.runner.episode_budget_usd <= 0:
        logger.error("Runner disabled: set a positive [runner] episode_budget_usd")
        return

    for god_id, runner in runners.items():
        if not isfinite(runner.budget_usd) or runner.budget_usd <= 0:
            logger.error("Runner disabled: %s needs a finite, positive budget_usd", god_id)
            return
        if any("CHOOSE_MODEL" in model for model in (runner.routine_model, runner.major_model)):
            logger.error("Runner disabled: replace the CHOOSE_MODEL placeholder for %s", god_id)
            return

    if container.config_dir is None:
        logger.error("Runner disabled: no config directory for models_file")
        return

    try:
        models_path = Path(config.runner.models_file)
        if models_path.is_absolute():
            raise ValueError("models_file must be relative")
        table = load_model_tables(container.config_dir / models_path)
    except (OSError, ValueError):
        logger.error("Runner disabled: models_file must be a readable model table")
        return

    enabled = {}
    prices = {}
    episode_cap = Decimal(str(config.runner.episode_budget_usd))
    for god_id, runner in runners.items():
        try:
            models = _check_models(runner, table)
            _check_startup_budget(runner, models, episode_cap)
        except InsufficientStartupBudget as exc:
            logger.error("Runner %s disabled: %s", god_id, exc)
            container.add_task(partial(publish_stop, container, god_id, "config", str(exc)))
            continue
        except (ValueError, LlmRequestError) as exc:
            logger.error("Runner %s disabled: %s", god_id, exc)
            continue
        enabled[god_id] = runner
        prices.update(models)
    if not enabled:
        return

    episode = container.get("episode")
    try:
        budget = Budget(
            config.runner.episode_budget_usd,
            {god_id: runner.budget_usd for god_id, runner in enabled.items()},
            prices,
            episode.path / "runner_usage.jsonl",
        )
    except (OSError, AccountingError):
        logger.error("Runner disabled: could not read saved episode usage")
        return
    clients = {model: _client(model.partition(":")[2], price) for model, price in prices.items()}
    for client in clients.values():
        container.add_shutdown_hook(client.aclose)
    for god_id, runner in enabled.items():
        container.add_task(GodLoop(container, god_id, runner, clients, budget).run)


def _check_models(runner: RunnerConfig, table: dict[str, Any]) -> dict[str, ModelConfig]:
    models = {}
    for model in dict.fromkeys((runner.routine_model, runner.major_model)):
        provider, _, name = model.partition(":")
        if not provider or not name:
            raise ValueError("model IDs must use provider:model")
        if model not in table:
            raise ValueError(f"models_file has no table for {model}")
        try:
            price = ModelConfig.model_validate(table[model])
        except ValueError:
            raise ValueError(f"models_file has an invalid table for {model}") from None
        api_key(price.api_key_env)
        try:
            import_module(price.adapter)
        except ImportError:
            raise ValueError(f"install the llm extra to use the {price.adapter} adapter") from None
        models[model] = price
    return models


class InsufficientStartupBudget(Exception):
    """A configured budget cannot cover one worst-case turn."""


def _check_startup_budget(
    runner: RunnerConfig, models: dict[str, ModelConfig], episode_cap: Decimal
) -> None:
    god_cap = Decimal(str(runner.budget_usd))
    for model, price in models.items():
        turn_cost = price.cost(price.max_input_tokens, MAX_OUTPUT_TOKENS)
        if turn_cost > god_cap:
            raise InsufficientStartupBudget(
                f"budget_usd cannot cover one worst-case turn for {model}"
            )
        if turn_cost > episode_cap:
            raise InsufficientStartupBudget(
                f"episode_budget_usd cannot cover one worst-case turn for {model}"
            )


def _client(model: str, config: ModelConfig) -> AnthropicClient | OpenAICompatClient:
    if config.adapter == "anthropic":
        return AnthropicClient(config.api_key_env, model, base_url=config.base_url, price=config)
    return OpenAICompatClient(
        config.base_url,
        config.api_key_env,
        model,
        price=config,
        output_token_parameter=config.output_token_parameter,
        disable_thinking=config.disable_thinking,
    )
