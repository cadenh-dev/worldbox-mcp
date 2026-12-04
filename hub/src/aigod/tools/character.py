"""`create_character` tool for gods, narrators, and directors."""

from __future__ import annotations

from typing import cast

from pydantic import BaseModel, ConfigDict, Field

from aigod.contracts.common import Role
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.studio import CharacterSheet, CreatedWith, Voice
from aigod.studio.characters.colors import separate_color
from aigod.studio.characters.store import CharacterStore, validate_character_fields
from aigod.tools._registry import ToolContext, ToolRegistry, ToolResult, ToolSpec

CHARACTER_ROLES: frozenset[Role] = frozenset({Role.god, Role.narrator, Role.director})

_FALLBACK_VOICES: dict[str, str] = {
    "kokoro": "am_adam",
    "piper": "en_US-lessac-medium",
    "null": "null_default",
}


class CreateCharacterArgs(BaseModel):
    """Arguments accepted by `create_character`."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(description="Character display name (1-24 characters).")
    title: str = Field(description="Short epithet or title (1-40 characters).")
    domain: str = Field(description="Divine domain, e.g. 'fire and renewal'.")
    personality: str = Field(description="Personality traits and demeanor.")
    appearance_prompt: str = Field(
        description="Visual appearance description for portrait generation (1-600 characters)."
    )
    color_hex: str = Field(description="Signature color in #RRGGBB hex format.")
    voice_hint: str | None = Field(
        default=None,
        description="Free-text voice hint such as 'deep, slow, old'.",
    )
    catchphrases: list[str] = Field(
        default_factory=list,
        description="Up to 3 short catchphrases.",
    )


async def create_character(ctx: ToolContext, raw_args: BaseModel) -> ToolResult:
    """Create and persist the caller's character sheet once."""
    args = cast(CreateCharacterArgs, raw_args)
    store = _get_store(ctx)
    god_id = ctx.god.god_id

    if store.exists(god_id):
        raise HubError(
            HubErrorCode.GAME_REJECTED,
            f"character already exists for {god_id}",
        )

    (
        clean_name,
        clean_title,
        clean_domain,
        clean_personality,
        clean_appearance,
        color_hex,
        phrases,
    ) = validate_character_fields(
        name=args.name,
        title=args.title,
        domain=args.domain,
        personality=args.personality,
        appearance_prompt=args.appearance_prompt,
        color_hex=args.color_hex,
        catchphrases=args.catchphrases,
    )

    settings = (
        ctx.container.get("character_settings")
        if ctx.container.contains("character_settings")
        else {}
    )
    tts_engine = str(settings.get("tts_engine", "kokoro"))
    image_backend = str(settings.get("image_backend", "local_file"))

    voice_id = _resolve_voice(args.voice_hint, engine=tts_engine)
    existing_colors = [sheet.color_hex for sheet in store.list_sheets() if sheet.god_id != god_id]
    final_color, color_adjusted = separate_color(color_hex, existing_colors)

    sheet = CharacterSheet(
        god_id=god_id,
        name=clean_name,
        title=clean_title,
        domain=clean_domain,
        personality=clean_personality,
        appearance_prompt=clean_appearance,
        color_hex=final_color,
        voice=Voice(engine=tts_engine, voice_id=voice_id, speed=1.0, pitch=0.0),
        catchphrases=phrases,
        portraits={},
        created_with=CreatedWith(image_backend=image_backend, model="pending", seed=None),
        version=1,
    )
    saved = store.save(sheet)
    data = saved.model_dump(mode="json")
    if color_adjusted:
        data["color_adjusted"] = True
        data["color_note"] = (
            f"Color {color_hex} was within CIE76 delta E 25 of an existing god; "
            f"shifted hue by 40° to {final_color}."
        )
    return ToolResult(data)


def _get_store(ctx: ToolContext) -> CharacterStore:
    if ctx.container.contains("character_store"):
        return cast(CharacterStore, ctx.container.get("character_store"))
    raise HubError(HubErrorCode.INTERNAL, "character_store is not available")


def _resolve_voice(voice_hint: str | None, *, engine: str) -> str:
    hint = (voice_hint or "").strip()
    try:
        from aigod.studio.tts.voices import default_voice, match_voice
    except ImportError:
        return _FALLBACK_VOICES.get(engine, "am_adam")
    if hint:
        return match_voice(hint, engine=engine)
    return default_voice(engine)


def register(registry: ToolRegistry) -> None:
    """Register `create_character`."""
    registry.add(
        ToolSpec(
            name="create_character",
            group="speech",
            description=(
                "Create your persistent character sheet once (name, title, domain, "
                "personality, appearance_prompt, color_hex, voice_hint, catchphrases). "
                "Free; refused once your character already exists."
            ),
            params=CreateCharacterArgs,
            roles=CHARACTER_ROLES,
            acting=False,
            price_key=None,
            handler=create_character,
        )
    )
