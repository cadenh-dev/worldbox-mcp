"""The hub restores patron religion bookkeeping from the episode folder."""

import asyncio
import json
import os

import pytest
from fakes.handlers import aigod_religions
from test_patron_religion import God, Hub
from test_patron_religion import make_hub as make_hub

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.app import build_app
from aigod.core.episode import Episode


def episode_path(hub):
    return hub.app.container.get("episode").path


def restart(hub):
    app = build_app(
        hub.app.config,
        episode=Episode.open(episode_path(hub)),
        config_dir=hub.app.container.config_dir,
    )
    return Hub(app, hub.bridge)


async def test_adoption_and_bonus_survive_hub_restart(make_hub, monkeypatch):
    settings = (*aigod_religions.RELIGIONS, dict(aigod_religions.RELIGIONS[1], religion_id=7))
    monkeypatch.setattr(aigod_religions, "RELIGIONS", settings)
    hub = make_hub(God(), God("nix", "none"))
    await hub.tick(10)
    await hub.call("adopt_religion", {"religion_id": 7})
    assert hub.amounts("reserve") == [20]
    await hub.tick(11)
    assert (await hub.call("religion_status", {}))["last_bonus"] == 3
    changes = hub.changes()

    reopened = restart(hub)
    status = await reopened.call("religion_status", {})
    assert (status["mode"], status["next_adopt_year"]) == ("fixed", 20)
    assert (status["last_bonus"], status["last_bonus_year"]) == (3, 11)

    reopened.bridge.world.year = 12
    balance = await reopened.ledger.balance("ignis")
    with pytest.raises(HubError) as error:
        await reopened.call("adopt_religion", {"religion_id": 3})
    assert error.value.code is HubErrorCode.RATE_LIMITED
    assert await reopened.ledger.balance("ignis") == balance
    assert reopened.amounts("reserve") == [20]

    assert await reopened.tick(12) == 0
    assert (await reopened.call("religion_status", {}))["religion"]["id"] == 7
    assert reopened.changes() == changes


async def test_rewind_persists_pruned_adoption_cooldown(make_hub):
    hub = make_hub()
    await hub.tick(10)
    await hub.call("adopt_religion", {"religion_id": 9})
    assert await hub.tick(8) == 0

    reopened = restart(hub)
    status = await reopened.call("religion_status", {})
    assert (status["mode"], status["next_adopt_year"]) == ("fixed", None)


async def test_shutdown_during_publish_saves_the_published_religion(make_hub, monkeypatch):
    hub = make_hub()
    hub.bridge.convert(1, 3)
    bus = hub.app.container.get("event_bus")
    publish = bus.publish
    written = asyncio.Event()
    release = asyncio.Event()

    async def pause_after_write(event):
        await publish(event)
        if event.type == "religion_adopted":
            written.set()
            await release.wait()

    monkeypatch.setattr(bus, "publish", pause_after_write)
    tick = asyncio.create_task(hub.tick(10))
    try:
        await asyncio.wait_for(written.wait(), timeout=2)
        tick.cancel()
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await tick

    changes = hub.changes()
    assert len(changes) == 1
    reopened = restart(hub)
    assert await reopened.tick(10) == 0
    assert reopened.changes() == changes


@pytest.mark.parametrize(
    "contents",
    [
        "an incomplete JSON document",
        '{"version": 1, "gods": {"ignis": {"last_bonus": "3"}}}',
    ],
)
async def test_corrupt_religion_state_is_quarantined(make_hub, caplog, contents):
    hub = make_hub()
    path = episode_path(hub) / "religion.json"
    path.write_text(contents, encoding="utf-8")
    reopened = restart(hub)
    assert not path.exists()
    assert path.with_suffix(".json.corrupt").read_text(encoding="utf-8") == contents
    warnings = [
        r for r in caplog.records if r.levelname == "WARNING" and "religion.json" in r.message
    ]
    assert len(warnings) == 1
    status = await reopened.call("religion_status", {})
    assert (status["mode"], status["next_adopt_year"], status["last_bonus"]) == ("auto", None, 0)


async def test_save_failure_keeps_paid_adoption_and_recovers_on_next_change(
    make_hub, monkeypatch, caplog
):
    hub = make_hub()
    await hub.tick(10)
    path = episode_path(hub) / "religion.json"
    replace = os.replace

    def deny_write(src, dst):
        if dst == path:
            raise OSError("disk unavailable")
        return replace(src, dst)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", deny_write)
        status = await hub.call("adopt_religion", {"religion_id": 9})
        assert (status["mode"], status["next_adopt_year"]) == ("fixed", 20)
        assert await hub.ledger.balance("ignis") == 80
        assert hub.amounts("refund") == []
        assert await hub.tick(11) == 1
        assert hub.amounts("religion") == [3]

    assert any(r.levelname == "WARNING" and "religion.json" in r.message for r in caplog.records)
    assert await hub.tick(12) == 1
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "version": 1,
        "gods": {
            "ignis": {
                "override": 9,
                "adopted_year": 10,
                "published": {"religion_id": 9},
                "last_bonus": 3,
                "last_bonus_year": 12,
            }
        },
    }


def test_unreadable_religion_state_is_raised_not_quarantined(tmp_path, monkeypatch):
    from aigod.religion import store

    path = tmp_path / "religion.json"
    path.write_text('{"version": 1, "gods": {}}', encoding="utf-8")
    real_read_text = type(path).read_text

    def locked(self, *args, **kwargs):
        if self.name == "religion.json":
            raise PermissionError("held by a scanner")
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(type(path), "read_text", locked)
    with pytest.raises(PermissionError):
        store.load(tmp_path)
    assert path.exists()
    assert not path.with_suffix(".json.corrupt").exists()
