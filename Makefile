# Makefile — repository-wide checks. Run from the repository root with GNU make.

SHELL := bash

# User-local SDK only. A system-wide dotnet (for example /usr/share/dotnet) stays in use
# when $(HOME)/.dotnet has no dotnet binary.
DOTNET_USER := $(HOME)/.dotnet
ifneq ($(shell test -x "$(DOTNET_USER)/dotnet" -o -x "$(DOTNET_USER)/dotnet.exe" && printf yes),)
DOTNET_ROOT := $(DOTNET_USER)
export DOTNET_ROOT
export PATH := $(DOTNET_ROOT):$(PATH)
endif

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
	dotnet build mods/UnlockEverything -c Release -p:DeployToWorldBox=true

schemas:
	cd $(HUB) && uv run python -m aigod.contracts.export_schemas
