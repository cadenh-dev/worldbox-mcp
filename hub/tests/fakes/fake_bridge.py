"""ASGI fake of the upstream WorldBoxBridge HTTP API.

Three endpoints, same envelopes and HTTP codes as `docs/upstream/worldbox-mcp/protocol.md`:

- `GET /health`
- `POST /cmd` `{"name": ..., "args": {...}}`
- `GET /capabilities`

Handler discovery is generic. Every module in a handler package (default
`fakes.handlers`) may define:

- `HANDLERS: dict[str, Callable[[FakeWorld, dict], dict]]` (required)
- `SCHEMAS: dict[str, dict]` (optional JSON schema per command name)
- `COMMANDS: dict[str, dict]` (optional metadata: `category`, `description`,
  `requires_main_thread`; `category` defaults to `"read"`, the description to the
  handler docstring, `requires_main_thread` to `False`)

Later work packages drop a module into `hub/tests/fakes/handlers/` and the fake
bridge picks it up without edits here. Two modules that register the same
command name raise `DuplicateCommandError` while the app is built.

Tests call the app through `httpx.ASGITransport`, so no socket is opened. This
module deliberately does not import anything from `aigod.core` or
`aigod.bridge`: `FakeBridgeClient` in `fakes/client.py` maps bridge errors to
`aigod.contracts.errors.HubError` on its own.
"""

from __future__ import annotations

import hashlib
import hmac
import importlib
import importlib.util
import json
import pkgutil
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from fakes.fake_world import FakeWorld

DEFAULT_TOKEN = "test-token"
HANDLERS_PACKAGE = "fakes.handlers"

MOD_VERSION = "0.6.0"
WORLDBOX_VERSION = "0.51.2"
UNITY_VERSION = "2022.3.60f1"

# protocol.md "Error codes".
STATUS_BY_CODE: dict[str, int] = {
    "UNKNOWN_COMMAND": 404,
    "BAD_ARGS": 400,
    "UNKNOWN_ASSET": 400,
    "OUT_OF_BOUNDS": 400,
    "GAME_REJECTED": 422,
    "GAME_CRASH": 500,
    "MAIN_THREAD_TIMEOUT": 504,
    "UNAUTHORIZED": 401,
    "DISABLED": 503,
    "BUSY": 503,
    "PERMISSION_DENIED": 403,
    "FACTION_SCOPE_VIOLATION": 403,
    "TURN_NOT_YOURS": 409,
}

Handler = Callable[[FakeWorld, dict[str, Any]], dict[str, Any]]


class FakeBridgeError(Exception):
    """A handler rejected the call. `code` is an upstream error code."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        did_you_mean: list[str] | None = None,
        exception: dict[str, Any] | None = None,
    ) -> None:
        if not isinstance(message, str) or message == "":
            raise ValueError("message must be a non-empty string")
        self.code = code
        self.message = message
        self.did_you_mean = list(did_you_mean) if did_you_mean else None
        self.exception = exception
        super().__init__(code, message)


class DuplicateCommandError(ValueError):
    """Two handler modules register the same command name."""


@dataclass
class HandlerSet:
    """Everything the app needs from one handler package."""

    handlers: dict[str, Handler] = field(default_factory=dict)
    schemas: dict[str, dict[str, Any]] = field(default_factory=dict)
    commands: dict[str, dict[str, Any]] = field(default_factory=dict)
    modules: list[str] = field(default_factory=list)

    def command_metadata(self, name: str) -> dict[str, Any]:
        """Capabilities entry for one command."""
        meta = self.commands.get(name, {})
        handler = self.handlers[name]
        description = meta.get("description") or (handler.__doc__ or "").strip()
        return {
            "name": name,
            "category": meta.get("category", "read"),
            "description": description or name,
            "requires_main_thread": bool(meta.get("requires_main_thread", False)),
            "schema": self.schemas.get(
                name, {"type": "object", "properties": {}, "additionalProperties": True}
            ),
        }


def _module_names(package: str | Path) -> list[Path | str]:
    """Module paths (or names) to import, skip private and package modules."""
    if isinstance(package, Path):
        if package.is_dir():
            return sorted(
                path
                for path in package.glob("*.py")
                if path.name != "__init__.py" and not path.name.startswith("_")
            )
        return [package]
    found = importlib.import_module(package)
    names = [
        f"{package}.{module.name}"
        for module in pkgutil.iter_modules(found.__path__)
        if not module.name.startswith("_")
    ]
    return sorted(names)


def _import_path(path: Path) -> Any:
    """Import a handler file by path under a private module name."""
    stem = path.stem
    name = f"aigod_fake_handlers_{stem}"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load handler module {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def discover_handlers(package: str | Path = HANDLERS_PACKAGE) -> HandlerSet:
    """Import a handler package or folder and merge its `HANDLERS`/`SCHEMAS`.

    `package` is a dotted module name or a `Path` to a module or folder. A
    folder import also accepts single file paths. An empty package is allowed,
    and a module without `HANDLERS` is skipped, so a package may hold helpers.
    It must define `HANDLERS` to contribute commands.

    Registration mistakes raise `DuplicateCommandError` while the app is built,
    never later: a command name registered by two modules, or a `SCHEMAS` /
    `COMMANDS` entry that no handler answers.
    """
    merged = HandlerSet()
    handlers_from: dict[str, str] = {}
    for entry in _module_names(package):
        if isinstance(entry, Path):
            module = _import_path(entry)
            label = str(entry)
        else:
            module = importlib.import_module(entry)
            label = entry
        handlers = getattr(module, "HANDLERS", None)
        schemas = getattr(module, "SCHEMAS", None)
        commands = getattr(module, "COMMANDS", None)
        if handlers is None and schemas is None and commands is None:
            continue
        handlers = handlers or {}
        schemas = schemas or {}
        commands = commands or {}
        if not isinstance(handlers, dict):
            raise TypeError(f"{label}: HANDLERS must be a dict")
        if not isinstance(schemas, dict) or not isinstance(commands, dict):
            raise TypeError(f"{label}: SCHEMAS and COMMANDS must be dicts")
        for name, handler in handlers.items():
            if name in merged.handlers:
                raise DuplicateCommandError(
                    f"command {name!r} is registered by {handlers_from[name]} and {label}"
                )
            if not callable(handler):
                raise TypeError(f"{label}: handler for {name!r} is not callable")
            merged.handlers[name] = handler
            handlers_from[name] = label
        merged.schemas.update(schemas)
        merged.commands.update(commands)
        merged.modules.append(label)
    orphans = sorted(
        {name for name in [*merged.schemas, *merged.commands] if name not in merged.handlers}
    )
    if orphans:
        raise DuplicateCommandError(f"no handler registers {', '.join(orphans)}")
    return merged


def suggest(value: str, candidates: list[str], n: int = 5) -> list[str]:
    """Closest `n` candidates by Levenshtein distance, ties alphabetical."""
    scored = sorted((levenshtein(value, candidate), candidate) for candidate in candidates)
    return [candidate for _, candidate in scored[:n]]


def levenshtein(left: str, right: str) -> int:
    """Edit distance between two strings."""
    if left == right:
        return 0
    if not left:
        return len(right)
    if not right:
        return len(left)
    previous = list(range(len(right) + 1))
    for i, left_char in enumerate(left, start=1):
        current = [i]
        for j, right_char in enumerate(right, start=1):
            current.append(
                min(
                    previous[j] + 1,
                    current[j - 1] + 1,
                    previous[j - 1] + (left_char != right_char),
                )
            )
        previous = current
    return previous[-1]


def require_asset(asset_id: object, known: list[str], kind: str, *, field_name: str) -> str:
    """Return `asset_id` when it is a known asset id, else `UNKNOWN_ASSET`."""
    if not isinstance(asset_id, str) or asset_id == "":
        raise FakeBridgeError("BAD_ARGS", f"{field_name} must be a non-empty string")
    if asset_id not in known:
        raise FakeBridgeError(
            "UNKNOWN_ASSET",
            f"unknown {kind} '{asset_id}'",
            did_you_mean=suggest(asset_id, known),
        )
    return asset_id


def require_world(world: FakeWorld) -> None:
    """Raise the upstream rejection for a command that needs a playable world."""
    if not world.world_loaded or world.loading:
        raise FakeBridgeError("GAME_REJECTED", "no world loaded")


def _error_body(
    code: str,
    message: str,
    *,
    command: str | None = None,
    args: dict[str, Any] | None = None,
    did_you_mean: list[str] | None = None,
    exception: dict[str, Any] | None = None,
) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    if command is not None:
        error["command"] = command
    if args is not None:
        error["args"] = args
    if did_you_mean:
        error["did_you_mean"] = did_you_mean
    if exception:
        error["exception"] = exception
    return {"ok": False, "error": error}


def _error_response(
    code: str,
    message: str,
    *,
    command: str | None = None,
    args: dict[str, Any] | None = None,
    did_you_mean: list[str] | None = None,
    exception: dict[str, Any] | None = None,
) -> JSONResponse:
    return JSONResponse(
        _error_body(
            code,
            message,
            command=command,
            args=args,
            did_you_mean=did_you_mean,
            exception=exception,
        ),
        status_code=STATUS_BY_CODE.get(code, 400),
    )


def _presented_tokens(request: Request) -> list[str]:
    """Candidate credentials, bearer first, then the legacy header."""
    candidates: list[str] = []
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        candidates.append(header[len("bearer ") :].strip())
    legacy = request.headers.get("x-wb-token")
    if legacy:
        candidates.append(legacy.strip())
    return candidates


def _authorized(request: Request, token: str) -> bool:
    presented = _presented_tokens(request)
    if not presented:
        return False
    return any(hmac.compare_digest(candidate, token) for candidate in presented)


def make_app(
    world: FakeWorld,
    token: str = DEFAULT_TOKEN,
    package: str | Path = HANDLERS_PACKAGE,
) -> Starlette:
    """Build the fake bridge for one world. Handlers come from `package`."""
    registry = discover_handlers(package)

    async def health(request: Request) -> JSONResponse:
        if not _authorized(request, token):
            return _error_response("UNAUTHORIZED", "missing or wrong token")
        digest = hashlib.sha256(MOD_VERSION.encode("utf-8")).hexdigest()
        return JSONResponse(
            {
                "ok": True,
                "mod_version": MOD_VERSION,
                "worldbox_version": WORLDBOX_VERSION,
                "unity_version": UNITY_VERSION,
                "assembly_csharp_sha256": digest,
                "tick": world.tick,
                "enabled": True,
                "multi_agent": False,
                "scenario": "sandbox",
                "agent_count": 1,
            }
        )

    async def capabilities(request: Request) -> JSONResponse:
        if not _authorized(request, token):
            return _error_response("UNAUTHORIZED", "missing or wrong token")
        commands = [registry.command_metadata(name) for name in sorted(registry.handlers)]
        return JSONResponse(
            {
                "mod_version": MOD_VERSION,
                "worldbox_version": WORLDBOX_VERSION,
                "unity_version": UNITY_VERSION,
                "assembly_csharp_sha256": hashlib.sha256(MOD_VERSION.encode("utf-8")).hexdigest(),
                "commands": commands,
            }
        )

    async def cmd(request: Request) -> JSONResponse:
        if not _authorized(request, token):
            return _error_response("UNAUTHORIZED", "missing or wrong token")
        try:
            body = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError):
            return _error_response("BAD_ARGS", "body must be JSON")
        if not isinstance(body, dict):
            return _error_response("BAD_ARGS", "body must be a JSON object")
        name = body.get("name")
        if not isinstance(name, str) or name == "":
            return _error_response("BAD_ARGS", "name must be a non-empty string")
        args = body.get("args", {})
        if args is None:
            args = {}
        if not isinstance(args, dict):
            return _error_response("BAD_ARGS", "args must be a JSON object", command=name)
        handler = registry.handlers.get(name)
        if handler is None:
            return _error_response(
                "UNKNOWN_COMMAND",
                f"unknown command '{name}'",
                command=name,
                args=args,
            )
        try:
            result = handler(world, args)
        except FakeBridgeError as error:
            return _error_response(
                error.code,
                error.message,
                command=name,
                args=args,
                did_you_mean=error.did_you_mean,
                exception=error.exception,
            )
        except Exception as error:  # noqa: BLE001 - mirrors upstream GAME_CRASH
            # Argument validation raises FakeBridgeError above, so anything else
            # here is a handler bug and must look like one, not like a 400.
            return _error_response(
                "GAME_CRASH",
                f"{type(error).__name__}: {error}",
                command=name,
                args=args,
                exception={
                    "type": type(error).__name__,
                    "message": str(error),
                    "stack_top": name,
                },
            )
        if not isinstance(result, dict):
            return _error_response(
                "GAME_CRASH",
                f"command '{name}' returned {type(result).__name__}, expected an object",
                command=name,
                args=args,
            )
        return JSONResponse({"ok": True, "result": result, "tick": world.tick})

    return Starlette(
        routes=[
            Route("/health", health, methods=["GET"]),
            Route("/cmd", cmd, methods=["POST"]),
            Route("/capabilities", capabilities, methods=["GET"]),
        ]
    )
