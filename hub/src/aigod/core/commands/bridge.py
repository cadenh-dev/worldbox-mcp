"""`aigod bridge ping`."""

from __future__ import annotations

import argparse
import asyncio
import json

from aigod.contracts.errors import HubError
from aigod.core.commands._support import add_config_argument, fail, load_config


def _bridge_help(args: argparse.Namespace) -> int:
    args.bridge_parser.print_help()
    return 0


def _ping(args: argparse.Namespace) -> int:
    from aigod.bridge.client import HubBridgeClient

    try:
        config = load_config(args)
    except HubError as exc:
        return fail(exc)
    try:
        payload = asyncio.run(_call(HubBridgeClient(config)))
    except HubError as exc:
        return fail(exc)
    print(json.dumps(payload, indent=2))
    return 0


async def _call(client) -> dict:
    try:
        health = await client.health()
        ping = await client.call("aigod_ping", {})
    finally:
        await client.aclose()
    return {"health": health, "aigod_ping": ping}


def register(subparsers: argparse._SubParsersAction) -> None:
    """Register `bridge ping`."""
    parser = subparsers.add_parser("bridge", help="call the game bridge")
    parser.set_defaults(handler=_bridge_help, bridge_parser=parser)
    commands = parser.add_subparsers(dest="bridge_command")
    ping = commands.add_parser("ping", help="call health and aigod_ping")
    add_config_argument(ping)
    ping.set_defaults(handler=_ping)
