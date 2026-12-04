"""Voice metadata catalog and deterministic keyword voice matching."""

from __future__ import annotations

import re
from dataclasses import dataclass

_TOKEN_RE = re.compile(r"[a-z0-9]+")

_SYNONYMS: dict[str, tuple[str, ...]] = {
    "man": ("male",),
    "masculine": ("male",),
    "boy": ("male", "young"),
    "woman": ("female",),
    "feminine": ("female",),
    "girl": ("female", "young"),
    "uk": ("british",),
    "english": ("british",),
    "brit": ("british",),
    "us": ("american",),
    "usa": ("american",),
    "elder": ("old", "older"),
    "elderly": ("old", "older"),
    "aged": ("old", "older"),
    "ancient": ("old", "older", "deep"),
    "agedly": ("old", "older"),
    "old": ("old", "older"),
    "youthful": ("young",),
    "young": ("young",),
    "low": ("deep",),
    "bass": ("deep",),
    "baritone": ("deep",),
    "booming": ("deep", "fierce"),
    "heavy": ("deep",),
    "high": ("bright", "light"),
    "soprano": ("bright", "light"),
    "gentle": ("soft", "calm"),
    "quiet": ("soft", "calm"),
    "slow": ("calm", "steady", "deep"),
    "fast": ("energetic", "crisp"),
    "quick": ("energetic", "crisp"),
    "narrate": ("narrator",),
    "storyteller": ("narrator",),
}


@dataclass(frozen=True)
class VoiceProfile:
    """Metadata used by `match_voice` for keyword scoring."""

    engine: str
    voice_id: str
    gender: str
    accent: str
    age: str
    tags: tuple[str, ...] = ()


VOICE_CATALOG: tuple[VoiceProfile, ...] = (
    # Kokoro voices
    VoiceProfile(
        "kokoro",
        "am_adam",
        "male",
        "american",
        "adult",
        ("deep", "authoritative", "rich", "narrator"),
    ),
    VoiceProfile(
        "kokoro", "am_michael", "male", "american", "older", ("deep", "warm", "calm", "wise")
    ),
    VoiceProfile(
        "kokoro",
        "am_onyx",
        "male",
        "american",
        "old",
        ("deep", "slow", "ancient", "gravitas", "low"),
    ),
    VoiceProfile(
        "kokoro", "am_fenrir", "male", "american", "adult", ("rough", "intense", "fierce", "dark")
    ),
    VoiceProfile(
        "kokoro",
        "bm_george",
        "male",
        "british",
        "old",
        ("deep", "wise", "formal", "narrator", "dignified"),
    ),
    VoiceProfile(
        "kokoro", "bm_daniel", "male", "british", "adult", ("calm", "steady", "formal", "clear")
    ),
    VoiceProfile("kokoro", "bm_lewis", "male", "british", "young", ("crisp", "energetic", "sharp")),
    VoiceProfile(
        "kokoro",
        "af_sarah",
        "female",
        "american",
        "adult",
        ("clear", "neutral", "narrator", "steady"),
    ),
    VoiceProfile(
        "kokoro", "af_heart", "female", "american", "young", ("warm", "expressive", "bright")
    ),
    VoiceProfile(
        "kokoro", "af_bella", "female", "american", "young", ("warm", "friendly", "clear")
    ),
    VoiceProfile(
        "kokoro", "af_nicole", "female", "american", "adult", ("soft", "calm", "gentle", "whisper")
    ),
    VoiceProfile("kokoro", "af_sky", "female", "american", "young", ("light", "airy", "bright")),
    VoiceProfile(
        "kokoro", "bf_emma", "female", "british", "adult", ("refined", "crisp", "noble", "clear")
    ),
    VoiceProfile(
        "kokoro", "bf_isabella", "female", "british", "young", ("warm", "melodic", "gentle")
    ),
    # Piper voices
    VoiceProfile(
        "piper",
        "en_US-lessac-medium",
        "female",
        "american",
        "adult",
        ("clear", "neutral", "narrator"),
    ),
    VoiceProfile(
        "piper", "en_US-amy-medium", "female", "american", "young", ("warm", "bright", "friendly")
    ),
    VoiceProfile(
        "piper", "en_US-ryan-high", "male", "american", "adult", ("clear", "authoritative", "rich")
    ),
    VoiceProfile("piper", "en_US-danny-low", "male", "american", "old", ("deep", "slow", "calm")),
    VoiceProfile(
        "piper",
        "en_GB-alan-medium",
        "male",
        "british",
        "old",
        ("deep", "formal", "wise", "narrator"),
    ),
    VoiceProfile(
        "piper", "en_GB-alba-medium", "female", "british", "adult", ("warm", "crisp", "gentle")
    ),
    # Null voices (for deterministic dry runs and tests)
    VoiceProfile("null", "null_default", "neutral", "neutral", "adult", ("neutral", "clear")),
    VoiceProfile("null", "null_deep", "male", "neutral", "old", ("deep", "slow", "calm")),
    VoiceProfile(
        "null", "null_bright", "female", "neutral", "young", ("bright", "warm", "energetic")
    ),
)

DEFAULT_VOICES: dict[str, str] = {
    "kokoro": "am_adam",
    "piper": "en_US-lessac-medium",
    "null": "null_default",
}


def list_voices(engine: str = "kokoro") -> list[str]:
    """Return known voice ids for `engine` in deterministic order."""
    return [profile.voice_id for profile in VOICE_CATALOG if profile.engine == engine]


def default_voice(engine: str = "kokoro") -> str:
    """Return the default voice id for `engine`."""
    if engine in DEFAULT_VOICES:
        return DEFAULT_VOICES[engine]
    voices = list_voices(engine)
    return voices[0] if voices else "am_adam"


def _expand_hint_tokens(hint: str) -> set[str]:
    raw_tokens = _TOKEN_RE.findall(hint.lower())
    tokens: set[str] = set()
    for token in raw_tokens:
        tokens.add(token)
        tokens.update(_SYNONYMS.get(token, ()))
    return tokens


def _score_profile(profile: VoiceProfile, tokens: set[str]) -> float:
    score = 0.0
    if profile.gender in tokens:
        score += 3.0
    if profile.accent in tokens:
        score += 3.0
    if profile.age in tokens:
        score += 2.5
    tag_set = set(profile.tags)
    score += 1.5 * len(tag_set & tokens)
    id_tokens = set(_TOKEN_RE.findall(profile.voice_id.lower()))
    score += 0.5 * len(id_tokens & tokens)
    return score


def match_voice(
    hint: str,
    *,
    engine: str = "kokoro",
    available_voices: list[str] | None = None,
) -> str:
    """Deterministically pick the best matching voice id for a free-text hint.

    Callers backed by an engine with dynamic voice discovery (such as Piper)
    should pass ``available_voices=await engine.voices()``.
    """
    candidates = [p for p in VOICE_CATALOG if p.engine == engine]
    if available_voices is not None:
        if not available_voices:
            return default_voice(engine)
        allowed = set(available_voices)
        filtered = [p for p in candidates if p.voice_id in allowed]
        if filtered:
            candidates = filtered
        else:
            return _match_unlisted_voices(hint, available_voices)

    if not candidates:
        return default_voice(engine)

    tokens = _expand_hint_tokens(hint)
    if not tokens:
        return default_voice(engine) if available_voices is None else candidates[0].voice_id

    best_idx = 0
    best_score = -1.0
    for idx, profile in enumerate(candidates):
        score = _score_profile(profile, tokens)
        if score > best_score:
            best_score = score
            best_idx = idx
    if best_score <= 0.0:
        return default_voice(engine) if available_voices is None else candidates[0].voice_id
    return candidates[best_idx].voice_id


def _match_unlisted_voices(hint: str, voices: list[str]) -> str:
    tokens = _expand_hint_tokens(hint)
    if not tokens:
        return voices[0]
    best_voice = voices[0]
    best_score = -1
    for voice_id in voices:
        id_tokens = set(_TOKEN_RE.findall(voice_id.lower()))
        score = len(id_tokens & tokens)
        if score > best_score:
            best_score = score
            best_voice = voice_id
    return best_voice
