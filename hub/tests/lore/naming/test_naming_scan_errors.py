"""l02: one failed `meta_get` while scanning names does not abort the scan.

A kingdom or city that vanished between the list and the read only loses its
own names; the requested kingdom still fails as before.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pytest
from fakes.fake_world import FakeWorld
from l02_support import make_context, set_languages

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.lore.naming.corpus import collect_corpus
from aigod.tools import lore_naming

LANG = 10
OTHER = 20


class _BrokenMeta:
    """A bridge whose `aigod_meta_get` fails for one meta id."""

    def __init__(self, inner: Any, *, broken_id: int) -> None:
        self._inner = inner
        self._broken_id = broken_id

    async def call(self, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        sent = dict(args or {})
        if (
            name == "aigod_meta_get"
            and sent.get("type") == "kingdom"
            and sent.get("id") == self._broken_id
        ):
            raise HubError(HubErrorCode.BRIDGE_UNAVAILABLE, "bridge hiccup")
        return await self._inner.call(name, sent)

    async def health(self) -> dict[str, Any]:
        return await self._inner.health()


async def test_a_bad_read_is_skipped_and_logged_at_debug(
    bridge: Any, fake_world: FakeWorld, caplog: pytest.LogCaptureFixture
) -> None:
    set_languages(fake_world, {1: LANG, 2: LANG, 3: OTHER})
    broken = _BrokenMeta(bridge, broken_id=2)
    caplog.set_level(logging.DEBUG, logger="aigod.lore.naming.corpus")

    corpus = await collect_corpus(broken, 1, episode_id="ep-bad-read")

    assert "Aletalda" in corpus.names, "the requested kingdom is still read"
    assert "Eldergrove" not in corpus.names, "the failed kingdom loses only its own names"
    assert corpus.names, "the scan continues with the names it did read"
    skipped = [
        record
        for record in caplog.records
        if record.levelno == logging.DEBUG and "meta_get failed" in record.getMessage()
    ]
    assert len(skipped) == 1
    assert "2" in skipped[0].getMessage()


async def test_suggest_names_still_answers_after_a_bad_read(
    bridge: Any, fake_world: FakeWorld, tmp_path: Path
) -> None:
    set_languages(fake_world, {1: LANG, 2: LANG, 3: OTHER})
    ctx = make_context(_BrokenMeta(bridge, broken_id=2), tmp_path)
    args = lore_naming.SuggestNamesArgs.model_validate({"kind": "kingdom", "kingdom_id": 1})

    data = (await lore_naming.suggest_names(ctx, args)).data

    assert data["names"]
    assert data["corpus_size"] >= 1


async def test_a_failed_read_of_the_requested_kingdom_still_raises(
    bridge: Any, fake_world: FakeWorld
) -> None:
    set_languages(fake_world, {1: LANG, 2: LANG})
    broken = _BrokenMeta(bridge, broken_id=1)

    with pytest.raises(HubError) as info:
        await collect_corpus(broken, 1, episode_id="ep-target-read")

    assert info.value.code == HubErrorCode.BRIDGE_UNAVAILABLE
