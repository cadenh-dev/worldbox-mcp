"""Save names and snapshot ids. CONTRACTS.md section 5.4, WP h11 item 1.

A save is `aigod_<episode_id>_<slot>` where `slot = index % keep`. Upstream
resolves the name under the game's `saves/` folder, so a name that comes round
again overwrites the file it wrote before: the hub never deletes game files.
"""

from __future__ import annotations

SAVE_PREFIX = "aigod"
SLOT_DIGITS = 4
SNAPSHOT_PREFIX = "snap"


def slot_for(index: int, keep: int) -> int:
    """The rotation slot of the `index`-th save of an episode.

    `keep = 0` rotates over one slot: a save name needs a slot, and the hub does
    not delete, so `keep` below 1 behaves like 1.
    """
    return index % max(1, keep)


def save_name(episode_id: str, index: int, keep: int) -> str:
    """`aigod_<episode_id>_<nnnn>` for the `index`-th save of the episode."""
    slot = slot_for(index, keep)
    return f"{SAVE_PREFIX}_{episode_id}_{slot:0{SLOT_DIGITS}d}"


def snapshot_id(index: int) -> str:
    """The id of the `index`-th entry of `snapshots.json`.

    Ids never come round again, unlike save names: `branch_from` looks one up.
    """
    return f"{SNAPSHOT_PREFIX}-{index:0{SLOT_DIGITS}d}"
