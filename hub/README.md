# aigod — Pantheon Hub

Python project for the AI God hub. One process serves the MCP server, the overlay
websocket and the dashboard.

## Setup

```bash
cd hub
uv sync              # core + dev group only
uv sync --extra tts  # only for a work package that needs an extra
```

Extras: `tts`, `stt`, `obs`, `images`, `llm`, `video`, `audience`. Tests pass without any
extra installed.

## Commands

```bash
uv run aigod --version
uv run aigod --help
uv run ruff check . && uv run ruff format --check .
uv run pytest -q
```

`make check` from the repository root runs the Python and the C# checks.

## Layout

| Path | Contents |
|---|---|
| `src/aigod/<package>/` | one package per area, see `docs/plan/ARCHITECTURE.md` §3 |
| `tests/` | pytest; `tests/fakes/` holds the fake game bridge |
| `livecheck/checks/` | scripts that test against the real game (run by a human) |

New CLI subcommands: drop a module into `src/aigod/core/commands/` that defines
`register(subparsers)`. The CLI finds it; `cli.py` is not edited.

New MCP tools: drop a module into `src/aigod/tools/` that defines `register(registry)`.
