"""Provides `tts_engine`, `speech_queue`, and the FIFO speech worker task."""

from __future__ import annotations

import asyncio

from aigod.contracts.config import HubConfig
from aigod.core.container import ServiceContainer
from aigod.studio.speech.queue import SpeechQueue
from aigod.studio.tts import create_tts_engine

# Runs after cues (1), bridge (10), overlay (20), characters (25), and mcp_server (30).
PRIORITY = 35


def provide(container: ServiceContainer, config: HubConfig) -> None:
    """Create the TTS engine and `SpeechQueue`, and schedule the startup/worker task."""
    episode = container.get("episode")
    clock = container.get("clock")

    if container.contains("tts_engine"):
        engine = container.get("tts_engine")
    else:
        audio_dir = episode.path / "audio"
        engine = create_tts_engine(
            config.tts.engine,
            device=config.tts.device,
            output_dir=audio_dir / "tmp",
            cache_dir=audio_dir / "cache",
        )
        container.set("tts_engine", engine)

    queue = SpeechQueue(
        engine=engine,
        clock=clock,
        episode=episode,
        engine_name=config.tts.engine,
        live_playback=config.tts.live_playback,
        container=container,
    )
    container.set("speech_queue", queue)

    async def _run_speech_worker() -> None:
        try:
            await queue.run()
        except asyncio.CancelledError:
            raise
        except Exception:
            # Warmup already recorded and logged the error once; enqueue() raises INTERNAL.
            return

    container.add_task(_run_speech_worker)
    container.add_shutdown_hook(queue.aclose)
