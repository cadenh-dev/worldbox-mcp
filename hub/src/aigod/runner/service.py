"""Compose the in-process runner after the shared hub services."""

from __future__ import annotations

import logging
from decimal import InvalidOperation
from math import isfinite
from pathlib import Path

from aigod.contracts.config import HubConfig
from aigod.core.container import ServiceContainer
from aigod.gods.registry import GodRegistry
from aigod.runner.budget import Budget
from aigod.runner.llm import AnthropicClient, ModelConfig, Models, OpenAICompatClient
from aigod.runner.loop import GodLoop

logger = logging.getLogger(__name__)
PRIORITY = 60


def provide(container: ServiceContainer, config: HubConfig) -> None:
    registry: GodRegistry = container.get("god_registry")
    runners = {
        identity.god_id: identity.config.runner
        for identity in registry.identities()
        if identity.config.runner is not None and identity.config.runner.enabled
    }
    if not runners:
        return
    if config.runner is None or config.runner.episode_budget_usd <= 0:
        logger.error("Runner disabled: set a positive [runner] episode_budget_usd")
        return

    models = set()
    for god_id, runner in runners.items():
        if not isfinite(runner.budget_usd) or runner.budget_usd <= 0:
            logger.error("Runner disabled: %s needs a finite, positive budget_usd", god_id)
            return
        for model in (runner.routine_model, runner.major_model):
            if "CHOOSE_MODEL" in model:
                logger.error("Runner disabled: replace the CHOOSE_MODEL placeholder for %s", god_id)
                return
            models.add(model)

    enabled = {god_id: runner for god_id, runner in runners.items() if registry.is_enabled(god_id)}
    if not enabled:
        return
    if container.config_dir is None:
        logger.error("Runner disabled: no config directory for models_file")
        return

    parsed = {}
    for model in models:
        provider, separator, name = model.partition(":")
        if not provider or not separator or not name:
            logger.error("Runner disabled: model IDs must use provider:model")
            return
        parsed[model] = name

    try:
        models_path = Path(config.runner.models_file)
        if models_path.is_absolute():
            raise ValueError("models_file must be relative")
        table = Models.load(container.config_dir / models_path).models
        prices = {model: table[model] for model in models}
    except (OSError, ValueError, KeyError):
        logger.error(
            "Runner disabled: models_file must contain valid entries for all runner models"
        )
        return

    episode = container.get("episode")
    try:
        budget = Budget(
            config.runner.episode_budget_usd,
            {god_id: runner.budget_usd for god_id, runner in enabled.items()},
            prices,
            episode.path / "runner_usage.jsonl",
        )
    except (OSError, ValueError, KeyError, TypeError, InvalidOperation):
        logger.error("Runner disabled: could not read saved episode usage")
        return
    clients = {model: _client(parsed[model], prices[model]) for model in models}
    for client in clients.values():
        container.add_shutdown_hook(client.aclose)
    for god_id, runner in enabled.items():
        container.add_task(GodLoop(container, god_id, runner, clients, budget).run)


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
