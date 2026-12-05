"""`suggest_names`: names that fit a kingdom's language (l02).

When a god wants to rename a kingdom, city or person, it can ask for names
that sound like the target kingdom's language. The corpus is the world's own
names for that language; the Markov chain uses it when it has at least 10
names, otherwise the syllable fallback stands in. No LLM is involved.

Free and read-only: the tool only reads through the bridge (`aigod_meta_list`,
`aigod_meta_get`, `aigod_actor_get`), and its result is cached per language
for 300 s. The suggested names are not applied; the caller renames with the
`rename` or `edit_actor` tools.
"""

from __future__ import annotations

import random
from enum import StrEnum
from typing import cast

from pydantic import Field

from aigod.contracts.common import ContractModel, Role
from aigod.lore.naming.corpus import collect_corpus
from aigod.lore.naming.markov import LENGTH_RANGES, MarkovNames
from aigod.lore.naming.syllables import make_name as syllable_name
from aigod.tools._registry import ToolContext, ToolRegistry, ToolResult, ToolSpec

MIN_CORPUS_FOR_MARKOV = 10
DEFAULT_COUNT = 3


class NameKind(StrEnum):
    """What the suggested name is for. The kind only sets the length range."""

    kingdom = "kingdom"
    city = "city"
    person = "person"


class SuggestNamesArgs(ContractModel):
    """Arguments accepted by `suggest_names`."""

    kind: NameKind = Field(
        description="What the name is for: kingdom, city or person. Sets the length range."
    )
    kingdom_id: int = Field(
        ge=1,
        description="The kingdom whose language the names should fit.",
    )
    count: int = Field(
        default=DEFAULT_COUNT,
        ge=1,
        le=5,
        description="How many names to return (1-5).",
    )
    seed: int = Field(
        default=0,
        description="Change this to get different suggestions for the same kingdom.",
    )


async def suggest_names(ctx: ToolContext, raw_args: ContractModel) -> ToolResult:
    """Suggest names that sound like a kingdom's language."""
    args = cast(SuggestNamesArgs, raw_args)
    corpus = await collect_corpus(
        ctx.bridge, args.kingdom_id, episode_id=ctx.episode.record.episode_id
    )
    min_len, max_len = LENGTH_RANGES[args.kind.value]
    rng = random.Random(f"{corpus.language_id}:{args.kind.value}:{args.seed}")
    avoid = {name.lower() for name in corpus.names}
    use_markov = len(corpus.names) >= MIN_CORPUS_FOR_MARKOV
    markov = MarkovNames(corpus.names) if use_markov else None
    names: list[str] = []
    for _ in range(args.count):
        if markov is not None:
            name = markov.generate(rng, min_len, max_len, avoid)
        else:
            name = syllable_name(rng, corpus.language_id, min_len, max_len, avoid)
        if name is None:
            break  # generation ran out; fewer names than asked
        names.append(name)
        avoid.add(name.lower())
    return ToolResult(
        {
            "names": names,
            "language_id": corpus.language_id,
            "source": "markov" if use_markov else "syllables",
            "corpus_size": len(corpus.names),
        }
    )


def register(registry: ToolRegistry) -> None:
    """Register `suggest_names` (CONTRACTS.md section 8.2, lore row)."""
    registry.add(
        ToolSpec(
            name="suggest_names",
            group="lore",
            description=(
                "Suggest names that fit a kingdom's language: learned from the"
                " world's own kingdom, city and ruler names of that language."
                " Kind sets the length range (kingdom 4-10, city 4-12, person"
                " 3-9). Free; read-only; the names are not applied."
            ),
            params=SuggestNamesArgs,
            roles=frozenset({Role.god, Role.narrator, Role.director, Role.human}),
            acting=False,
            price_key=None,
            handler=suggest_names,
        )
    )
