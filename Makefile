# Makefile — repository-wide checks. Run from the repository root with GNU make.

SHELL := bash
DOTNET_ROOT := $(HOME)/.dotnet
export DOTNET_ROOT
export PATH := $(DOTNET_ROOT):$(PATH)

HUB := hub
BRIDGE := mods/AiGodBridge

.PHONY: check check-py check-cs check-canary deploy schemas

check: check-py check-cs

check-py:
	cd $(HUB) && uv sync --locked && uv run --locked ruff check . && uv run --locked ruff format --check . && uv run --locked pytest -q

check-cs: check-canary
	dotnet build $(BRIDGE) -c Release -p:DeployToWorldBox=false
	dotnet test $(BRIDGE)/tests/AiGodBridge.Tests -c Release

check-canary:
	dotnet build $(BRIDGE) -c Release -p:DefineConstants=AIGOD_CANARY -p:DeployToWorldBox=false

deploy:
	dotnet build $(BRIDGE) -c Release -p:DeployToWorldBox=true

schemas:
	cd $(HUB) && uv run python -m aigod.contracts.export_schemas
