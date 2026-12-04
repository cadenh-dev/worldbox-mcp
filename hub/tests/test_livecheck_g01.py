from pathlib import Path

from aigod.contracts.errors import HubError


async def test_load_retries_events_and_ping(bridge, fake_world, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1]))
    from livecheck.checks import g01_chronicle as check

    failed = []

    class StallingBridge:
        async def call(self, command, args):
            load_poll = args.get("types") == [check.LOAD] or command == "aigod_ping"
            if load_poll and command not in failed:
                failed.append(command)
                raise HubError("BRIDGE_UNAVAILABLE", "World is loading")
            return await bridge.call(command, args)

    def ask(prompt):
        if prompt.startswith("Load one save"):
            fake_world.add_event(check.LOAD)
            fake_world.world_loaded = True
        return True

    passed, detail = await check._load(StallingBridge(), ask)
    assert passed, detail
    assert failed == [check.COMMAND, "aigod_ping"]
