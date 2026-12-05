"""In-character interview line generation behind `InterviewWriter`."""

from __future__ import annotations

import logging
import random
from typing import Literal, Protocol

from aigod.contracts.bridge import ActorDetail
from aigod.contracts.events import Event
from aigod.studio.interviews.pick import IdlessUnit

logger = logging.getLogger(__name__)

MAX_LINE_CHARS = 140
MAX_LINES = 2
# One `SpeechRequest` holds 1..280 characters (CONTRACTS.md 5.2); the lines are
# spoken as one text joined by LINE_SEPARATOR, so the whole must fit.
MAX_SPOKEN_CHARS = 280
LINE_SEPARATOR = " "

EventFamily = Literal["war", "disaster", "ruler_death", "new_settlement", "other"]
InterviewSubject = ActorDetail | IdlessUnit

NEUTRAL_TRAIT_LINE = "All we can do now is keep our heads down and carry on."

TRAIT_LINES: dict[str, str] = {
    "brave": "Let them come; I am not backing down from this.",
    "coward": "Honestly, I just want to hide until the whole mess blows over.",
    "greedy": "Someone is going to profit from this, and I hope it is me.",
    "wise": "History repeats itself when nobody bothers to remember.",
    "strong": "My arms are ready if anyone needs heavy work done.",
    "ambitious": "Chaos like this is how new legends make their name.",
    "content": "Give me a quiet hearth and a full bowl, and I ask for nothing more.",
    "paranoid": "Mark my words, someone up there planned every bit of this.",
    "peaceful": "I wish they would put down their blades and talk it out.",
}

_WAR_OPENERS_KINGDOM = (
    "War has reached {kingdom}, and every bell in town is ringing.",
    "Word around {kingdom} is that the drums of war will not stop.",
)
_WAR_OPENERS_WILD = (
    "Even out here, we can hear the clash of steel and marching boots.",
    "Another war has broken out, and none of us know who is safe.",
)

_DISASTER_OPENERS_KINGDOM = (
    "The skies turned against {kingdom} today; we barely escaped.",
    "Disaster struck near {kingdom}, and the ground is still shaking.",
)
_DISASTER_OPENERS_WILD = (
    "That calamity nearly swept us away before we could even run.",
    "I have never seen the world tear itself apart like that before.",
)

_RULER_DEATH_OPENERS_KINGDOM = (
    "We lost a ruler in {kingdom}, and nobody knows who leads us next.",
    "People in {kingdom} are whispering about how the crown fell.",
)
_RULER_DEATH_OPENERS_WILD = (
    "A great ruler fell nearby, and the whole realm feels unsettled.",
    "When a ruler dies like that, trouble is never far behind.",
)

_SETTLEMENT_OPENERS_KINGDOM = (
    "{kingdom} is growing fast, and new walls are going up every day.",
    "Folks in {kingdom} are celebrating a brand-new beginning here.",
)
_SETTLEMENT_OPENERS_WILD = (
    "A new banner rose on the horizon, and everyone is talking about it.",
    "New settlers are staking a claim nearby; the map is changing again.",
)

_OTHER_OPENERS_KINGDOM = (
    "Everyone in {kingdom} is talking about what just happened.",
    "Strange times in {kingdom}; you never know what tomorrow brings.",
)
_OTHER_OPENERS_WILD = (
    "Did you see that? Nothing stays quiet around here for long.",
    "Just another wild day out in the open, trying to stay alive.",
)

_OPENERS: dict[EventFamily, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "war": (_WAR_OPENERS_KINGDOM, _WAR_OPENERS_WILD),
    "disaster": (_DISASTER_OPENERS_KINGDOM, _DISASTER_OPENERS_WILD),
    "ruler_death": (_RULER_DEATH_OPENERS_KINGDOM, _RULER_DEATH_OPENERS_WILD),
    "new_settlement": (_SETTLEMENT_OPENERS_KINGDOM, _SETTLEMENT_OPENERS_WILD),
    "other": (_OTHER_OPENERS_KINGDOM, _OTHER_OPENERS_WILD),
}


class InterviewWriter(Protocol):
    """Generates 1-2 short in-character interview lines for a unit."""

    def write(
        self, actor: InterviewSubject, kingdom_name: str | None, event: Event
    ) -> list[str]: ...


class TemplateInterviewWriter:
    """Deterministic template writer keyed by event family and unit traits."""

    def write(self, actor: InterviewSubject, kingdom_name: str | None, event: Event) -> list[str]:
        family = classify_event_family(event)
        seed = _seed_for(event.seq, actor)
        rng = random.Random(seed)

        kingdom_templates, wild_templates = _OPENERS[family]
        cleaned_kingdom = _clean_line(kingdom_name or "")
        if cleaned_kingdom:
            opener = rng.choice(kingdom_templates).format(kingdom=cleaned_kingdom)
        else:
            opener = rng.choice(wild_templates)
        lines = [_clamp_line(opener)]

        if actor.traits:
            trait_line = NEUTRAL_TRAIT_LINE
            for trait in actor.traits:
                mapped = TRAIT_LINES.get(trait.strip().lower())
                if mapped is not None:
                    trait_line = mapped
                    break
            lines.append(_clamp_line(trait_line))

        return lines


def classify_event_family(event: Event) -> EventFamily:
    """Map an event type to a broad interview opener family."""
    event_type = event.type.lower()
    if (
        event_type.startswith("worldlog_disaster_")
        or event_type == "kingdom_destroyed"
        or (event_type == "god_action" and event.params.get("category") == "disaster")
    ):
        return "disaster"
    if event_type in {"diplomacy_war_started", "total_war_started", "diplomacy_war_ended"} or (
        "war" in event_type
    ):
        return "war"
    if event_type in {"king_killed", "king_died", "leader_killed", "leader_died"} or (
        ("king" in event_type or "leader" in event_type)
        and ("killed" in event_type or "died" in event_type)
    ):
        return "ruler_death"
    if event_type in {"kingdom_new", "city_new", "city_founded", "kingdom_founded"}:
        return "new_settlement"
    return "other"


def build_interview_lines(
    actor: InterviewSubject,
    kingdom_name: str | None,
    event: Event,
    *,
    writer: InterviewWriter | None = None,
) -> list[str]:
    """Run `writer` if given, falling back to `TemplateInterviewWriter` on error or empty."""
    template_writer = TemplateInterviewWriter()
    if writer is None:
        return _fit_spoken_text(template_writer.write(actor, kingdom_name, event))

    try:
        raw_lines = writer.write(actor, kingdom_name, event)
    except Exception:
        logger.warning(
            "custom interview writer failed for event %s; falling back to template",
            event.seq,
            exc_info=True,
        )
        return _fit_spoken_text(template_writer.write(actor, kingdom_name, event))

    cleaned = [_clamp_line(line) for line in raw_lines if _clean_line(line)]
    if not cleaned:
        logger.warning(
            "custom interview writer returned no lines for event %s; falling back to template",
            event.seq,
        )
        return _fit_spoken_text(template_writer.write(actor, kingdom_name, event))
    return _fit_spoken_text(cleaned[:MAX_LINES])


def _fit_spoken_text(lines: list[str]) -> list[str]:
    """Trim from the last line while the joined text is over `MAX_SPOKEN_CHARS`."""
    fitted = list(lines)
    while fitted:
        overflow = len(LINE_SEPARATOR.join(fitted)) - MAX_SPOKEN_CHARS
        if overflow <= 0:
            break
        keep = len(fitted[-1]) - overflow
        if keep > 3:
            fitted[-1] = _clamp_line(fitted[-1], keep)
        else:
            fitted.pop()
    return fitted


def _seed_for(event_seq: int, actor: InterviewSubject) -> str:
    if actor.id is not None:
        return f"{event_seq}:{actor.id}"
    return f"{event_seq}:idless:{actor.name}:{actor.x}:{actor.y}"


def _clean_line(text: str) -> str:
    return " ".join(text.split())


def _clamp_line(text: str, max_chars: int = MAX_LINE_CHARS) -> str:
    cleaned = _clean_line(text)
    if len(cleaned) <= max_chars:
        return cleaned
    clipped = cleaned[: max_chars - 3].rstrip()
    if " " in clipped:
        clipped = clipped.rsplit(" ", 1)[0].rstrip()
    return f"{clipped}..."
