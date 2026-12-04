"""`speak` tool for gods, narrators, directors, and the human."""

from __future__ import annotations

from typing import cast

from pydantic import BaseModel

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.studio import SpeechRequest
from aigod.studio.speech.queue import SpeechQueue
from aigod.tools._registry import ToolContext, ToolRegistry, ToolResult, ToolSpec


async def speak(ctx: ToolContext, raw_args: BaseModel) -> ToolResult:
    """Enqueue a spoken line for TTS, cue logging, overlay captions, and events."""
    request = cast(SpeechRequest, raw_args)
    queue = _get_queue(ctx)
    result = await queue.enqueue(ctx.god.god_id, request)
    return ToolResult(
        {
            "queued": True,
            "text": result.text,
            "emotion": result.emotion.value,
            "queue_position": result.queue_position,
        }
    )


def _get_queue(ctx: ToolContext) -> SpeechQueue:
    if ctx.container.contains("speech_queue"):
        return cast(SpeechQueue, ctx.container.get("speech_queue"))
    raise HubError(HubErrorCode.INTERNAL, "speech_queue is not available")


def register(registry: ToolRegistry) -> None:
    """Register the `speak` MCP tool."""
    registry.add(
        ToolSpec(
            name="speak",
            group="speech",
            description=(
                "Speak a short line aloud (1-280 chars) with emotion, optional camera "
                "focus tile, and optional target actor speech bubble. Free; rate-limited "
                "to once every 8 seconds per god."
            ),
            params=SpeechRequest,
            roles=None,
            acting=False,
            price_key=None,
            handler=speak,
        )
    )
