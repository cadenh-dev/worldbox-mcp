# Makefile — repository-wide checks. Run from the repository root with GNU make.

SHELL := bash
DOTNET_ROOT := $(HOME)/.dotnet
export DOTNET_ROOT
export PATH := $(DOTNET_ROOT):$(PATH)

HUB := hub
BRIDGE := mods/AiGodBridge

.PHONY: check check-py check-cs schemas

check: check-py check-cs

check-py:
	cd $(HUB) && uv sync && uv run ruff check . && uv run ruff format --check . && uv run pytest -q

check-cs:
	dotnet build $(BRIDGE) -c Release -p:DeployToWorldBox=false
	dotnet test $(BRIDGE)/tests/AiGodBridge.Tests -c Release

schemas:
	cd $(HUB) && uv run python -m aigod.contracts.export_schemas
